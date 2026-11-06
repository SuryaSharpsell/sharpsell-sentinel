"""Step 7: run each new flow on iOS, then Android (and web when the case and job have it), and fix what fails.

Per flow and platform: run it; a pass counts toward [flows] passes in a row (default 3) = passed. A failure
resets the count; the AI (prompt s7_fix_flow) gets the error, failed step, on-screen elements from Maestro's
hierarchy and the screenshot, and either fixes the flow (lint must pass) or gives up with a cause. After
[flows] tries failed runs (default 5) the platform is blocked, labelled by the fast model (s7_label):
missing_id, app_bug, test_data or environment. A selector whose ID step 5 marked missing blocks at once
(missing_id) without paying for a fix.
Two checks on the AI: a fix that stops checking the flow's end state (the IDs it asserts after its last action,
when the app code has them) is put back and counts as a try, so a test can't be gutted into a pass; and a
missing_id block naming an ID the app code has is relabelled test_data (the ID exists, it wasn't on screen).
Step 7 is done when every flow is passed or blocked; blocked flows don't fail it. It records the pilot
numbers (first-run pass rate, fixes) in artifacts/pilot_metrics.json.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import yaml
from sqlmodel import select

from app.agents.claude import Tool, ask_json, run_agent
from app.agents.schemas import BLOCK_CAUSES, FailureLabel
from app.db import session
from app.db.models import Flow, IdContract, Run, RunResult
from app.engine.context import StepContext, StepError, StepResult
from app.engine.steps.s5_ids import id_set, missing_for
from app.engine.steps.s6_write_flows import case_block, lint_case_file, save_flow
from app.maestro import devices, lint, live as live_screen
from app.maestro.runner import PLATFORM_LABEL, app_id_for, build_for, maestro_bin, runs
from app.maestro.workspace import compact_hierarchy, file_tools, flow_cases, selected_tc_ids, suite_root

ORDER = ("ios", "android", "web")


async def start_and_wait(ctx: StepContext, run: Run) -> Run:
    """Starts a run and waits for it; cancelling the step cancels the run."""
    with session() as s:
        s.add(run)
        s.commit()
        s.refresh(run)
    task = runs.start(run.id)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        runs.cancel(run.id)
        await asyncio.wait([task], timeout=20)
        raise


async def targets(ctx: StepContext) -> list[dict]:
    """One booted device per platform the job can run: a build for iOS / Android, a web URL for web."""
    job = ctx.job
    booted = [d for d in await asyncio.to_thread(devices.list_devices) if d["state"] == "booted"]
    out = []
    for p in ORDER:
        if p == "web":
            if ctx.inputs("web_url"):
                out.append({"id": "chromium", "name": "Chrome (Maestro)", "platform": "web"})
            continue
        if not build_for(job.id, p):
            continue
        dev = await device_for(ctx, p, booted)
        if dev:
            out.append(dev)
    return out


async def device_for(ctx: StepContext, p: str, booted: list[dict]) -> dict | None:
    """The booted device for platform p, starting one ([maestro] auto_boot) when none is running."""
    dev = next((d for d in booted if d["platform"] == p), None)
    if dev or not ctx.settings.auto_boot:
        if not dev:
            ctx.warn(f"No {PLATFORM_LABEL[p]} device is running, so {PLATFORM_LABEL[p]} is skipped")
        return dev
    ctx.log(f"No {PLATFORM_LABEL[p]} device is running: starting one (about a minute)")
    try:
        dev = await asyncio.to_thread(devices.start_one, p)
    except devices.DeviceError as e:
        ctx.warn(f"Couldn't start a {PLATFORM_LABEL[p]} device ({e}), so {PLATFORM_LABEL[p]} is skipped")
        return None
    if not dev:
        ctx.warn(f"No {PLATFORM_LABEL[p]} simulator or emulator on this Mac to start, so {PLATFORM_LABEL[p]} is skipped. "
                 "Create one in Xcode or Android Studio (Device Manager).")
    else:
        ctx.log(f"Started {dev['name']}")
    return dev


def _result(run_id: int) -> RunResult | None:
    with session() as s:
        return s.exec(select(RunResult).where(RunResult.run_id == run_id)).first()


def _hierarchy(res: RunResult | None) -> str:
    if not res or not res.evidence_dir:
        return ""
    files = sorted(Path(res.evidence_dir).glob("screen-hierarchy/*.json"))
    return compact_hierarchy(files[-1]) if files else ""


def _missing_id_in(error: str, job_id: str) -> str | None:
    """The selector ID in Maestro's error, when step 5 found it missing from the app code."""
    with session() as s:
        missing = {r.semantics_id for r in s.exec(select(IdContract).where(IdContract.job_id == job_id,
                                                                          IdContract.exists_in_code == False)).all()}  # noqa: E712
    for sid in re.findall(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", error or ""):
        if sid in missing:
            return sid
    return None


CHECKS = ("assertVisible", "assertNotVisible", "extendedWaitUntil")


def _ids_in_code(job_id: str) -> dict[str, str]:
    """Semantics IDs step 5 found in the app code -> where."""
    with session() as s:
        return {r.semantics_id: r.code_path or "the app code" for r in s.exec(select(IdContract).where(
            IdContract.job_id == job_id, IdContract.exists_in_code == True)).all()}  # noqa: E712


def end_checks(text: str) -> set[str]:
    """IDs the flow checks after its last action: the end state its case expects."""
    try:
        body = yaml.safe_load(lint._split(text)[1]) or []
    except yaml.YAMLError:
        return set()
    ids: set[str] = set()
    for c in reversed(body if isinstance(body, list) else []):
        name, arg = next(iter(c.items())) if isinstance(c, dict) and c else (c, None)
        if name == "takeScreenshot":
            continue
        if name not in CHECKS:
            break
        sel = arg.get("visible", arg.get("notVisible")) if name == "extendedWaitUntil" and isinstance(arg, dict) else arg
        if isinstance(sel, dict) and sel.get("id"):
            ids.add(str(sel["id"]))
    return ids


def checked_block(result: dict, job_id: str, error: str = "") -> dict:
    """The AI says missing_id, but step 5 found that ID in the app code: it wasn't on screen, so it's the data
    (or the app's state), not a missing ID."""
    if result.get("cause") != "missing_id":
        return result
    in_code = _ids_in_code(job_id)
    sid = next((i for i in re.findall(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", f"{result.get('reason', '')} {error}") if i in in_code), None)
    if not sid:
        return result
    return {**result, "cause": "test_data",
            "reason": f"Not a missing ID: {sid} is in the app code ({in_code[sid]}) but wasn't on screen. Check that the "
                      f"QA account has the data this case needs, or the app's state. (The AI said: {result.get('reason', '')})"[:600]}


def _label(ctx: StepContext, c: dict, history: list[str], hierarchy: str) -> FailureLabel:
    user = (f"Test case:\n{case_block(c)}\n\nTries (newest last):\n" + "\n".join(history[-6:])
            + (f"\n\nOn screen at the last failure:\n{hierarchy[:4000]}" if hierarchy else ""))
    try:
        return ask_json(job_id=ctx.job_id, step_key=ctx.step_key, model_kind="fast", prompt="s7_label", user=user,
                        schema=FailureLabel, max_tokens=1000)
    except StepError:
        return FailureLabel(cause="environment", reason="Could not label the failure; see the last error")


def _fix(ctx: StepContext, root: Path, slug: str, f: Flow, c: dict, platform: str, res: RunResult | None,
         run: Run, history: list[str], dev: dict | None = None) -> tuple[str, str] | None:
    """Asks the AI to fix the flow. Returns (cause, reason) if it gives up, else None (the flow was rewritten)."""
    gave_up: dict = {}

    def give_up(a: dict) -> str:
        cause = a["cause"].strip().lower()
        if cause not in BLOCK_CAUSES:
            return f"cause must be one of {', '.join(BLOCK_CAUSES)}"
        gave_up.update(cause=cause, reason=a["reason"])
        return "Noted. Stop here and reply with one line."

    tools = file_tools(root, slug, maestro_bin(), c, ctx.job.feature_key, writable={f.path}, known_ids=id_set(ctx.job_id, ctx.settings))
    tools.append(Tool("give_up", "Stop fixing: the flow can't pass for a reason outside the flow.",
                      {"cause": {"type": "string", "enum": list(BLOCK_CAUSES)},
                       "reason": {"type": "string", "description": "One sentence a QA lead can act on"}}, give_up))
    live = live_screen.open_for(ctx.settings, ctx.job, c, root, slug, device=dev)
    if live:
        tools += live.tools()
    flow_text = (root / f.path).read_text()
    hierarchy = _hierarchy(res)
    user = (f"Platform: {PLATFORM_LABEL.get(platform, platform)}\nFlow file: {f.path}"
            + (f" (run on web through {f.web_path})" if platform == "web" and f.web_path else "")
            + f"\n\nTest case:\n{case_block(c)}\n\nCurrent flow:\n```yaml\n{flow_text}```\n\n"
            f"Failed step: {(res.failed_step if res else '') or 'unknown'}\n"
            f"Maestro error: {((res.error if res else None) or run.error or 'no error text')[:2000]}\n\n"
            f"Elements on screen at the failure (from Maestro's hierarchy):\n{hierarchy[:12000] or '(not captured)'}\n\n"
            f"Earlier tries:\n" + ("\n".join(history[-6:]) or "(none)")
            + live_screen.note(live.device if live else None))
    shot = Path(res.screenshot_path) if res and res.screenshot_path and Path(res.screenshot_path).exists() else None
    try:
        run_agent(job_id=ctx.job_id, step_key=ctx.step_key, model_kind="write", prompt="s7_fix_flow", user=user, tools=tools,
                  images=[shot] if shot else None, max_turns=20, should_stop=ctx.cancel_flag.is_set)
    finally:
        if live:
            live.close()
    if gave_up:
        return gave_up["cause"], gave_up["reason"]
    return None


async def verify_platform(ctx: StepContext, root: Path, slug: str, f: Flow, c: dict, dev: dict, first: dict) -> dict:
    """Runs one flow on one device until passes-in-a-row or tries run out. Returns the platform result."""
    p = dev["platform"]
    want, max_tries = ctx.settings.flows_passes, ctx.settings.flows_tries
    passes, tries, history, run_ids = 0, 0, [], []
    job = ctx.job
    in_code = _ids_in_code(job.id)
    required = {i for i in end_checks((root / f.path).read_text()) if i in in_code}  # what a fix must keep checking
    # a broken subflow (another case's fix may have rewritten it) fails every run the same way: don't spend runs on it
    known = id_set(job.id, ctx.settings)
    errs = lint.errors(lint_case_file(root, f.path, c, job.feature_key, known))
    if errs:
        return {"status": "blocked", "cause": "lint", "reason": f"Fails lint before any run: {errs[0].message}",
                "tries": 0, "run_id": None, "runs": []}
    while True:
        ctx.check_cancel()
        f = save_flow(f, state="running")
        file = f.web_path if p == "web" else f.path
        run = await start_and_wait(ctx, Run(
            job_id=job.id, platform=p, device_id=dev["id"], device_name=dev["name"], source="s7_verify",
            suite_dir=str(root), flows_json=json.dumps([file]), headless=p == "web",
            app_id=app_id_for(job, p) if p != "web" else "", install_build=p != "web"))
        run_ids.append(run.id)
        if run.status == "cancelled":
            raise StepError(f"Run {run.id} was cancelled")
        res = _result(run.id)
        first.setdefault(p, run.status == "passed")
        if run.status == "passed":
            passes += 1
            ctx.log(f"{f.tc_id} passed on {PLATFORM_LABEL[p]} ({passes} of {want} in a row), run {run.id}")
            if passes >= want:
                return {"status": "passed", "passes": passes, "tries": tries, "run_id": run.id, "runs": run_ids}
            continue
        passes = 0
        err = (res.error if res else None) or run.error or "failed without an error message"
        step_txt = (res.failed_step if res else "") or ""
        history.append(f"- run {run.id}: failed at {step_txt or 'start'}: {err[:300]}")
        ctx.warn(f"{f.tc_id} failed on {PLATFORM_LABEL[p]}, run {run.id}: {err[:200]}")
        if run.status == "error" and tries >= 1:  # Maestro itself didn't run twice: not the flow's fault
            return {"status": "blocked", "cause": "environment", "reason": err[:300], "tries": tries, "run_id": run.id, "runs": run_ids}
        sid = _missing_id_in(f"{step_txt} {err}", job.id)
        if sid:
            return {"status": "blocked", "cause": "missing_id", "tries": tries, "run_id": run.id, "runs": run_ids,
                    "reason": f"{sid} is not in the app yet (step 5's proposed_ids.patch has it)"}
        tries += 1
        if tries > max_tries:
            label = await asyncio.to_thread(_label, ctx, c, history, _hierarchy(res))
            return checked_block({"status": "blocked", "cause": label.cause, "reason": label.reason, "tries": tries - 1,
                                  "run_id": run.id, "runs": run_ids}, job.id, err)
        f = save_flow(f, state="fixing", last_error=err[:2000], attempts=f.attempts + 1)
        ctx.log(f"{f.tc_id}: fixing the flow (try {tries} of {max_tries}) for {PLATFORM_LABEL[p]}")
        before = (root / f.path).read_text()
        gave = await asyncio.to_thread(_fix, ctx, root, slug, f, c, p, res, run, history, dev)
        if gave:
            return checked_block({"status": "blocked", "cause": gave[0], "reason": gave[1], "tries": tries,
                                  "run_id": run.id, "runs": run_ids}, job.id, err)
        errs = lint.errors(lint_case_file(root, f.path, c, job.feature_key, known))
        if errs:
            return {"status": "blocked", "cause": "lint", "reason": f"The fix broke a flow convention: {errs[0].message}",
                    "tries": tries, "run_id": run.id, "runs": run_ids}
        dropped = required - end_checks((root / f.path).read_text())
        if required and dropped == required:
            (root / f.path).write_text(before)
            ids = ", ".join(sorted(required))
            history.append(f"  fix {tries}: rejected and put back: it stopped checking {ids}, the case's expected end "
                           "state. Keep that check; if the app can't reach that state with this account, give_up "
                           "with test_data")
            ctx.warn(f"{f.tc_id}: the fix stopped checking {ids} (the case's end state), so it was put back")
            continue
        history.append(f"  fix {tries}: flow rewritten")


async def run(ctx: StepContext) -> StepResult:
    job = ctx.job
    root = suite_root(ctx.settings, job.id)
    if not maestro_bin():
        raise StepError("Maestro CLI not found. Install it (curl -Ls https://get.maestro.mobile.dev | bash), then Retry.")
    by_id = {c["tc_id"]: c for c in flow_cases(job.id)}
    chosen = set(selected_tc_ids(ctx.settings, job.id))
    with session() as s:
        flows = [f for f in s.exec(select(Flow).where(Flow.job_id == job.id).order_by(Flow.id)).all()
                 if f.tc_id in chosen and f.tc_id in by_id]
    no_ids = missing_for(job.id)
    todo = [f for f in flows if f.state != "passed" and not (f.state == "blocked" and f.blocked_reason == "lint")
            and f.tc_id not in no_ids and (root / f.path).exists()]
    unapproved = [f for f in todo if f.approved_at is None]
    if unapproved and ctx.settings.flows_review:
        ctx.log(f"Waiting for you: review {len(unapproved)} flow(s) on the Flows tab and click Approve flows"
                + (f" ({len(todo) - len(unapproved)} already approved)" if len(todo) > len(unapproved) else ""))
        return StepResult("waiting", f"Review {len(unapproved)} flow(s) and click Approve flows")
    if not flows:
        return StepResult("done", "No flows to verify")
    devs = await targets(ctx)
    if not devs and todo:
        raise StepError("No device to run on. Open Flows and runs, Boot a simulator or emulator (or add a web URL), then Retry.")
    ctx.log(f"Verifying {len(todo)} flow(s) on {', '.join(d['name'] for d in devs)}"
            + (f" ({len(flows) - len(todo)} already passed or blocked by lint)" if len(flows) > len(todo) else ""))

    first_pass: dict[int, dict] = {}
    for n, f in enumerate(todo, start=1):
        c = by_id[f.tc_id]
        ctx.progress(f"Verifying {f.tc_id}: {c['title'][:60]}", n - 1, len(todo))
        results = {}
        first: dict = {}
        f = save_flow(f, attempts=0, last_error=None, blocked_reason=None, platform_results_json="{}")
        for dev in devs:
            p = dev["platform"]
            if p not in c["platforms"] or (p == "web" and not f.web_path):
                continue
            results[p] = await verify_platform(ctx, root, Path(f.path).parts[0], f, c, dev, first)
            with session() as s:
                f = s.get(Flow, f.id)
            f = save_flow(f, platform_results_json=json.dumps(results))
        first_pass[f.id] = first
        blocked = {p: r for p, r in results.items() if r["status"] == "blocked"}
        if not results:
            f = save_flow(f, state="ready", last_error="None of this case's platforms has a device or build here")
            ctx.warn(f"{f.tc_id}: none of its platforms ({', '.join(c['platforms'])}) could run here")
        elif blocked:
            p, r = next(iter(blocked.items()))
            f = save_flow(f, state="blocked", blocked_reason=r["cause"], last_error=f"{PLATFORM_LABEL[p]}: {r['reason']}")
            ctx.warn(f"{f.tc_id} blocked on {', '.join(PLATFORM_LABEL[x] for x in blocked)} ({r['cause']}): {r['reason']}")
        else:
            f = save_flow(f, state="passed", last_error=None)
            ctx.log(f"{f.tc_id} passed on {', '.join(PLATFORM_LABEL[x] for x in results)}"
                    + (f" after {f.attempts} fix(es)" if f.attempts else " first time"))

    with session() as s:
        flows = [f for f in s.exec(select(Flow).where(Flow.job_id == job.id)).all() if f.tc_id in chosen]
    n_pass = sum(f.state == "passed" for f in flows)
    causes: dict[str, int] = {}
    for f in flows:
        if f.state == "blocked":
            causes[f.blocked_reason or "unknown"] = causes.get(f.blocked_reason or "unknown", 0) + 1
    tried = [v for v in first_pass.values() if v]
    first_rate = round(100 * sum(all(v.values()) for v in tried) / len(tried)) if tried else None
    metrics = {"flows": len(flows), "verified_now": len(todo), "passed": n_pass, "blocked": causes,
               "first_run_pass_rate_pct": first_rate, "fix_attempts": sum(f.attempts for f in flows if f.tc_id in {t.tc_id for t in todo}),
               "per_flow": {f.tc_id: {"state": f.state, "fixes": f.attempts,
                                      "platforms": json.loads(f.platform_results_json or "{}")} for f in flows}}
    (ctx.artifacts_dir() / "pilot_metrics.json").write_text(json.dumps(metrics, indent=2))
    ctx.log(f"Pilot numbers: first-run pass rate {first_rate if first_rate is not None else '-'}%, "
            f"{metrics['fix_attempts']} fix(es), {n_pass} of {len(flows)} passed", data={"artifact": "pilot_metrics.json"})
    blocked_txt = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in causes.items())
    return StepResult("done", f"{n_pass} of {len(flows)} flows passed" + (f" · blocked: {blocked_txt}" if causes else "")
                      + (f" · first-run pass {first_rate}%" if first_rate is not None else ""))
