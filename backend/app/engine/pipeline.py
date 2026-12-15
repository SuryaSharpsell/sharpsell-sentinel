"""Runs a job's steps in order, saves state, emits events. One asyncio task per running job."""
from __future__ import annotations

import asyncio
import logging
import threading
import traceback

from sqlmodel import select

from app.config import get_settings
from app.db import session
from app.db.models import Job, JobStep, now
from app.engine.context import Cancelled, StepContext, StepError
from app.engine.steps import BY_KEY, STEP_KEYS, STEPS, runner_for
from app.events import bus
from app.keepawake import held

log = logging.getLogger("testpilot.pipeline")


def create_steps(job_id: str) -> None:
    with session() as s:
        for i, step in enumerate(STEPS):
            s.add(JobStep(job_id=job_id, step_key=step.key, order=i + 1))
        s.commit()


def _set_job(job_id: str, status: str | None = None, current_step: str | None = None, msg: str = "") -> None:
    with session() as s:
        job = s.get(Job, job_id)
        if job is None:
            return
        if status:
            job.status = status
        if current_step is not None:
            job.current_step = current_step
        job.updated_at = now()
        s.add(job)
        s.commit()
        status_now = job.status
    bus.emit(job_id, "job.status", msg, status=status_now, data={"current_step": current_step})


def _set_step(job_id: str, key: str, status: str, *, error: str | None = None, summary: str | None = None) -> None:
    with session() as s:
        st = s.exec(select(JobStep).where(JobStep.job_id == job_id, JobStep.step_key == key)).one()
        st.status = status
        if status == "running":
            st.started_at = now()
            st.ended_at = None
            st.error = None
            st.summary = None
        elif status in ("done", "failed", "skipped", "waiting"):
            st.ended_at = now()
        if error is not None:
            st.error = error
        if summary is not None:
            st.summary = summary
        s.add(st)
        s.commit()
    label = BY_KEY[key].label
    if status == "skipped":  # quiet: refresh the tracker without a log line
        bus.emit(job_id, "step.status", "", step=key, status=status, data={"summary": summary})
        return
    bus.emit(
        job_id,
        "step.status",
        f"{label}: {summary or error or status}",
        step=key,
        status=status,
        level="error" if status == "failed" else "info",
        data={"summary": summary, "error": error},
    )


class Pipeline:
    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}
        self._cancel_flags: dict[str, threading.Event] = {}
        self._pause_flags: dict[str, threading.Event] = {}

    def is_running(self, job_id: str) -> bool:
        t = self._tasks.get(job_id)
        return t is not None and not t.done()

    def start(self, job_id: str, from_step: str | None = None, options: dict | None = None) -> None:
        """Runs the job from its first unfinished step (or from `from_step`). `options` reach every step's context
        (step 7: {"s7_mode": "resume"} runs only the flows that haven't passed)."""
        if self.is_running(job_id):
            raise RuntimeError("Job is already running")
        if from_step:
            idx = STEP_KEYS.index(from_step)
            with session() as s:
                for st in s.exec(select(JobStep).where(JobStep.job_id == job_id)).all():
                    if STEP_KEYS.index(st.step_key) >= idx:
                        st.status, st.error, st.summary, st.started_at, st.ended_at = "pending", None, None, None, None
                        s.add(st)
                s.commit()
        flag = threading.Event()
        self._cancel_flags[job_id] = flag
        self._pause_flags[job_id] = threading.Event()
        self._tasks[job_id] = asyncio.create_task(self._run(job_id, flag, self._pause_flags[job_id], dict(options or {})))

    def pause(self, job_id: str) -> bool:
        """Asks the running step to stop at its next safe point (step 7: after the Maestro run in progress)."""
        flag = self._pause_flags.get(job_id)
        if not flag or not self.is_running(job_id):
            return False
        flag.set()
        return True

    def pausing(self, job_id: str) -> bool:
        flag = self._pause_flags.get(job_id)
        return bool(flag and flag.is_set() and self.is_running(job_id))

    def cancel(self, job_id: str) -> bool:
        flag = self._cancel_flags.get(job_id)
        task = self._tasks.get(job_id)
        if not flag or not task or task.done():
            return False
        flag.set()
        task.cancel()
        return True

    async def wait(self, job_id: str) -> None:
        t = self._tasks.get(job_id)
        if t:
            try:
                await t
            except asyncio.CancelledError:
                pass

    async def _run(self, job_id: str, cancel_flag: threading.Event, pause_flag: threading.Event, options: dict) -> None:
        settings = get_settings()
        with session() as s:
            job = s.get(Job, job_id)
            dry_run = bool(job and job.dry_run)
            settings = settings.for_app(job.app) if job else settings
            steps = {st.step_key: st for st in s.exec(select(JobStep).where(JobStep.job_id == job_id)).all()}

        _set_job(job_id, "running", msg="Job started" if not any(st.status == "done" for st in steps.values()) else "Job resumed")
        current = None
        try:
            with held():  # a sleeping Mac stalls the device and the local model
                for step in STEPS:
                    if steps[step.key].status in ("done", "skipped"):
                        continue
                    if step.run is None and not dry_run:  # not built yet: mark quietly, don't "start" it
                        _set_step(job_id, step.key, "skipped", summary=f"Not built yet (arrives in {step.milestone})")
                        continue
                    current = step.key
                    _set_job(job_id, "running", current_step=step.key)
                    _set_step(job_id, step.key, "running")
                    ctx = StepContext(job_id=job_id, step_key=step.key, settings=settings, cancel_flag=cancel_flag,
                                      pause_flag=pause_flag, options=options)
                    result = await runner_for(step, dry_run)(ctx)
                    _set_step(job_id, step.key, result.status, summary=result.summary)
                    if result.status == "waiting":
                        _set_job(job_id, "waiting", msg=f"Waiting for you: {step.label}")
                        return
                _set_job(job_id, "done", current_step="", msg="Job finished")
        except (asyncio.CancelledError, Cancelled):
            if current:
                _set_step(job_id, current, "failed", error="Cancelled by user")
            _set_job(job_id, "cancelled", msg="Job cancelled")
        except StepError as e:
            _set_step(job_id, current, "failed", error=str(e))
            _set_job(job_id, "failed", msg=f"Step failed: {e}")
        except Exception as e:  # unexpected: keep the traceback in the log
            log.exception("step %s crashed", current)
            tb = traceback.format_exc(limit=6)
            if current:
                _set_step(job_id, current, "failed", error=f"{type(e).__name__}: {e}")
                bus.emit(job_id, "log", "Technical details", step=current, level="error", data={"traceback": tb})
            _set_job(job_id, "failed", msg=f"Unexpected error: {e}")


pipeline = Pipeline()


def recover_interrupted_jobs() -> None:
    """Jobs that were running when the server stopped are marked failed so the user can retry."""
    with session() as s:
        jobs = s.exec(select(Job).where(Job.status == "running")).all()
        ids = [(j.id, j.current_step) for j in jobs]
    for job_id, step in ids:
        if step:
            _set_step(job_id, step, "failed", error="Test Pilot was stopped during this step. Click Retry.")
        _set_job(job_id, "failed", msg="Interrupted by a server restart")
