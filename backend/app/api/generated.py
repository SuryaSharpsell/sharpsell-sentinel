"""Steps 5-7 on the Flows tab: the element-ID contract and its patch, which cases get flows, and the flows
Test Pilot wrote (state per platform, YAML, last error, lint, runs)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from sqlmodel import select

from app import versions
from app.api.jobs import _get_job
from app.config import get_settings
from app.db import session
from app.db.models import Flow, IdContract, Job, JobStep, Run
from app.engine.pipeline import pipeline
from app.maestro.workspace import flow_cases, save_selection, selected_tc_ids, suite_root

router = APIRouter(prefix="/api")


def _artifacts(job_id: str) -> Path:
    return get_settings().job_dir(job_id) / "artifacts"


@router.get("/jobs/{job_id}/ids")
def id_contract(job_id: str):
    job = _get_job(job_id)
    with session() as s:
        rows = s.exec(select(IdContract).where(IdContract.job_id == job_id).order_by(IdContract.id)).all()
    st = get_settings()
    return {
        "code_path": job.code_path if job.code_path is not None else st.flows_code_path,
        "code_path_from": "job" if job.code_path is not None else "config",
        "elements": [{
            "semantics_id": r.semantics_id, "screen": r.screen, "element": r.element, "exists_in_code": r.exists_in_code,
            "used_in_code": r.used_in_code, "code_path": r.code_path, "test_cases": json.loads(r.tc_ids_json),
            "proposed_constant": r.proposed_constant,
        } for r in rows],
        "missing": sum(not r.exists_in_code for r in rows),
        "unused": sum(r.exists_in_code and not r.used_in_code for r in rows),
        "has_patch": (_artifacts(job_id) / "ids" / "proposed_ids.patch").exists(),
    }


@router.get("/jobs/{job_id}/ids/patch")
def id_patch(job_id: str):
    job = _get_job(job_id)
    p = _artifacts(job_id) / "ids" / "proposed_ids.patch"
    if not p.exists():
        raise HTTPException(404, "No missing IDs, so no patch")
    return PlainTextResponse(p.read_text(), headers={
        "Content-Disposition": f'attachment; filename="{job.feature_key.lower()}-proposed-ids.patch"'})


@router.patch("/jobs/{job_id}/code-path")
def set_code_path(job_id: str, body: dict):
    _get_job(job_id)
    value = body.get("code_path")
    if value is not None:
        value = str(value).strip().strip("/")
        if ".." in Path(value).parts or Path(value).is_absolute():
            raise HTTPException(400, "Use a folder inside the app repo, e.g. sharpsell/lib/features/share")
        if value and not (get_settings().app_repo_path / value).is_dir():
            raise HTTPException(400, f"No folder {value} in the app repo")
    with session() as s:
        job = s.get(Job, job_id)
        job.code_path = value
        s.add(job)
        s.commit()
    return {"ok": True, "code_path": value}


def flow_out(f: Flow, case: dict | None = None) -> dict:
    return {
        "id": f.id, "tc_id": f.tc_id, "title": case["title"] if case else "", "priority": case["priority"] if case else "",
        "platforms": case["platforms"] if case else [], "path": f.path, "web_path": f.web_path, "state": f.state,
        "attempts": f.attempts, "last_error": f.last_error, "blocked_reason": f.blocked_reason,
        "platform_results": json.loads(f.platform_results_json or "{}"),
        "lint": json.loads(f.lint_json or "[]"), "updated_at": f.updated_at.isoformat(),
    }


@router.get("/jobs/{job_id}/generated")
def generated(job_id: str):
    _get_job(job_id)
    st = get_settings()
    cases = flow_cases(job_id, latest_ok=True)
    chosen = set(selected_tc_ids(st, job_id, latest_ok=True))
    with session() as s:
        flows = {f.tc_id: f for f in s.exec(select(Flow).where(Flow.job_id == job_id)).all()}
    by_id = {c["tc_id"]: c for c in cases}
    metrics_p = _artifacts(job_id) / "pilot_metrics.json"
    return {
        "candidates": [{"tc_id": c["tc_id"], "title": c["title"], "priority": c["priority"], "platforms": c["platforms"],
                        "selected": c["tc_id"] in chosen, "state": flows[c["tc_id"]].state if c["tc_id"] in flows else None}
                       for c in cases],
        "flows": [flow_out(f, by_id.get(f.tc_id)) for f in flows.values() if f.tc_id in chosen],
        "defaults": {"priorities": st.flows_priorities, "max_cases": st.flows_max_cases, "tries": st.flows_tries,
                     "passes": st.flows_passes},
        "custom_selection": (_artifacts(job_id) / "flow_selection.json").exists(),
        "plan_approved": versions.get_version(job_id, "approved") is not None,
        "metrics": json.loads(metrics_p.read_text()) if metrics_p.exists() else None,
    }


@router.put("/jobs/{job_id}/generated/selection")
async def set_selection(job_id: str, body: dict):
    _get_job(job_id)
    keep = save_selection(get_settings(), job_id, [str(t) for t in body.get("tc_ids") or []])
    started = False
    if body.get("write"):
        if pipeline.is_running(job_id):
            raise HTTPException(409, "The job is running. Wait for it or cancel it first.")
        if not keep:
            raise HTTPException(400, "Pick at least one case")
        if versions.get_version(job_id, "approved") is None:
            raise HTTPException(400, "Approve the test plan first; steps 5-7 then write flows for this pick")
        with session() as ss:  # jobs from before M5 have step 5 "skipped": start there so the ID contract exists
            s5 = ss.exec(select(JobStep).where(JobStep.job_id == job_id, JobStep.step_key == "s5_ids")).first()
        pipeline.start(job_id, from_step="s6_write_flows" if s5 and s5.status == "done" else "s5_ids")
        started = True
    return {"tc_ids": keep, "started": started}


@router.get("/generated-flows/{flow_id}")
def generated_flow(flow_id: int):
    with session() as s:
        f = s.get(Flow, flow_id)
        if f is None:
            raise HTTPException(404, "No such flow")
        all_runs = s.exec(select(Run).where(Run.job_id == f.job_id, Run.suite_dir.is_not(None)).order_by(Run.id.desc())).all()
    root = suite_root(get_settings(), f.job_id)
    case = next((c for c in flow_cases(f.job_id, latest_ok=True) if c["tc_id"] == f.tc_id), None)
    read = lambda rel: (root / rel).read_text() if rel and (root / rel).exists() else None  # noqa: E731
    mine = [r for r in all_runs if {f.path, f.web_path} & set(json.loads(r.flows_json or "[]"))][:30]
    return {
        **flow_out(f, case), "yaml": read(f.path), "web_yaml": read(f.web_path),
        "runs": [{"id": r.id, "platform": r.platform, "status": r.status, "source": r.source, "error": (r.error or "")[:300],
                  "started_at": r.started_at.isoformat() if r.started_at else None} for r in mine],
    }
