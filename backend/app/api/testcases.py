"""Test cases: versions, edits, approve, diff, export and re-upload (build spec, "API and live events")."""
from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app import versions
from app.api.jobs import _get_job, _safe_name, list_requirements
from app.config import get_settings
from app.db import session
from app.db.models import JobStep
from app.engine.pipeline import pipeline
from app.exporters.csv import to_csv
from app.exporters.xlsx import to_xlsx
from app.maestro import priority_tags
from app.parsers.testcases import STANDARD, TestCaseParseError, parse_testcases
from sqlmodel import select

router = APIRouter(prefix="/api")


def _version_or_404(job_id: str, ref: str | None):
    v = versions.get_version(job_id, ref)
    if v is None:
        raise HTTPException(404, f"Version {ref or 'latest'} not found" if versions.versions(job_id) else "There is no test plan yet")
    return v


def _guard_plan_not_running(job_id: str) -> None:
    job = _get_job(job_id)
    if pipeline.is_running(job_id) and job.current_step == "s3_plan":
        raise HTTPException(409, "The test plan is being written. Wait for step 3 to finish.")


def _rule(fn, *args):
    try:
        return fn(*args)
    except versions.VersionError as e:
        raise HTTPException(409, str(e)) from e
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/jobs/{job_id}/testcases/versions")
def list_versions(job_id: str):
    _get_job(job_id)
    vs = versions.versions(job_id)
    counts = versions.count_cases(v.id for v in vs)
    latest_no = vs[-1].version_no if vs else None
    return [versions.version_to_dict(v, counts.get(v.id, 0), latest_no) for v in reversed(vs)]


@router.get("/jobs/{job_id}/testcases")
def get_testcases(job_id: str, version: str | None = None):
    _get_job(job_id)
    if not versions.versions(job_id):
        return {"version": None, "cases": [], "coverage": versions.coverage(job_id, [])}
    v = _version_or_404(job_id, version)
    cases = [versions.case_to_dict(c) for c in versions.cases(v.id)]
    _admin_checks(job_id, cases)
    lv = versions.latest(job_id)
    return {
        "version": versions.version_to_dict(v, len(cases), lv.version_no if lv else None),
        "cases": cases,
        "coverage": versions.coverage(job_id, cases),
    }


def _admin_checks(job_id: str, cases: list[dict]) -> None:
    """Step 4: each case's Admin: lines that Test Pilot can't set up (unknown action or value), shown on the case."""
    from app.config import get_settings
    from app.maestro import admin_setup

    if get_settings().is_web_app(_get_job(job_id).app) or not any(admin_setup.lines_in(c["preconditions"]) for c in cases):
        return
    actions = admin_setup.read_actions()
    for c in cases:
        lines = admin_setup.lines_in(c["preconditions"])
        if lines:
            needs, problems = admin_setup.parse(lines, actions)
            c["admin"] = {"settings": admin_setup.describe(needs), "problems": problems}


@router.post("/jobs/{job_id}/testcases")
def add_testcase(job_id: str, body: dict):
    job = _get_job(job_id)
    _guard_plan_not_running(job_id)
    return _rule(versions.add_case, job_id, body, job.feature_key)


@router.patch("/testcases/{case_id}")
def edit_testcase(case_id: int, body: dict):
    tc, v = _rule(versions._case_job, case_id)
    _guard_plan_not_running(v.job_id)
    if "priority" in body and not versions.norm_priority(body["priority"]):
        raise HTTPException(400, f"Priority must be one of {', '.join(versions.PRIORITIES)}")
    out = _rule(versions.edit_case, case_id, body)
    if "priority" in body or "preconditions" in body:
        _sync_priority_tags(v.job_id)
    return out


def _sync_priority_tags(job_id: str) -> None:
    """The flows' priority tags follow the plan. While the job runs, step 6 may be writing those files; it tags each
    flow it writes, and the next edit or approval catches up the rest."""
    if not pipeline.is_running(job_id):
        priority_tags.sync_job(job_id)


