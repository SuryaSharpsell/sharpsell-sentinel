"""Steps 5-7 on the Flows tab: the element-ID contract and its patch, which cases get flows, and the flows
Test Pilot wrote (state per platform, YAML, last error, lint, runs)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from sqlmodel import select

from app import versions
from app.api.jobs import _get_job
from app.config import get_settings
from app.db import session
from app.db.models import Flow, IdContract, Input, Job, JobStep, Run, RunResult, now
from app.engine.pipeline import pipeline
from app.engine.steps.s5_ids import id_set
from app.maestro import lint, semantics
from app.maestro.workspace import flow_cases, save_selection, selected_tc_ids, suite_root

router = APIRouter(prefix="/api")


def _artifacts(job_id: str) -> Path:
    return get_settings().job_dir(job_id) / "artifacts"


@router.get("/jobs/{job_id}/ids")
def id_contract(job_id: str):
    job = _get_job(job_id)
    with session() as s:
        rows = s.exec(select(IdContract).where(IdContract.job_id == job_id).order_by(IdContract.id)).all()
    st = get_settings().for_app(job.app)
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
        "sources": _id_sources(job_id),
    }


def _id_sources(job_id: str) -> dict:
    from app.engine.steps.s5_ids import app_ids, uploaded_ids

    with session() as s:
        up = s.exec(select(Input).where(Input.job_id == job_id, Input.kind == "semantics_ids").order_by(Input.id.desc())).first()
    ids = app_ids(job_id)
    return {"repo_found": get_settings().for_app(_get_job(job_id).app).app_repo_path.is_dir(), "total": len(ids),
            "code": sum(i.file != semantics.UPLOADED for i in ids), "uploaded": len(uploaded_ids(job_id)),
            "uploaded_file": up.filename if up else None}


@router.post("/jobs/{job_id}/semantics-ids")
async def upload_id_list(job_id: str, file: UploadFile = File(...)):
    """The app's semantics IDs as a file, for when the app code isn't on this Mac. Replaces an earlier upload."""
    from app.api.jobs import _checked_id_list

    _get_job(job_id)
    inp = await _checked_id_list(job_id, file)
    with session() as s:
        for old in s.exec(select(Input).where(Input.job_id == job_id, Input.kind == "semantics_ids")).all():
            if old.path != inp.path:
                Path(old.path).unlink(missing_ok=True)
            s.delete(old)
        s.commit()
        s.add(inp)
        s.commit()
    return {"ok": True, **_id_sources(job_id)}


@router.get("/semantics-ids/template")
def id_list_template():
    return PlainTextResponse(semantics.ID_LIST_TEMPLATE, media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="semantics-ids-template.csv"'})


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
    job = _get_job(job_id)
    value = body.get("code_path")
    if value is not None:
        value = str(value).strip().strip("/")
        if ".." in Path(value).parts or Path(value).is_absolute():
            raise HTTPException(400, "Use a folder inside the app repo, e.g. sharpsell/lib/features/share")
        if value and not (get_settings().for_app(job.app).app_repo_path / value).is_dir():
            raise HTTPException(400, f"No folder {value} in the app repo")
    with session() as s:
        job = s.get(Job, job_id)
        job.code_path = value
        s.add(job)
        s.commit()
    return {"ok": True, "code_path": value}


def flow_out(f: Flow, case: dict | None = None, ids: dict | None = None, known=None) -> dict:
    return {
        "id": f.id, "tc_id": f.tc_id, "title": case["title"] if case else "", "priority": case["priority"] if case else "",
        "platforms": case["platforms"] if case else [], "path": f.path, "web_path": f.web_path, "state": f.state,
        "attempts": f.attempts, "last_error": f.last_error, "blocked_reason": f.blocked_reason,
        "platform_results": json.loads(f.platform_results_json or "{}"),
        "lint": json.loads(f.lint_json or "[]"), "updated_at": f.updated_at.isoformat(),
        "approved_at": f.approved_at.isoformat() if f.approved_at else None,
        "ids": ids,
        "unknown_ids": _unknown_ids(f, known),
        "missing_steps": missing_steps(f, case["steps"] if case else None),
    }


_steps_cache: dict[str, tuple[float, dict[str, list[str]]]] = {}


def _case_steps(job_id: str) -> dict[str, list[str]]:
    """Case ID -> its steps (cached a few seconds: a review page asks for every flow at once)."""
    import time

    hit = _steps_cache.get(job_id)
    if hit and time.monotonic() - hit[0] < 5:
        return hit[1]
    steps = {c["tc_id"]: c.get("steps") or [] for c in flow_cases(job_id, latest_ok=True)}
    _steps_cache[job_id] = (time.monotonic(), steps)
    return steps


def missing_steps(f: Flow, steps: list[str] | None = None) -> list[int]:
    """Test-case steps the flow doesn't carry out (rule 11): no commands under `# Step N:` and no
    `not automated: <why>`. All of them when the flow has no `# Step N:` comments at all."""
    p = suite_root(get_settings(), f.job_id) / f.path
    if not p.exists():
        return []
    steps = [s for s in (steps if steps is not None else _case_steps(f.job_id).get(f.tc_id, [])) if str(s).strip()]
    out: list[int] = []
    for i in lint.errors(lint.coverage_issues(p.read_text(errors="replace"), steps)):
        m = re.match(r"Case step (\d+)", i.message)
        out += [int(m.group(1))] if m else list(range(1, len(steps) + 1))
    return sorted(set(out))


def _unknown_ids(f: Flow, known) -> list[str]:
    """IDs the flow's YAML (and the feature subflows it runs) uses that the app doesn't have."""
    if known is None:
        return []
    p = suite_root(get_settings(), f.job_id) / f.path
    if not p.exists():
        return []
    text = p.read_text(errors="replace")
    out = [i for i in lint.selector_ids(text) if i not in known]
    for issue in lint.subflow_issues(p, text, known):
        m = re.match(r"Subflow \S+: id (\S+) is not one of", issue.message)
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def _case_ids(job_id: str) -> dict[str, dict]:
    """Case ID -> the element IDs step 5 listed for it: the ones the app has, and the ones it lacks."""
    with session() as s:
        rows = s.exec(select(IdContract).where(IdContract.job_id == job_id)).all()
    out: dict[str, dict] = {}
    for r in rows:
        for t in json.loads(r.tc_ids_json):
            d = out.setdefault(t, {"ok": [], "missing": []})
            if r.exists_in_code:
                d["ok"].append(r.semantics_id)
            else:
                d["missing"].append({"screen": r.screen, "element": r.element, "suggested": r.semantics_id})
    return out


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
    ids = _case_ids(job_id)
    known = id_set(job_id, st)
    with session() as ss:
        s7 = ss.exec(select(JobStep).where(JobStep.job_id == job_id, JobStep.step_key == "s7_verify")).first()
    return {
        "candidates": [{"tc_id": c["tc_id"], "title": c["title"], "priority": c["priority"], "platforms": c["platforms"],
                        "selected": c["tc_id"] in chosen, "state": flows[c["tc_id"]].state if c["tc_id"] in flows else None,
                        "ids": ids.get(c["tc_id"])}
                       for c in cases],
        "review": {"required": st.flows_review, "waiting": bool(s7 and s7.status == "waiting")},
        "flows": [flow_out(f, by_id.get(f.tc_id), ids.get(f.tc_id), known) for f in flows.values() if f.tc_id in chosen],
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


@router.post("/jobs/{job_id}/generated/approve")
async def approve_flows(job_id: str, body: dict):
    """Approve the YAML of these cases' flows; written flows left out are dropped from the pick. Resumes step 7."""
    _get_job(job_id)
    if pipeline.is_running(job_id):
        raise HTTPException(409, "The job is running. Wait for it or cancel it first.")
    want = {str(t) for t in body.get("tc_ids") or []}
    st = get_settings()
    root = suite_root(st, job_id)
    chosen = selected_tc_ids(st, job_id, latest_ok=True)
    with session() as s:
        flows = {f.tc_id: f for f in s.exec(select(Flow).where(Flow.job_id == job_id)).all()}
        known = id_set(job_id, st)
        reviewable = {t for t, f in flows.items() if t in chosen and f.state != "drafting"
                      and not (f.state == "blocked" and f.blocked_reason in ("lint", "missing_id")) and (root / f.path).exists()}
        bad = sorted(t for t in want & reviewable if _unknown_ids(flows[t], known))
        if bad:
            raise HTTPException(400, f"These flows use IDs the app doesn't have, so they can't be approved: {', '.join(bad[:10])}"
                                + (f" and {len(bad) - 10} more" if len(bad) > 10 else "") + ". Retry step 6 to rewrite them.")
        gaps = {t: missing_steps(flows[t]) for t in sorted(want & reviewable)}
        gaps = {t: g for t, g in gaps.items() if g}
        if gaps:
            raise HTTPException(400, "These flows leave out steps of their test case, so they can't be approved: "
                                + "; ".join(f"{t} (step{'s' if len(g) > 1 else ''} {', '.join(map(str, g))})" for t, g in list(gaps.items())[:10])
                                + (f" and {len(gaps) - 10} more" if len(gaps) > 10 else "")
                                + ". Write flows again (step 6 rewrites them), or untick them.")
        if not want & reviewable:
            raise HTTPException(400, "Pick at least one written flow to approve")
        for t in want & reviewable:
            if flows[t].approved_at is None:
                flows[t].approved_at = now()
                s.add(flows[t])
        s.commit()
    dropped = sorted(reviewable - want)
    if dropped:
        save_selection(st, job_id, [t for t in chosen if t not in dropped])
    with session() as s:
        s7 = s.exec(select(JobStep).where(JobStep.job_id == job_id, JobStep.step_key == "s7_verify")).first()
    resumed = bool(s7 and s7.status == "waiting")
    if resumed:
        pipeline.start(job_id, from_step="s7_verify", options={"s7_mode": "resume"})  # passed flows stay passed
    return {"approved": sorted(want & reviewable), "dropped": dropped, "resumed": resumed}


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
    with session() as s:  # a suite run holds many flows: this flow's own result in it
        own = {r.run_id: r.status for r in s.exec(select(RunResult).where(
            RunResult.run_id.in_([r.id for r in mine]), RunResult.flow_file == Path(f.path).stem)).all()} if mine else {}
    return {
        **flow_out(f, case, _case_ids(f.job_id).get(f.tc_id), id_set(f.job_id)), "yaml": read(f.path), "web_yaml": read(f.web_path),
        "runs": [{"id": r.id, "platform": r.platform, "status": own.get(r.id, r.status), "source": r.source, "error": (r.error or "")[:300],
                  "started_at": r.started_at.isoformat() if r.started_at else None} for r in mine],
    }
