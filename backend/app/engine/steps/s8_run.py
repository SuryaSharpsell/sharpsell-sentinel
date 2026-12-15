"""The app repo's default suite for a job with no flows of its own (it used to be step 8; step 7 runs a job's
own flows as suite runs now). Runs the job's suite the way run_report.sh does, on each platform the job has a build for and a booted
device (web when it has a web URL), and save the results (run_results). The suite is the flows step 7 passed,
from the draft suite; a job without any runs the app repo's default suite. Failing flows don't fail the step;
no device does."""
from __future__ import annotations

import asyncio
import json

from app.db import session
from app.db.models import Input, Run
from app.engine.context import StepContext, StepError, StepResult
from app.maestro import devices
from app.db.models import Flow
from app.engine.steps.s7_verify import device_for
from app.maestro.runner import PLATFORM_LABEL, app_id_for, build_for, maestro_bin, runs
from app.maestro.workspace import selected_tc_ids, suite_root
from sqlmodel import select


def passed_flows(ctx: StepContext) -> list[Flow]:
    chosen = set(selected_tc_ids(ctx.settings, ctx.job_id))
    with session() as s:
        return [f for f in s.exec(select(Flow).where(Flow.job_id == ctx.job_id, Flow.state == "passed").order_by(Flow.id)).all()
                if f.tc_id in chosen]


async def run(ctx: StepContext) -> StepResult:
    if not maestro_bin():
        raise StepError("Maestro CLI not found. Install it (curl -Ls https://get.maestro.mobile.dev | bash), then Retry.")
    if ctx.settings.is_web_app(ctx.job.app):
        raise StepError("This job has no flows to run. Pick cases on the Flows tab and write their flows (step 6), then Retry.")
    if not ctx.settings.maestro_dir.is_dir():
        raise StepError(f"Maestro suite not found at {ctx.settings.maestro_dir}. Fix app_repo_path in config.toml, then Retry.")
    job = ctx.job
    platforms = [p for p in ("ios", "android") if build_for(job.id, p)]
    if not platforms and ctx.inputs("web_url"):
        platforms = ["web"]
    if not platforms:
        raise StepError("The job has no build to run. Add an APK or iOS simulator .app (New job), then Retry.")
    booted = [d for d in await asyncio.to_thread(devices.list_devices) if d["state"] == "booted"]
    targets = []
    for p in platforms:
        dev = await device_for(ctx, p, booted)
        if dev:
            targets.append(dev)
    web_passed = any("web" in json.loads(f.platform_results_json or "{}") for f in passed_flows(ctx))
    if web_passed and ctx.inputs("web_url") and not any(t["platform"] == "web" for t in targets):
        targets.append({"id": "chromium", "name": "Chrome (Maestro)", "platform": "web"})
    if not targets:
        names = " or ".join(PLATFORM_LABEL[p] for p in platforms)
        raise StepError(f"No {names} simulator/emulator is running. Open Flows and runs, click Boot, wait for it to start, then Retry this step.")

    mine = passed_flows(ctx)
    suite = str(suite_root(ctx.settings, job.id)) if mine else None
    parts = []
    for dev in targets:
        ctx.check_cancel()
        p = dev["platform"]
        files = [f.web_path if p == "web" else f.path for f in mine
                 if p in (json.loads(f.platform_results_json or "{}")) and (p != "web" or f.web_path)]
        if mine and not files:
            ctx.warn(f"No passed flow runs on {PLATFORM_LABEL[p]}, so it is skipped")
            continue
        r = Run(job_id=job.id, platform=p, device_id=dev["id"], device_name=dev["name"], source="s7_suite",
                suite_dir=suite, flows_json=json.dumps(files), headless=p == "web" and bool(mine),
                app_id=app_id_for(job, p) if p != "web" else "")
        with session() as s:
            s.add(r)
            s.commit()
            s.refresh(r)
        ctx.log(f"Running {f'{len(files)} passed flow(s)' if mine else 'the default suite'} on "
                f"{PLATFORM_LABEL[dev['platform']]} ({dev['name']}), run {r.id}")
        task = runs.start(r.id)
        try:
            done = await asyncio.shield(task)
        except asyncio.CancelledError:
            runs.cancel(r.id)
            await asyncio.wait([task], timeout=20)
            raise
        if done.status == "cancelled":
            raise StepError(f"Run {done.id} on {dev['name']} was cancelled")
        if done.status == "error":
            raise StepError(f"Run {done.id} on {dev['name']} failed to run: {(done.error or '')[:300]}")
        parts.append(f"{PLATFORM_LABEL[dev['platform']]} {done.passed}/{done.passed + done.failed} passed")
    return StepResult("done", " · ".join(parts))