@router.delete("/testcases/{case_id}")
def delete_testcase(case_id: int):
    tc, v = _rule(versions._case_job, case_id)
    _guard_plan_not_running(v.job_id)
    return _rule(versions.delete_case, case_id)


@router.post("/jobs/{job_id}/testcases/approve")
async def approve(job_id: str):
    _get_job(job_id)
    _guard_plan_not_running(job_id)
    v = _rule(versions.approve_latest, job_id)
    _sync_priority_tags(job_id)
    with session() as s:
        st = s.exec(select(JobStep).where(JobStep.job_id == job_id, JobStep.step_key == "s4_review")).first()
    resumed = False
    if st and st.status == "waiting" and not pipeline.is_running(job_id):
        pipeline.start(job_id, from_step="s4_review")
        resumed = True
    cases = [versions.case_to_dict(c) for c in versions.cases(v.id)]
    cov = versions.coverage(job_id, cases)
    return {"version": versions.version_to_dict(v, len(cases), v.version_no), "resumed": resumed, "uncovered": cov["uncovered"]}


@router.get("/jobs/{job_id}/testcases/diff")
def diff(job_id: str, from_: str = Query(..., alias="from"), to: str = "latest"):
    _get_job(job_id)
    a, b = _version_or_404(job_id, from_), _version_or_404(job_id, to)
    return versions.diff(job_id, a, b)


@router.get("/jobs/{job_id}/testcases/export")
def export(job_id: str, format: str = "xlsx", version: str | None = None, compare: str | None = None):
    job = _get_job(job_id)
    v = _version_or_404(job_id, version)
    cases = [versions.case_to_dict(c) for c in versions.cases(v.id)]
    name = f"{job.feature_key}-testcases-v{v.version_no}"
    if format == "csv":
        return Response(to_csv(cases), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    if format != "xlsx":
        raise HTTPException(400, "format must be xlsx or csv")
    changes = None
    if compare:
        a = _version_or_404(job_id, compare)
        changes = versions.diff(job_id, a, v)
        name = f"{job.feature_key}-testcases-v{a.version_no}-vs-v{v.version_no}"
    data = to_xlsx(cases, list_requirements(job_id), f"v{v.version_no}", changes)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})


@router.post("/jobs/{job_id}/testcases/upload")
async def upload_edited(job_id: str, file: UploadFile = File(...)):
    """An edited XLSX/CSV (usually our own export) becomes a new version. Fields the sheet doesn't carry are
    kept from the case with the same ID in the latest version."""
    job = _get_job(job_id)
    _guard_plan_not_running(job_id)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in (".xlsx", ".xlsm", ".csv"):
        raise HTTPException(400, "Upload an .xlsx or .csv file")
    dest = get_settings().job_dir(job_id) / "inputs" / "reupload" / f"{int(time.time())}_{_safe_name(file.filename or 'cases' + ext)}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(await file.read())
    try:
        parsed = parse_testcases(dest)
    except TestCaseParseError as e:
        raise HTTPException(400, str(e)) from e
    if not parsed.rows:
        raise HTTPException(400, "The file has no test case rows")
    if "id" not in parsed.mapping.values():
        raise HTTPException(400, f"The file needs an ID column to match cases. Use the downloaded file's columns: {', '.join(STANDARD)}")
    base_v = versions.latest(job_id)
    base = versions.cases(base_v.id) if base_v else []
    rows, warnings = versions.rows_from_sheet(parsed.rows, job.feature_key, base=base,
                                              present={v for v in parsed.mapping.values() if v},
                                              reserved=versions.all_tc_ids(job_id))
    v = versions.create_version(job_id, "edited", f"Uploaded {file.filename}", rows)
    summary = versions.diff(job_id, base_v, v)["summary"] if base_v else None
    return {"version": versions.version_to_dict(v, len(rows)), "warnings": warnings, "summary": summary,
            "base": base_v.version_no if base_v else None}
