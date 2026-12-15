"""Step 6: one Maestro flow per selected auto_e2e case, written by the AI with file tools (prompt s6_write_flow).

The AI works in the job's draft suite (app/maestro/workspace.py): it reads the suite's README, subflows and
flows to reuse them, writes <feature>/<tc_id>.yaml (and new subflows in <feature>/subflows/ when needed), and
runs lint_flow until it passes. Code lints the result again; a flow that still fails lint is blocked with the
issues. Cases that run on web also get a web wrapper (code, not AI) like the suite's web/ flows.
Which cases: the pick on the Flows tab, else config [flows] priorities and max_cases.
A retry writes only the flows that aren't written yet or failed lint.
"""
from __future__ import annotations

import asyncio
import json

from sqlmodel import select

from app.agents.claude import run_agent
from app.db import session
from app.db.models import Flow, IdContract, now
from app.engine.context import StepContext, StepError, StepResult
from app.events import bus
from app.engine.steps.s5_ids import id_set, missing_for
from app.maestro import lint, live as live_screen, priority_tags
from app.maestro.runner import maestro_bin
from app.maestro.workspace import (feature_slug, group_slug, file_tools, flow_cases, flow_file, selected_tc_ids, sync_suite,
                                   web_wrapper)

MAX_TURNS = 30


async def run(ctx: StepContext) -> StepResult:
    return await asyncio.to_thread(_run, ctx)


def flow_for(job_id: str, tc_id: str) -> Flow | None:
    with session() as s:
        return s.exec(select(Flow).where(Flow.job_id == job_id, Flow.tc_id == tc_id)).first()


def save_flow(f: Flow, **fields) -> Flow:
    with session() as s:
        row = s.get(Flow, f.id) if f.id else None
        row = row or f
        for k, v in fields.items():
            setattr(row, k, v)
        row.updated_at = now()
        s.add(row)
        s.commit()
        s.refresh(row)
    bus.emit(row.job_id, "flow.state", "", status=row.state,
             data={"flow_id": row.id, "tc_id": row.tc_id, "state": row.state, "attempts": row.attempts})
    return row


def elements_block(job_id: str, tc_id: str) -> str:
    with session() as s:
        rows = s.exec(select(IdContract).where(IdContract.job_id == job_id)).all()
    mine = [r for r in rows if tc_id in json.loads(r.tc_ids_json) and r.exists_in_code]
    if not mine:
        return "No element list for this case (step 5 found none); pick from the app's semantics IDs below."
    return "\n".join(f"- {r.screen}: {r.element} -> id: {r.semantics_id}" for r in mine)


def app_ids_block(ids) -> str:
    """Every ID the app has: the only IDs a flow may use."""
    if ids is None:
        return ""
    return ("\n\nThe app's semantics IDs (use only these; {name} marks a pattern, fill it e.g. _0):\n"
            + "\n".join(f"- {i.id}" + (f": {i.doc[:80]}" if i.doc else "") for i in ids.ids))


def case_block(c: dict) -> str:
    return (f"{c['tc_id']}: {c['title']}\nPriority: {c['priority']} · Requirements: {', '.join(c['requirement_ids'])}"
            f" · Platforms: {', '.join(c['platforms'])}\n"
            + (f"Preconditions: {c['preconditions']}\n" if c["preconditions"] else "")
            + "Steps:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(c["steps"], 1))
            + f"\nExpected: {c['expected']}"
            + (f"\nTest data: {c['test_data']}" if c["test_data"] else "")
            + (f"\nFixtures: {c['fixtures']}" if c["fixtures"] else "")
            + (f"\nNotes: {c['notes']}" if c.get("notes") else ""))


def lint_case_file(root, rel: str, c: dict, feature_key: str, known_ids=None) -> list[lint.Issue]:
    return lint.lint_file(root / rel, maestro=maestro_bin(), tc_id=c["tc_id"], feature_key=feature_key,
                          requirement_ids=c["requirement_ids"], known_ids=known_ids, case_steps=c.get("steps") or [])


