"""Step 8: run the suite the way run_report.sh does, on each platform the job has a build for and a booted
device, and save the results (run_results). Failing flows don't fail the step; no device does."""
from __future__ import annotations

import asyncio
import json

from app.db import session
from app.db.models import Input, Run
from app.engine.context import StepContext, StepError, StepResult
from app.maestro import devices
from app.maestro.runner import PLATFORM_LABEL, app_id_for, build_for, maestro_bin, runs
from sqlmodel import select


async def run(ctx: StepContext) -> StepResult:
    if not maestro_bin():
        raise StepError("Maestro CLI not found. Install it (curl -Ls https://get.maestro.mobile.dev | bash), then Retry.")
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
        dev = next((d for d in booted if d["platform"] == p), None)
        if dev:
            targets.append(dev)
        else:
            ctx.warn(f"No {PLATFORM_LABEL[p]} device is running, so {PLATFORM_LABEL[p]} is skipped")
    if not targets:
        names = " or ".join(PLATFORM_LABEL[p] for p in platforms)
        raise StepError(f"No {names} simulator/emulator is running. Open Flows and runs, click Boot, wait for it to start, then Retry this step.")

    parts = []
    for dev in targets:
        ctx.check_cancel()
        r = Run(job_id=job.id, platform=dev["platform"], device_id=dev["id"], device_name=dev["name"], source="s8_run",
                flows_json=json.dumps([]), app_id=app_id_for(job, dev["platform"]) if dev["platform"] != "web" else "")
        with session() as s:
            s.add(r)
            s.commit()
            s.refresh(r)
        ctx.log(f"Running the default suite on {PLATFORM_LABEL[dev['platform']]} ({dev['name']}), run {r.id}")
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
