"""Fix with AI: queue a failed flow from any run, list the queue, cancel an item (app/engine/fixer.py does the work)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from sqlmodel import select

from app.db import session
from app.db.models import FixItem, Flow, Run, RunResult
from app.engine.fixer import OPEN, fixes
from app.maestro import library

router = APIRouter(prefix="/api")


def flow_for_result(run: Run, res: RunResult) -> Flow | None:
    """The Test Pilot flow behind a result: from the run's job, or for a Suite page run, the job that wrote it."""
    stem = res.flow_file
    with session() as s:
        if run.job_id == library.SUITE_JOB:
            for g in library.index().get("groups", []):
                for x in g["flows"]:
                    if stem in {Path(x["file"]).stem, Path(x["web_file"] or "").stem}:
                        return s.exec(select(Flow).where(Flow.job_id == x["job_id"], Flow.tc_id == x["tc_id"])).first()
            return None
        if not run.suite_dir:  # the app repo's own suite: not Test Pilot's flows
            return None
        return next((f for f in s.exec(select(Flow).where(Flow.job_id == run.job_id)).all() if Path(f.path).stem == stem), None)


def item_out(i: FixItem, flow: Flow | None = None) -> dict:
    d = i.model_dump()
    d["run_ids"] = json.loads(i.run_ids_json or "[]")
    d.pop("run_ids_json", None)
    for k in ("created_at", "updated_at"):
        d[k] = d[k].isoformat() if d[k] else None
    if flow is None:
        with session() as s:
            flow = s.get(Flow, i.flow_id)
    d["path"] = flow.path if flow else None
    return d


@router.post("/run-results/{result_id}/fix")
async def fix_result(result_id: int):
    with session() as s:
        res = s.get(RunResult, result_id)
        run = s.get(Run, res.run_id) if res else None
    if res is None or run is None:
        raise HTTPException(404, "No such result")
    if res.status != "failed":
        raise HTTPException(400, "Only a failed flow can be fixed")
    if run.status in ("queued", "running"):
        raise HTTPException(409, "Wait for the run to finish")
    f = flow_for_result(run, res)
    if f is None:
        raise HTTPException(400, "This flow isn't one of Test Pilot's (it's the app repo's own suite), so it can't be fixed here")
    with session() as s:
        dup = s.exec(select(FixItem).where(FixItem.flow_id == f.id, FixItem.platform == run.platform,
                                           FixItem.status.in_(OPEN))).first()
        if dup:
            raise HTTPException(409, f"{f.tc_id} on {run.platform} is already in the fix queue (fix {dup.id})")
        item = FixItem(job_id=f.job_id, flow_id=f.id, tc_id=f.tc_id, platform=run.platform, device_id=run.device_id,
                       device_name=run.device_name, source_run_id=run.id, source_result_id=res.id)
        s.add(item)
        s.commit()
        s.refresh(item)
    fixes.kick()
    return item_out(item, f)


@router.get("/fixes")
async def list_fixes(job_id: str | None = None, run_id: int | None = None):
    """The queue, newest first: one job's items, a run's items (by the run they came from), or everything."""
    with session() as s:
        q = select(FixItem).order_by(FixItem.id.desc())
        if job_id and job_id != library.SUITE_JOB:
            q = q.where(FixItem.job_id == job_id)
        if run_id:
            q = q.where(FixItem.source_run_id == run_id)
        rows = s.exec(q.limit(100)).all()
    if any(r.status == "queued" for r in rows):
        fixes.kick()  # e.g. after a restart, or a job that was running has stopped
    return [item_out(r) for r in rows]


@router.post("/fixes/{item_id}/cancel")
def cancel_fix(item_id: int):
    if not fixes.cancel(item_id):
        raise HTTPException(409, "That fix isn't queued or running")
    return {"ok": True}