def _run(ctx: StepContext) -> StepResult:
    job = ctx.job
    by_id = {c["tc_id"]: c for c in flow_cases(job.id)}
    chosen = [by_id[t] for t in selected_tc_ids(ctx.settings, job.id)]
    if not chosen:
        return StepResult("done", "No auto_e2e cases picked for flows")
    slugs = {group_slug(c, job.name) for c in chosen}
    try:
        root = sync_suite(ctx.settings, job.id, slugs | {feature_slug(job.name)})
    except FileNotFoundError as e:
        raise StepError(f"{e}. Fix app_repo_path / [maestro] suite_dir in config.toml, then Retry.") from e
    web_url = next((i.url for i in ctx.inputs("web_url") if i.url), None)
    maestro = maestro_bin()
    ctx.log(f"Writing flows for {len(chosen)} case(s) in {', '.join(sorted(s + '/' for s in slugs))} of the draft suite"
            + ("" if maestro else " (Maestro CLI not found, so only Test Pilot's own lint checks them)"))

    known = id_set(job.id, ctx.settings)
    if known is None:
        ctx.warn("No semantics ID list (no app code here and no uploaded list): flows can't be checked against the app's IDs")
    missing = missing_for(job.id)
    written_now, blocked, no_ids = 0, [], []
    for n, c in enumerate(chosen, start=1):
        ctx.check_cancel()
        slug = group_slug(c, job.name)
        rel = flow_file(slug, c["tc_id"])
        f = flow_for(job.id, c["tc_id"]) or Flow(job_id=job.id, tc_id=c["tc_id"], path=rel)
        if c["tc_id"] in missing:  # never written with an ID the app doesn't have
            need = missing[c["tc_id"]]
            f = save_flow(f, path=rel, state="blocked", blocked_reason="missing_id", approved_at=None,
                          last_error="The app has no semantics ID for: " + "; ".join(
                              f"{r.element} ({r.screen}, suggested {r.semantics_id})" for r in need)
                          + ". Add them in the app (Download IDs patch), or upload an updated ID list, then rerun step 5.")
            no_ids.append(c["tc_id"])
            continue
        if f.state in ("passed", "running", "fixing") or (f.state == "blocked" and f.blocked_reason not in ("lint", "missing_id")):
            if (root / f.path).exists():
                continue  # written already; step 7 decides what happens next
        if f.state == "ready" and (root / f.path).exists():
            stale = lint.errors(lint_case_file(root, f.path, c, job.feature_key, known))
            if not stale:
                continue  # written and still passes lint (with the app's IDs): waits for approval or step 7
            ctx.log(f"{c['tc_id']}: rewriting: {stale[0].message[:160]}")
        if f.path != rel:  # the case moved to another feature group: write it there
            for old_rel in (f.path, f.web_path):
                if old_rel:
                    (root / old_rel).unlink(missing_ok=True)
        f = save_flow(f, path=rel, state="drafting", last_error=None, blocked_reason=None, approved_at=None)
        ctx.progress(f"Writing {c['tc_id']}: {c['title'][:60]}", n - 1, len(chosen))
        start = f"{slug}/subflows/start.yaml"
        note = ctx.app_note()
        user = ((f"{note}\n\n" if note else "")
                + f"Feature key: {job.feature_key}. Feature group: {c.get('group') or job.name}. Its folder in the suite: {slug}/\n"
                f"Write the flow at: {rel}\n"
                + (f"The group's start subflow {start} exists: read it and start your flow with it.\n" if (root / start).exists()
                   else f"The group has no start subflow yet: write {start} first (see 'The app keeps running between cases').\n")
                + "Env available to flows: APP_ID (always), LOGIN_EMAIL and LOGIN_OTP (used by the login subflows).\n\n"
                f"Test case:\n{case_block(c)}\n\nElements and their semantics IDs:\n{elements_block(job.id, c['tc_id'])}"
                + app_ids_block(known))
        written: list[str] = []
        live = live_screen.open_for(ctx.settings, job, c, root, slug)
        user += live_screen.note(live.device if live else None)
        tools = file_tools(root, slug, maestro, c, job.feature_key, written=written, known_ids=known) + (live.tools() if live else [])
        try:
            reply = run_agent(job_id=job.id, step_key=ctx.step_key, model_kind="write", prompt="s6_write_flow", user=user,
                              tools=tools, max_turns=MAX_TURNS, should_stop=ctx.cancel_flag.is_set)
            ctx.check_cancel()
            issues = lint_case_file(root, rel, c, job.feature_key, known) if (root / rel).exists() else [
                lint.Issue(0, "error", "The AI did not write the flow file")]
            if lint.errors(issues) and (root / rel).exists():  # one more go with the issues spelled out
                reply = run_agent(job_id=job.id, step_key=ctx.step_key, model_kind="write", prompt="s6_write_flow",
                                  user=user + f"\n\nYour flow at {rel} still fails lint_flow:\n{lint.format_issues(issues)}\n"
                                  "Fix it and run lint_flow until it prints PASS.",
                                  tools=tools, max_turns=12, should_stop=ctx.cancel_flag.is_set)
                issues = lint_case_file(root, rel, c, job.feature_key, known)
        finally:
            if live:
                live.close()
        errs = lint.errors(issues)
        priority_tags.sync_file(root / rel, c.get("priority") or "")  # P0-P3 as a tag: the suite runs by priority
        priority_tags.sync_admin(root / rel, c)  # the admin settings the case needs, for the run
        web_rel = None
        if not errs and web_url and "web" in c["platforms"]:
            web_rel, text = web_wrapper(rel, c, web_url, panel=ctx.settings.is_web_app(job.app))
            (root / web_rel).parent.mkdir(parents=True, exist_ok=True)
            (root / web_rel).write_text(text)
        f = save_flow(f, state="blocked" if errs else "ready", blocked_reason="lint" if errs else None,
                      last_error=lint.format_issues(errs) if errs else None, web_path=web_rel,
                      lint_json=json.dumps([i.to_dict() for i in issues]), attempts=0, platform_results_json="{}")
        new_subflows = [w for w in written if "/subflows/" in w]
        if errs:
            blocked.append(c["tc_id"])
            ctx.warn(f"{c['tc_id']}: the flow still fails lint ({len(errs)} error(s)): {errs[0].message}")
        else:
            written_now += 1
            ctx.log(f"{c['tc_id']}: wrote {rel}" + (f" and {', '.join(new_subflows)}" if new_subflows else "")
                    + (f" · {sum(i.level == 'warning' for i in issues)} lint warning(s)" if any(i.level == "warning" for i in issues) else "")
                    + (f" · looked at {live.device['name']} {live.calls} time(s)" if live and live.calls else "")
                    + (f". {reply.strip().splitlines()[0][:200]}" if reply.strip() else ""),
                    data={"flow_id": f.id, "path": rel})
    priority_tags.sync_job(job.id)  # flows kept from before get their case's priority tag too
    with session() as s:
        ready = s.exec(select(Flow).where(Flow.job_id == job.id, Flow.state.in_(["ready", "passed"]))).all()
    n_ready = sum(1 for r in ready if r.tc_id in {c["tc_id"] for c in chosen})
    if no_ids:
        ctx.warn(f"{len(no_ids)} case(s) need semantics IDs the app doesn't have, so they get no flow: {', '.join(no_ids[:15])}"
                 + (" ..." if len(no_ids) > 15 else ""))
    if not n_ready:
        raise StepError((f"No flow passed lint ({', '.join(blocked)})" + (f"; {len(no_ids)} case(s) miss IDs in the app" if no_ids else "")
                         if blocked or not no_ids else f"No flow could be written: the app has no semantics IDs for all {len(no_ids)} case(s)")
                        + ". Open the Flows tab to see why, then Retry.")
    return StepResult("done", f"{n_ready} of {len(chosen)} flows ready for your review" + (f" · {len(blocked)} failed lint" if blocked else "")
                      + (f" · {len(no_ids)} miss IDs in the app" if no_ids else ""))
