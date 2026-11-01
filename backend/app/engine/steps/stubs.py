"""Stub steps: used for dry runs (M1 check) and for steps not built yet."""
from __future__ import annotations

import asyncio

from app.engine.context import StepContext, StepResult

DRY_RUN_DELAY = 1.2  # seconds per stub line; tests patch this to 0


def make_stub(key: str, label: str):
    async def run(ctx: StepContext) -> StepResult:
        ctx.log(f"[dry run] {label}: starting")
        for i in range(1, 4):
            await asyncio.sleep(DRY_RUN_DELAY)
            ctx.check_cancel()
            ctx.progress(f"[dry run] {label}: part {i} of 3", i, 3)
        ctx.log(f"[dry run] {label}: finished")
        return StepResult("done", "Dry run")

    return run


def make_not_built(milestone: str):
    async def run(ctx: StepContext) -> StepResult:
        return StepResult("skipped", f"Not built yet (arrives in {milestone})")

    return run
