"""Step 4: wait for a person. The job shows "waiting for you" until the latest plan version is approved
(POST /api/jobs/{id}/testcases/approve), which runs this step again and moves the pipeline on."""
from __future__ import annotations

from app import versions
from app.engine.context import StepContext, StepError, StepResult


async def run(ctx: StepContext) -> StepResult:
    v = versions.latest(ctx.job_id)
    if v is None:
        raise StepError("There is no test plan to review. Retry step 3.")
    if v.approved_at:
        ctx.log(f"Test plan v{v.version_no} is approved")
        return StepResult("done", f"v{v.version_no} approved")
    ctx.log(f"Waiting for you: review test plan v{v.version_no} in the Test cases tab and click Approve plan")
    return StepResult("waiting", f"Review v{v.version_no} and click Approve plan")
