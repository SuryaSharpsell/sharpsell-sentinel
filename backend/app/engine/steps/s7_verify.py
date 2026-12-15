"""Step 7: run the suite, then fix only what fails. (It took over step 8: its suite run is the report's run.)

1. The suite run: every approved flow runs once, as one Maestro run per feature group and platform (iOS, Android,
   web when the case and job have it), in file order with the app kept running between cases, as CI runs it.
   A flow that passes there is passed.
2. Each flow that failed runs again on its own. If it passes alone it is passed, with a note: flaky, or a flow
   before it left the app in the wrong state (the flaky-history work will watch these). If it fails alone, the AI
   (prompt s7_fix_flow) gets the error, failed step, on-screen elements from Maestro's hierarchy and the screenshot,
   and either fixes the flow (lint must pass) or gives up with a cause. A fixed flow must pass [flows] passes runs
   in a row (default 2) on its own; a fix changes the flow for every platform, so the others are checked again.
   After [flows] tries fixes (default 5) the platform is blocked, labelled by the fast model (s7_label):
   missing_id, app_bug, test_data or environment. A selector whose ID step 5 marked missing blocks at once
   (missing_id) without paying for a fix.
Admin settings: flows whose cases need settings of the admin panel ("# Admin: ..." in the flow, see
maestro/admin_setup.py) run apart from the others, one Maestro run per set of settings, normal values first. A
failed admin setup blocks them as admin_setup at once: the app wasn't tested, so there is nothing for the AI to fix.
Two checks on the AI: a fix that stops checking the flow's end state (the IDs it asserts after its last action,
when the app code has them) is put back and counts as a try, so a test can't be gutted into a pass; and a
missing_id block naming an ID the app code has is relabelled test_data (the ID exists, it wasn't on screen).
Step 7 is done when every flow is passed or blocked; blocked flows don't fail it. It records the pilot
numbers (suite-run pass rate, fixes) in artifacts/pilot_metrics.json. A job with no flows of its own runs the app
repo's default suite once, for the report.
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from sqlmodel import select

from app.agents.claude import Tool, ask_json, run_agent
from app.agents.schemas import BLOCK_CAUSES, FailureLabel
from app.db import session
from app.db.models import Flow, IdContract, Run, RunResult, now
from app.engine.context import StepContext, StepError, StepResult
from app.engine.steps.s5_ids import id_set, missing_for
from app.engine.steps.s6_write_flows import case_block, lint_case_file, save_flow
from app.maestro import admin_setup, devices, lint, live as live_screen, priority_tags, testdata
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
    note = ctx.app_note()
    user = ((f"{note}\n\n" if note else "")
            + f"Platform: {PLATFORM_LABEL.get(platform, platform)}\nFlow file: {f.path}"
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


class Paused(Exception):
    """Pause was asked: stop at this safe point (between Maestro runs)."""


def pause_point(ctx: StepContext) -> None:
    if ctx.pause_requested():
        raise Paused()


SUITE_SOURCE = "s7_suite"  # the suite runs (the report's runs); single-flow re-runs and fix checks are s7_verify


@dataclass
class Track:
    """One flow on one platform while step 7 works on it."""
    flow_id: int
    tc_id: str
    p: str
    dev: dict
    file: str  # what runs: the flow, or its web wrapper on web
    group: str  # the flow's feature-group folder: its suite run
    required: set[str]  # the end-state IDs a fix must keep checking
    need: int = 1  # passes in a row it still needs: 1 to clear a suite failure, [flows] passes after a fix
    passes: int = 0
    tries: int = 0
    env_errors: int = 0
    passed_text: str = ""  # the flow's YAML when this platform last passed
    note: str = ""
    history: list[str] = field(default_factory=list)
    run_ids: list[int] = field(default_factory=list)
    needs: str = ""  # the admin settings it needs (admin_setup.key_of): flows with the same ones run together
    result: dict | None = None  # set when passed or blocked

    def done(self, status: str, **kw) -> None:
        self.result = {"status": status, "passes": self.passes, "tries": self.tries,
                       "run_id": self.run_ids[-1] if self.run_ids else None, "runs": self.run_ids,
                       **({"note": self.note} if self.note else {}), **kw}


def _flow(flow_id: int) -> Flow:
    with session() as s:
        return s.get(Flow, flow_id)


async def suite_run(ctx: StepContext, root: Path, dev: dict, files: list[str], source: str = "s7_verify") -> tuple[Run, dict[str, RunResult]]:
    """One Maestro run of these files in order, the way the suite runs them: the app keeps running between them.
    Returns the run and each flow's result by file name (Maestro's MAESTRO_FILENAME)."""
    p = dev["platform"]
    run = await start_and_wait(ctx, Run(
        job_id=ctx.job.id, platform=p, device_id=dev["id"], device_name=dev["name"], source=source,
        suite_dir=str(root), flows_json=json.dumps(files), headless=p == "web",
        app_id=app_id_for(ctx.job, p) if p != "web" else "", install_build=p != "web"))
    if run.status == "cancelled":
        raise StepError(f"Run {run.id} was cancelled")
    with session() as s:
        res = s.exec(select(RunResult).where(RunResult.run_id == run.id)).all()
    return run, {r.flow_file: r for r in res}


def admin_failed(run: Run) -> str | None:
    """Why the admin settings this run needs could not be set (its flows didn't run), or None."""
    info = json.loads(run.admin_json or "{}")
    if info.get("status") != "failed":
        return None
    return f"Admin setup failed ({info.get('needs') or 'settings'}), so the app was not tested: {info.get('error') or 'no message'}"


async def _failed(ctx: StepContext, root: Path, t: Track, c: dict, run: Run, res: RunResult | None) -> None:
    """A flow failed on its own: block it, or have the AI fix it (it then has to pass [flows] passes runs in a row)."""
    job = ctx.job
    p, max_tries = t.p, ctx.settings.flows_tries
    t.passes = 0
    if why := admin_failed(run):
        ctx.warn(f"{t.tc_id}, run {run.id}: {why[:300]}")
        return t.done("blocked", cause="admin_setup", reason=why[:600])
    err = (res.error if res else None) or run.error or "failed without an error message"
    step_txt = (res.failed_step if res else "") or ""
    t.history.append(f"- run {run.id}: failed at {step_txt or 'start'}: {err[:300]}")
    ctx.warn(f"{t.tc_id} failed on {PLATFORM_LABEL[p]} on its own, run {run.id}: {err[:200]}")
    if res is None and run.status == "error":  # Maestro itself didn't run: the device or Maestro, not the flow
        t.env_errors += 1
        if t.env_errors >= 2:
            t.done("blocked", cause="environment", reason=err[:300])
        return
    sid = _missing_id_in(f"{step_txt} {err}", job.id)
    if sid:
        return t.done("blocked", cause="missing_id", reason=f"{sid} is not in the app yet (step 5's proposed_ids.patch has it)")
    if t.tries >= max_tries:
        label = await asyncio.to_thread(_label, ctx, c, t.history, _hierarchy(res))
        return t.done("blocked", **checked_block({"cause": label.cause, "reason": label.reason}, job.id, err))
    t.tries += 1
    f = _flow(t.flow_id)
    f = save_flow(f, state="fixing", last_error=err[:2000], attempts=f.attempts + 1)
    ctx.log(f"{t.tc_id}: fixing the flow (try {t.tries} of {max_tries}) for {PLATFORM_LABEL[p]}")
    before = (root / f.path).read_text()
    gave = await asyncio.to_thread(_fix, ctx, root, Path(f.path).parts[0], f, c, p, res, run, t.history, t.dev)
    if gave:
        return t.done("blocked", **checked_block({"cause": gave[0], "reason": gave[1]}, job.id, err))
    errs = lint.errors(await asyncio.to_thread(lint_case_file, root, f.path, c, job.feature_key, id_set(job.id, ctx.settings)))
    if errs:
        return t.done("blocked", cause="lint", reason=f"The fix broke a flow convention: {errs[0].message}")
    priority_tags.sync_admin(root / f.path, c)  # the fix rewrote the file: its Admin lines are the case's
    dropped = t.required - end_checks((root / f.path).read_text())
    if t.required and dropped == t.required:
        (root / f.path).write_text(before)
        ids = ", ".join(sorted(t.required))
        t.history.append(f"  fix {t.tries}: rejected and put back: it stopped checking {ids}, the case's expected end "
                         "state. Keep that check; if the app can't reach that state with this account, give_up "
                         "with test_data")
        ctx.warn(f"{t.tc_id}: the fix stopped checking {ids} (the case's end state), so it was put back")
        return
    t.history.append(f"  fix {t.tries}: flow rewritten")
    t.need = ctx.settings.flows_passes  # a fixed flow proves the fix: passes in a row


async def settle(ctx: StepContext, root: Path, t: Track, c: dict, source: str = "s7_verify") -> None:
    """Runs one flow on its own until it has the passes it needs, or is blocked."""
    while t.result is None:
        ctx.check_cancel()
        pause_point(ctx)
        save_flow(_flow(t.flow_id), state="running")
        run, results = await suite_run(ctx, root, t.dev, [t.file], source)
        t.run_ids.append(run.id)
        r = results.get(Path(t.file).stem)
        if r and r.status == "passed":
            t.passes += 1
            ctx.log(f"{t.tc_id} passed on its own on {PLATFORM_LABEL[t.p]} ({t.passes} of {t.need}), run {run.id}")
            if t.passes >= t.need:
                t.passed_text = (root / _flow(t.flow_id).path).read_text()
                t.done("passed")
            continue
        await _failed(ctx, root, t, c, run, r)


async def verify(ctx: StepContext, root: Path, todo: list[Flow], by_id: dict[str, dict], devs: list[dict]) -> tuple[dict[int, dict], bool]:
    """The suite run, then the failures. Every flow runs once as part of its feature group's suite run (one Maestro
    run per group and platform: the report's run). A flow that passes there is passed. One that fails is run again
    on its own first: if it passes alone it is passed with a note (flaky, or a flow before it left the app in the
    wrong state); if not, the AI fixes it, and a fixed flow must pass [flows] passes runs in a row on its own.
    A fix changes the flow for every platform, so its other platforms are checked again too.
    Pause stops between Maestro runs: finished flows keep their result, the rest go back to "ready" for Continue.
    Returns ({flow id: {platform: passed in the suite run}}, paused)."""
    job = ctx.job
    in_code = _ids_in_code(job.id)
    known = id_set(job.id, ctx.settings)
    tracks: list[Track] = []
    pre: dict[int, dict] = {}  # flows blocked before any run
    for f in todo:
        c = by_id[f.tc_id]
        save_flow(f, attempts=0, last_error=None, blocked_reason=None, platform_results_json="{}")
        plats = [d for d in devs if d["platform"] in c["platforms"] and (d["platform"] != "web" or f.web_path)]
        # a broken subflow (another case's fix may have rewritten it) fails every run the same way: don't spend runs on it.
        # In a thread: lint runs `maestro check-syntax` (a JVM start per flow), which would freeze the server.
        errs = lint.errors(await asyncio.to_thread(lint_case_file, root, f.path, c, job.feature_key, known))
        if errs:
            pre[f.id] = {d["platform"]: {"status": "blocked", "cause": "lint", "reason": f"Fails lint before any run: {errs[0].message}",
                                         "tries": 0, "run_id": None, "runs": []} for d in plats}
            continue
        # a value the flow needs and test data doesn't have: it would type "undefined" and maybe pass anyway
        miss = testdata.plan(job.environment, root, [f.path], ctx.settings)[1][f.path]
        if miss:
            pre[f.id] = {d["platform"]: {"status": "blocked", "cause": "test_data", "tries": 0, "run_id": None, "runs": [],
                                         "reason": f"No test data for {', '.join(miss)} ({job.environment}). Add it on the "
                                                   "Runs tab (Test data), then Continue."} for d in plats}
            continue
        # admin settings that can't be set up (no URL, no normal value to go back to, a typo): say so without a run
        why = None if ctx.settings.is_web_app(job.app) else admin_setup.check_files(job.id, root, [f.path], ctx.settings)
        if why:
            pre[f.id] = {d["platform"]: {"status": "blocked", "cause": "admin_setup", "tries": 0, "run_id": None, "runs": [],
                                         "reason": why} for d in plats}
            continue
        needs = admin_setup.key_of(admin_setup.flows_needs(root, [f.path], ctx.settings)[0])
        required = {i for i in end_checks((root / f.path).read_text()) if i in in_code}
        tracks += [Track(f.id, f.tc_id, d["platform"], d, f.web_path if d["platform"] == "web" else f.path,
                         Path(f.path).parts[0], required, needs=needs) for d in plats]

    first: dict[int, dict] = {}
    paused = False
    try:
        await _suite_and_failures(ctx, root, tracks, by_id, devs, first)
    except Paused:
        paused = True
        ctx.log("Paused after the run in progress. Continue runs the flows that haven't passed yet.")

    # each flow's outcome: passed on every platform it ran on, else blocked by its first blocked platform
    for f in todo:
        mine = {t.p: t.result for t in tracks if t.flow_id == f.id}
        if paused and f.id not in pre and (not mine or any(r is None for r in mine.values())):
            save_flow(_flow(f.id), state="ready", last_error=None,
                      platform_results_json=json.dumps({p: r for p, r in mine.items() if r}))
            continue
        results = pre.get(f.id) or mine
        f = save_flow(_flow(f.id), platform_results_json=json.dumps(results))
        blocked = {p: r for p, r in results.items() if r and r["status"] == "blocked"}
        if not results:
            save_flow(f, state="ready", last_error="None of this case's platforms has a device or build here")
            ctx.warn(f"{f.tc_id}: none of its platforms ({', '.join(by_id[f.tc_id]['platforms'])}) could run here")
        elif blocked:
            p, r = next(iter(blocked.items()))
            save_flow(f, state="blocked", blocked_reason=r["cause"], last_error=f"{PLATFORM_LABEL[p]}: {r['reason']}")
            ctx.warn(f"{f.tc_id} blocked on {', '.join(PLATFORM_LABEL[x] for x in blocked)} ({r['cause']}): {r['reason']}")
        else:
            save_flow(f, state="passed", last_error=None)
            how = (f"after {f.attempts} fix(es)" if f.attempts else "in the suite run"
                   if all(first.get(f.id, {}).values()) else "on its own (it failed in the suite run)")
            ctx.log(f"{f.tc_id} passed on {', '.join(PLATFORM_LABEL[x] for x in results)} {how}")
    return first, paused


async def _suite_and_failures(ctx: StepContext, root: Path, tracks: list[Track], by_id: dict[str, dict],
                              devs: list[dict], first: dict[int, dict]) -> None:
    # 1. The suite run: each group once per platform, every flow in it. Flows that need other admin settings than the
    # normal ones run after the rest, set by set, so the admin panel is opened once per set.
    batches = [(d, g, sorted((t for t in tracks if t.p == d["platform"] and t.group == g and t.needs == n), key=lambda t: t.file))
               for n in sorted({t.needs for t in tracks}) for d in devs
               for g in sorted({t.group for t in tracks if t.p == d["platform"] and t.needs == n})]
    failed: list[Track] = []
    for n, (dev, group, batch) in enumerate(batches, start=1):
        ctx.check_cancel()
        pause_point(ctx)
        p = dev["platform"]
        ctx.progress(f"Suite run: {group}/ on {PLATFORM_LABEL[p]} ({len(batch)} flow(s))", n - 1, len(batches))
        for t in batch:
            save_flow(_flow(t.flow_id), state="running")
        run, results = await suite_run(ctx, root, dev, [t.file for t in batch], source=SUITE_SOURCE)
        bad = []
        if why := admin_failed(run):
            ctx.warn(f"Run {run.id} on {PLATFORM_LABEL[p]}, {len(batch)} flow(s): {why[:300]}")
            for t in batch:
                t.run_ids.append(run.id)
                first.setdefault(t.flow_id, {})[p] = False
                t.done("blocked", cause="admin_setup", reason=why[:600])
            continue
        for t in batch:
            t.run_ids.append(run.id)
            r = results.get(Path(t.file).stem)
            first.setdefault(t.flow_id, {})[p] = bool(r and r.status == "passed")
            if r and r.status == "passed":
                t.passes = 1
                t.passed_text = (root / _flow(t.flow_id).path).read_text()
                t.done("passed")
            else:
                bad.append(t)
        failed += bad
        ctx.log(f"Suite run {run.id}, {group}/ on {PLATFORM_LABEL[p]}: {len(batch) - len(bad)} of {len(batch)} passed"
                + (f" (Maestro didn't run: {(run.error or '')[:160]})" if not results else "")
                + (f"; running {', '.join(t.tc_id for t in bad)} on their own next" if bad else ""))

    # 2. Each failure on its own: passes alone, or gets fixed
    queue = list(failed)
    while queue:
        ctx.check_cancel()
        pause_point(ctx)
        t = queue.pop(0)
        if t.result is not None:
            continue
        ctx.progress(f"Checking {t.tc_id} on {PLATFORM_LABEL[t.p]}", len(failed) - len(queue) - 1, max(len(failed), 1))
        await settle(ctx, root, t, by_id[t.tc_id])
        if t.result["status"] == "passed" and t.tries == 0:
            t.note = "Failed in the suite run but passed on its own: flaky, or a flow before it left the app in the wrong state"
            t.result["note"] = t.note
            ctx.warn(f"{t.tc_id} on {PLATFORM_LABEL[t.p]}: {t.note[0].lower() + t.note[1:]}")
        text = (root / _flow(t.flow_id).path).read_text()
        for o in tracks:  # the fix changed the flow: its passes on other platforms were for the old one
            if o is not t and o.flow_id == t.flow_id and o.result and o.result["status"] == "passed" and o.passed_text != text:
                ctx.log(f"{o.tc_id}: the flow changed, so it runs again on {PLATFORM_LABEL[o.p]}")
                o.result, o.passes, o.need = None, 0, ctx.settings.flows_passes
                queue.append(o)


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
    # every runnable flow is in the suite run (passed ones too: the run is the report's), not ones lint or a
    # missing ID already blocked
    todo = [f for f in flows if not (f.state == "blocked" and f.blocked_reason in ("lint", "missing_id"))
            and f.tc_id not in no_ids and (root / f.path).exists()]
    unapproved = [f for f in todo if f.approved_at is None]
    if unapproved and ctx.settings.flows_review:
        ctx.log(f"Waiting for you: review {len(unapproved)} flow(s) on the Flows tab and click Approve flows"
                + (f" ({len(todo) - len(unapproved)} already approved)" if len(todo) > len(unapproved) else ""))
        return StepResult("waiting", f"Review {len(unapproved)} flow(s) and click Approve flows")
    if not flows:  # nothing of its own: the app repo's default suite, once, for the report
        from app.engine.steps import s8_run
        return await s8_run.run(ctx)
    # A session is one full pass of step 7 (the report's suite runs since it started). Continue (mode resume) adds to
    # the open session: flows that passed stay passed and aren't run again; the rest (not run yet, failed) run.
    mode = ctx.options.get("s7_mode") or "all"
    sess_file = ctx.artifacts_dir() / "s7_session.json"
    sess = json.loads(sess_file.read_text()) if mode == "resume" and sess_file.exists() else {}
    if not sess:
        sess = {"started": now().isoformat(), "first": {}}
    kept = [f for f in todo if f.state == "passed"] if mode == "resume" else []
    todo = [f for f in todo if f not in kept]
    if not todo:
        return StepResult("done", f"All {len(kept)} flows had passed; nothing left to run")
    if missing := ctx.settings.missing_login():
        raise StepError(f"{' and '.join(missing)} not set, so no flow can log in. Add the test account to .env next to the "
                        "README, restart Test Pilot, then Retry.")
    devs = await targets(ctx)
    if not devs:
        raise StepError("No device to run on. Open Flows and runs, Boot a simulator or emulator (or add a web URL), then Retry.")
    sess_file.write_text(json.dumps(sess))
    ctx.log(("Continuing the suite run: " if kept else "Running the suite: ")
            + f"{len(todo)} flow(s) on {', '.join(d['name'] for d in devs)}, one run per feature group"
            + (f"; {len(kept)} passed earlier and are kept" if kept else "")
            + (f" ({len(flows) - len(todo) - len(kept)} blocked by lint or a missing ID)" if len(flows) > len(todo) + len(kept) else ""))

    url = None if ctx.settings.is_web_app(job.app) else admin_setup.job_url(job.id)
    with runs.admin_hold(url):  # settings stay between the runs, and are put back when this step stops
        first_now, paused = await verify(ctx, root, todo, by_id, devs)
    sess["first"].update({str(k): v for k, v in first_now.items()})
    sess_file.write_text(json.dumps(sess))
    first_pass = sess["first"]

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
    ctx.log(f"Pilot numbers: suite-run pass rate {first_rate if first_rate is not None else '-'}%, "
            f"{metrics['fix_attempts']} fix(es), {n_pass} of {len(flows)} passed", data={"artifact": "pilot_metrics.json"})
    blocked_txt = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in causes.items())
    if paused:
        left = sum(f.state not in ("passed", "blocked") for f in flows)
        return StepResult("waiting", f"Paused: {n_pass} of {len(flows)} flows passed so far · Continue runs the other {left}"
                          + (f" · blocked: {blocked_txt}" if causes else ""))
    return StepResult("done", f"{n_pass} of {len(flows)} flows passed" + (f" · blocked: {blocked_txt}" if causes else "")
                      + (f" · {first_rate}% passed in the suite run" if first_rate is not None else ""))
