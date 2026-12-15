"""Deleting a job: its rows, its files (data/jobs/<id>) and its git worktree (data/worktrees/<id>).

The job's local branch testpilot/<slug> in the app repo is kept: it holds work that was committed, and Test Pilot
never deletes branches. Flows the job passed leave the shared suite (it is rebuilt from the remaining jobs).
A job can't be deleted while a step or a run of it is working, and the hidden Suite job can't be deleted at all.
"""
from __future__ import annotations

import json
import shutil
import subprocess

from sqlmodel import delete, select

from app.config import Settings, get_settings
from app.db import session
from app.db.models import (Event, Flow, IdContract, Input, Job, JobStep, LlmCall, PrdGap, Requirement, Run, RunResult,
                           Screen, TestCase, TestcaseVersion)
from app.maestro import admin_setup, library

ACTIVE_RUN = ("queued", "running")


class DeleteError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def _branch(settings: Settings, job_id: str) -> str | None:
    """The local branch step 9 committed to, from the job's summary."""
    p = settings.data_dir / "jobs" / job_id / "artifacts" / "summary.json"
    try:
        return (json.loads(p.read_text()).get("branch") or {}).get("name")
    except (OSError, ValueError):
        return None


def preview(job_id: str, settings: Settings | None = None) -> dict:
    """What deleting this job removes, for the confirm dialog."""
    st = settings or get_settings()
    with session() as s:
        runs = s.exec(select(Run).where(Run.job_id == job_id)).all()
        flows = s.exec(select(Flow).where(Flow.job_id == job_id)).all()
    in_suite = sum(1 for g in library.index(st)["groups"] for f in g["flows"] if f["job_id"] == job_id)
    return {"runs": len(runs), "flows": len(flows), "suite_flows": in_suite, "branch": _branch(st, job_id),
            "worktree": (st.data_dir / "worktrees" / job_id).exists()}


def blockers(job_id: str) -> str | None:
    """Why the job can't be deleted now, or None."""
    from app.engine.pipeline import pipeline
    from app.maestro.runner import runs

    if job_id == library.SUITE_JOB:
        return "The Suite's own job can't be deleted."
    if pipeline.is_running(job_id):
        return "A step of this job is working. Cancel the job first."
    with session() as s:
        active = s.exec(select(Run).where(Run.job_id == job_id, Run.status.in_(ACTIVE_RUN))).all()
    if any(runs.is_active(r.id) for r in active):
        return "A Maestro run of this job is working. Stop it first (Flows and runs tab)."
    url = admin_setup.job_url(job_id)
    if url and runs.admin_busy(url):
        return "The admin settings this job changed are being put back. Try again in a minute."
    return None


def _remove_worktree(st: Settings, job_id: str) -> None:
    """Removes data/worktrees/<id> with git, so the app repo forgets it; the branch stays."""
    wt = st.data_dir / "worktrees" / job_id
    if not wt.exists():
        return
    r = subprocess.run(["git", "-C", str(st.app_repo_path), "worktree", "remove", "--force", str(wt)],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:  # not a registered worktree (or no repo): just its folder
        shutil.rmtree(wt, ignore_errors=True)
        subprocess.run(["git", "-C", str(st.app_repo_path), "worktree", "prune"], capture_output=True, timeout=60)


def delete_job(job_id: str, settings: Settings | None = None) -> dict:
    """Deletes the job. Returns what was removed and the branch that was kept."""
    st = settings or get_settings()
    with session() as s:
        job = s.get(Job, job_id)
    if job is None:
        raise DeleteError("Job not found", 404)
    why = blockers(job_id)
    if why:
        raise DeleteError(why, 400 if job_id == library.SUITE_JOB else 409)
    info = preview(job_id, st)

    _remove_worktree(st.for_app(job.app), job_id)  # its worktree belongs to its app's repo
    with session() as s:
        run_ids = list(s.exec(select(Run.id).where(Run.job_id == job_id)).all())
        version_ids = list(s.exec(select(TestcaseVersion.id).where(TestcaseVersion.job_id == job_id)).all())
        if run_ids:
            s.exec(delete(RunResult).where(RunResult.run_id.in_(run_ids)))
        if version_ids:
            s.exec(delete(TestCase).where(TestCase.version_id.in_(version_ids)))
        for model in (Run, TestcaseVersion, Flow, IdContract, Screen, PrdGap, Requirement, Event, JobStep, Input, LlmCall):
            s.exec(delete(model).where(model.job_id == job_id))
        s.exec(delete(Job).where(Job.id == job_id))
        s.commit()
    shutil.rmtree(st.data_dir / "jobs" / job_id, ignore_errors=True)
    if info["suite_flows"]:
        library.rebuild(st)
    return {"deleted": job_id, "name": job.name, **info}
