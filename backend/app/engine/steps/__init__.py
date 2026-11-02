"""The 9 pipeline steps, in order. Each step is an async `run(ctx) -> StepResult`.

"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable

from app.engine.context import StepContext, StepResult
from app.engine.steps import (s1_ingest, s2_requirements, s3_plan, s4_review, s5_ids, s6_write_flows, s7_verify,
                              s8_run, s9_report, stubs)

StepFn = Callable[[StepContext], Awaitable[StepResult]]


@dataclass(frozen=True)
class StepDef:
    key: str
    label: str
    milestone: str
    run: StepFn | None  # None = not built yet


STEPS: list[StepDef] = [
    StepDef("s1_ingest", "Read inputs", "M2", s1_ingest.run),
    StepDef("s2_requirements", "Find requirements and PRD gaps", "M2", s2_requirements.run),
    StepDef("s3_plan", "Write test plan", "M3", s3_plan.run),
    StepDef("s4_review", "Review and approve plan", "M3", s4_review.run),
    StepDef("s5_ids", "Check element IDs", "M5", s5_ids.run),
    StepDef("s6_write_flows", "Write Maestro flows", "M5", s6_write_flows.run),
    StepDef("s7_verify", "Run and fix flows", "M5", s7_verify.run),
    StepDef("s8_run", "Run suite", "M4", s8_run.run),
    StepDef("s9_report", "Report", "M4", s9_report.run),
]

STEP_KEYS = [s.key for s in STEPS]
BY_KEY = {s.key: s for s in STEPS}


def runner_for(step: StepDef, dry_run: bool) -> StepFn:
    if dry_run:
        return stubs.make_stub(step.key, step.label)
    if step.run is None:
        return stubs.make_not_built(step.milestone)
    return step.run
