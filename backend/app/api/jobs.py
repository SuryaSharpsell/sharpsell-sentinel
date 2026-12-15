from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlmodel import func, select

from app.config import get_settings
from app.db import session
from app.db.models import Event, Input, Job, JobStep, LlmCall, PrdGap, Requirement, Run, RunResult, Screen
from app.engine.pipeline import create_steps, pipeline
from app.engine.steps import BY_KEY, STEP_KEYS, STEPS
from app.events import event_to_dict

router = APIRouter(prefix="/api")


_maestro_cache: dict[str, str | None] = {}


def _maestro_checks(s) -> dict:
    from app.maestro.runner import maestro_version

    if "v" not in _maestro_cache:
        _maestro_cache["v"] = maestro_version()
    v = _maestro_cache["v"]
    return {"maestro_version": v, "maestro_pinned": s.maestro_version or None,
            "maestro_mismatch": bool(v and s.maestro_version and v != s.maestro_version),
            "maestro_suite": s.maestro_dir.is_dir()}


def claude_fake_on() -> bool:
    from app.agents import claude

    return claude._fake is not None

ALLOWED = {
    "prd": {".pdf", ".docx", ".md", ".txt"},
    "figma_png": {".png", ".jpg", ".jpeg"},
    "testcases": {".xlsx", ".xlsm", ".csv"},
    "apk": {".apk"},
    "ios_app": {".zip", ".ipa"},
    "semantics_ids": {".csv", ".json", ".txt"},
}


# ------------------------------------------------------------------ helpers
def _safe_name(name: str) -> str:
    name = Path(name or "file").name
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:120] or "file"


async def _save_upload(job_id: str, kind: str, up: UploadFile) -> Input:
    ext = Path(up.filename or "").suffix.lower()
    if ext not in ALLOWED[kind]:
        raise HTTPException(400, f"{up.filename}: expected {', '.join(sorted(ALLOWED[kind]))} for {kind}")
    dest_dir = get_settings().job_dir(job_id) / "inputs" / kind
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / _safe_name(up.filename or f"{kind}{ext}")
    h = hashlib.sha256()
    with dest.open("wb") as f:
        while chunk := await up.read(1024 * 1024):
            h.update(chunk)
            f.write(chunk)
    if dest.stat().st_size == 0:
        raise HTTPException(400, f"{up.filename} is empty")
    return Input(job_id=job_id, kind=kind, filename=up.filename, path=str(dest), sha256=h.hexdigest())


async def _checked_id_list(job_id: str, up: UploadFile) -> Input:
    """Saves an uploaded semantics ID list after checking it parses."""
    from app.maestro import semantics

    inp = await _save_upload(job_id, "semantics_ids", up)
    try:
        semantics.parse_id_list(Path(inp.path).read_text(errors="replace"), up.filename or inp.path)
    except semantics.IdListError as e:
        Path(inp.path).unlink(missing_ok=True)
        raise HTTPException(400, str(e)) from e
    return inp


def _feature_key(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name)
    key = "".join(w[0] for w in words).upper() if len(words) > 1 else (words[0][:4].upper() if words else "FT")
    return (key or "FT")[:6]


def _steps_out(job_id: str) -> list[dict]:
    with session() as s:
        rows = s.exec(select(JobStep).where(JobStep.job_id == job_id).order_by(JobStep.order)).all()
    out = []
    for r in rows:
        d = BY_KEY[r.step_key]
        out.append({
            "key": r.step_key, "label": d.label, "milestone": d.milestone, "built": d.run is not None,
            "order": r.order, "status": r.status, "summary": r.summary, "error": r.error,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "ended_at": r.ended_at.isoformat() if r.ended_at else None,
        })
    return out


def _job_out(job: Job, with_details: bool = False) -> dict:
    d = {
        "id": job.id, "name": job.name, "feature_key": job.feature_key, "app": job.app,
        "environment": job.environment, "dry_run": job.dry_run, "status": job.status, "source": job.source,
        "current_step": job.current_step,
        "current_step_label": BY_KEY[job.current_step].label if job.current_step in BY_KEY else None,
        "created_at": job.created_at.isoformat(), "updated_at": job.updated_at.isoformat(),
        "running": pipeline.is_running(job.id),
        "pausing": pipeline.pausing(job.id),  # Pause asked; step 7 stops after the Maestro run in progress
        "ai": _ai_out(job),
    }
    if with_details:
        with session() as s:
            inputs = s.exec(select(Input).where(Input.job_id == job.id)).all()
            n_req = s.exec(select(func.count()).select_from(Requirement).where(Requirement.job_id == job.id)).one()
            n_gaps = s.exec(select(func.count()).select_from(PrdGap).where(PrdGap.job_id == job.id, PrdGap.status == "open")).one()
            n_screens = s.exec(select(func.count()).select_from(Screen).where(Screen.job_id == job.id)).one()
            calls = s.exec(select(LlmCall).where(LlmCall.job_id == job.id)).all()
        d["steps"] = _steps_out(job.id)
        d["inputs"] = [
            {"id": i.id, "kind": i.kind, "filename": i.filename, "url": i.url} for i in inputs
        ]
        from app import versions

        lv = versions.latest(job.id)
        d["counts"] = {"requirements": n_req, "open_gaps": n_gaps, "screens": n_screens}
        d["plan"] = None if lv is None else {
            "version": lv.version_no, "source": lv.source, "approved": lv.approved_at is not None,
            "cases": versions.count_cases([lv.id]).get(lv.id, 0),
        }
        d["ai_usage"] = {
            "calls": len(calls),
            "input_tokens": sum(c.input_tokens for c in calls),
            "output_tokens": sum(c.output_tokens for c in calls),
        }
    return d


def _get_job(job_id: str) -> Job:
    with session() as s:
        job = s.get(Job, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


# ------------------------------------------------------------------ meta
@router.get("/meta")
def meta():
    s = get_settings()
    return {
        "apps": [{"key": a.key, "label": a.label, "environments": a.environments, "kind": a.kind} for a in s.apps.values()],
        "steps": [{"key": st.key, "label": st.label, "milestone": st.milestone, "built": st.run is not None} for st in STEPS],
        "checks": {
            "anthropic_key": bool(s.anthropic_api_key),
            "figma_token": bool(s.figma_token),
            "notion_token": bool(s.notion_token),
            "app_repo": s.app_repo_path.exists(),
            "app_repo_path": str(s.app_repo_path),
            "fake_ai": claude_fake_on(),
            **_maestro_checks(s),
        },
        "models": s.models,
        "ai": {"routing": s.ai_routing, "local_models": s.local_models, "local_base_url": s.local_base_url},
    }


AI_CHOICES = ("claude", "local")


def _ai_out(job: Job) -> dict:
    s = get_settings()
    routing = {k: job.ai_provider or v for k, v in s.ai_routing.items()}
    return {"choice": job.ai_provider, "routing": routing,
            "models": {k: (s.local_models.get(k, "") if p == "local" else s.models[k]) for k, p in routing.items()}}


@router.get("/ai/status")
def ai_status():
    from app.agents import local

    s = get_settings()
    return {"claude_key": bool(s.anthropic_api_key), "claude_models": s.models, "routing": s.ai_routing,
            "local": local.status()}


@router.patch("/jobs/{job_id}/ai")
def set_job_ai(job_id: str, body: dict):
    provider = body.get("provider") or None
    if provider is not None and provider not in AI_CHOICES:
        raise HTTPException(400, "provider must be claude, local or null (config default)")
    with session() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        job.ai_provider = provider
        s.add(job)
        s.commit()
        s.refresh(job)
    return _ai_out(job)


# ------------------------------------------------------------------ jobs
@router.post("/jobs")
async def create_job(
    name: str = Form(...),
    app: str = Form(...),
    environment: str = Form(...),
    feature_key: str = Form(""),
    dry_run: bool = Form(False),
    figma_links: str = Form(""),
    prd_links: str = Form(""),
    web_url: str = Form(""),
    admin_url: str = Form(""),  # app jobs: the panel where the cases' admin settings are set
    ai_provider: str = Form(""),
    source: str = Form("prd"),
    prd: list[UploadFile] = File(default_factory=list),
    figma_pngs: list[UploadFile] = File(default_factory=list),
    testcases: UploadFile | None = File(None),
    apk: UploadFile | None = File(None),
    ios_app: UploadFile | None = File(None),
    semantics_ids: UploadFile | None = File(None),
):
    settings = get_settings()
    name = name.strip()
    if not name:
        raise HTTPException(400, "Job name is required")
    if app not in settings.apps and app != "both":
        raise HTTPException(400, f"Unknown app '{app}'")
    environment = environment.strip().lower()
    if environment == "prod":
        raise HTTPException(400, "Runs against prod are blocked in v1. Use dev or UAT.")
    feature_key = (feature_key.strip().upper() or _feature_key(name))
    if not re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", feature_key):
        raise HTTPException(400, "Feature key must be 1-8 letters/digits starting with a letter, e.g. CW")

    links = [l.strip() for l in re.split(r"[\s,]+", figma_links) if l.strip()]
    notion_links = [l.strip() for l in re.split(r"[\s,]+", prd_links) if l.strip()]
    prds = [p for p in prd if p and p.filename]
    pngs = [p for p in figma_pngs if p and p.filename]
    web_url = web_url.strip()
    if web_url and not re.match(r"^https?://", web_url):
        raise HTTPException(400, "Web URL must start with http:// or https://")
    admin_url = admin_url.strip()
    if admin_url and not re.match(r"^https?://", admin_url):
        raise HTTPException(400, "Admin web app URL must start with http:// or https://")
    if admin_url and settings.is_web_app(app):
        raise HTTPException(400, "The Admin web app URL is for app jobs. This job tests the admin panel: give it as the web URL.")
    if settings.is_web_app(app):
        label = settings.apps[app].label
        if (apk and apk.filename) or (ios_app and ios_app.filename):
            raise HTTPException(400, f"{label} is tested by its web URL, so it takes no APK or iOS build")
        if not web_url and not dry_run:
            raise HTTPException(400, f"Add the web URL of the {label[0].lower()}{label[1:]}")
    if source not in ("prd", "testcases"):
        raise HTTPException(400, "Start from must be prd or testcases")
    if not dry_run:
        if source == "testcases" and not (testcases and testcases.filename):
            raise HTTPException(400, "Upload the test case sheet (XLSX or CSV): this job starts from test cases")
        if source == "prd" and not prds and not notion_links:
            raise HTTPException(400, "Upload the PRD or add a Notion link")
        if not links and not pngs:
            raise HTTPException(400, "Add a Figma link or upload Figma PNG exports")
        if not ((apk and apk.filename) or (ios_app and ios_app.filename) or web_url):
            raise HTTPException(400, "Add at least one build (APK, iOS .app zip) or a web URL")
        if notion_links:
            from app.parsers.notion import NotionError, parse_notion_url

            try:
                for l in notion_links:
                    parse_notion_url(l)
            except NotionError as e:
                raise HTTPException(400, str(e)) from e
        if links:
            from app.parsers.figma import FigmaError, merge_refs

            try:
                merge_refs(links)
            except FigmaError as e:
                raise HTTPException(400, str(e)) from e

    if ai_provider and ai_provider not in AI_CHOICES:
        raise HTTPException(400, "AI must be claude or local")
    job = Job(name=name, feature_key=feature_key, app=app, environment=environment, dry_run=dry_run,
              ai_provider=ai_provider or None, source=source)
    inputs: list[Input] = []
    try:
        for p in prds:
            inputs.append(await _save_upload(job.id, "prd", p))
        for p in pngs:
            inputs.append(await _save_upload(job.id, "figma_png", p))
        if testcases and testcases.filename:
            inputs.append(await _save_upload(job.id, "testcases", testcases))
        if apk and apk.filename:
            inputs.append(await _save_upload(job.id, "apk", apk))
        if ios_app and ios_app.filename:
            inputs.append(await _save_upload(job.id, "ios_app", ios_app))
        if semantics_ids and semantics_ids.filename:
            inputs.append(await _checked_id_list(job.id, semantics_ids))
    except HTTPException:
        import shutil

        shutil.rmtree(settings.job_dir(job.id), ignore_errors=True)
        raise
    for l in notion_links:
        inputs.append(Input(job_id=job.id, kind="prd_link", url=l))
    for l in links:
        inputs.append(Input(job_id=job.id, kind="figma_link", url=l))
    if web_url:
        inputs.append(Input(job_id=job.id, kind="web_url", url=web_url))
    if admin_url:
        inputs.append(Input(job_id=job.id, kind="admin_url", url=admin_url))

    with session() as s:
        s.add(job)
        s.commit()
        for i in inputs:
            s.add(i)
        s.commit()
    create_steps(job.id)
    pipeline.start(job.id)
    return _job_out(_get_job(job.id), with_details=True)


@router.get("/jobs")
def list_jobs():
    from app import versions

    with session() as s:
        jobs = s.exec(select(Job).where(Job.id != "suite").order_by(Job.created_at.desc())).all()  # "suite": Suite page runs
        rows = s.exec(select(RunResult.flow_name, RunResult.status, Run.job_id, Run.id)
                      .join(Run, RunResult.run_id == Run.id).order_by(Run.id)).all()
    latest: dict[str, dict[str, str]] = {}  # job -> test case -> its newest result on any platform
    for name, status, job_id, _ in rows:
        m = TC_ID.match(name or "")
        if m:
            latest.setdefault(job_id, {})[m.group(1)] = status
    out = []
    for j in jobs:
        d = _job_out(j)
        lv = versions.latest(j.id)
        res = latest.get(j.id, {})
        d["results"] = {"cases": versions.count_cases([lv.id]).get(lv.id, 0) if lv else 0,
                        "passed": sum(v == "passed" for v in res.values()),
                        "failed": sum(v != "passed" for v in res.values())}
        out.append(d)
    return out


TC_ID = re.compile(r"^(TC-[A-Z0-9]+-\d+)\b")


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    return _job_out(_get_job(job_id), with_details=True)


@router.get("/jobs/{job_id}/delete")
def delete_preview(job_id: str):
    """What deleting the job removes, and why it can't be deleted now (if so)."""
    from app import deletion

    _get_job(job_id)
    return {**deletion.preview(job_id), "blocked": deletion.blockers(job_id)}


@router.delete("/jobs/{job_id}")
def delete_job(job_id: str):
    from app import deletion

    try:
        return deletion.delete_job(job_id)
    except deletion.DeleteError as e:
        raise HTTPException(e.status, str(e)) from e


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    _get_job(job_id)
    if not pipeline.cancel(job_id):
        raise HTTPException(409, "Job is not running")
    return {"ok": True}


@router.post("/jobs/{job_id}/pause")
async def pause_job(job_id: str):
    """Step 7: finish the Maestro run in progress, then stop. Continue picks up with the flows not passed yet."""
    job = _get_job(job_id)
    if not pipeline.is_running(job_id):
        raise HTTPException(409, "Job is not running")
    if job.current_step != "s7_verify":
        raise HTTPException(409, "Only step 7 (running the suite) can pause; use Cancel job to stop other steps")
    pipeline.pause(job_id)
    return {"ok": True}


@router.post("/jobs/{job_id}/steps/{step_key}/retry")
async def retry_step(job_id: str, step_key: str, mode: str | None = None):
    """Runs the job again from this step. Step 7 takes mode=resume: only the flows that haven't passed (the
    ones not run yet and the failed ones); without it step 7 runs every flow again."""
    _get_job(job_id)
    if step_key not in STEP_KEYS:
        raise HTTPException(404, "Unknown step")
    if pipeline.is_running(job_id):
        raise HTTPException(409, "Job is running. Cancel it first.")
    if mode not in (None, "all", "resume"):
        raise HTTPException(400, "mode must be all or resume")
    pipeline.start(job_id, from_step=step_key, options={"s7_mode": mode} if mode else None)
    return {"ok": True}


@router.get("/jobs/{job_id}/events")
def list_events(job_id: str, after: int = 0, limit: int = 2000):
    _get_job(job_id)
    with session() as s:
        rows = s.exec(
            select(Event).where(Event.job_id == job_id, Event.id > after).order_by(Event.id).limit(limit)
        ).all()
    return [event_to_dict(e) for e in rows]


# ------------------------------------------------------------------ step 2 outputs
@router.get("/jobs/{job_id}/requirements")
def list_requirements(job_id: str):
    _get_job(job_id)
    with session() as s:
        rows = s.exec(select(Requirement).where(Requirement.job_id == job_id).order_by(Requirement.id)).all()
    return [
        {
            "id": r.id, "req_id": r.req_id, "title": r.title, "text": r.text,
            "acceptance_criteria": json.loads(r.acceptance_criteria_json), "source_ref": r.source_ref,
            "screens": json.loads(r.screens_json or "[]"),
        }
        for r in rows
    ]


@router.get("/jobs/{job_id}/gaps")
def list_gaps(job_id: str):
    _get_job(job_id)
    order = {"high": 0, "medium": 1, "low": 2}
    with session() as s:
        rows = s.exec(select(PrdGap).where(PrdGap.job_id == job_id)).all()
    rows = sorted(rows, key=lambda g: (g.status != "open", order.get(g.severity, 3), g.id))
    return [g.model_dump() for g in rows]


@router.patch("/gaps/{gap_id}")
def update_gap(gap_id: int, body: dict):
    with session() as s:
        g = s.get(PrdGap, gap_id)
        if not g:
            raise HTTPException(404, "Gap not found")
        if "answer" in body:
            g.answer = (body.get("answer") or "").strip() or None
            g.status = "answered" if g.answer else "open"
        if body.get("status") in ("open", "answered", "ignored"):
            g.status = body["status"]
        s.add(g)
        s.commit()
        s.refresh(g)
        out = g.model_dump()
    from app.events import bus

    bus.emit(out["job_id"], "gaps.updated", f"Gap {gap_id} {out['status']}", data={"gap_id": gap_id})
    return out


@router.get("/jobs/{job_id}/screens")
def list_screens(job_id: str):
    _get_job(job_id)
    with session() as s:
        rows = s.exec(select(Screen).where(Screen.job_id == job_id).order_by(Screen.id)).all()
    return [
        {"id": r.id, "name": r.name, "page": r.notes, "figma_node_id": r.figma_node_id,
         "has_image": bool(r.figma_png_path), "texts": json.loads(r.text_json or "[]")}
        for r in rows
    ]


@router.get("/screens/{screen_id}/image")
def screen_image(screen_id: int):
    with session() as s:
        r = s.get(Screen, screen_id)
    if not r or not r.figma_png_path or not Path(r.figma_png_path).exists():
        raise HTTPException(404, "No image")
    return FileResponse(r.figma_png_path)


@router.get("/jobs/{job_id}/prd.md")
def prd_markdown(job_id: str):
    p = get_settings().job_dir(_get_job(job_id).id) / "artifacts" / "prd.md"
    if not p.exists():
        raise HTTPException(404, "PRD not read yet")
    return FileResponse(p, media_type="text/markdown; charset=utf-8")


@router.get("/jobs/{job_id}/summary.md")
def summary_markdown(job_id: str):
    p = get_settings().job_dir(_get_job(job_id).id) / "artifacts" / "summary.md"
    if not p.exists():
        raise HTTPException(404, "No report yet: step 9 writes it")
    return FileResponse(p, media_type="text/markdown; charset=utf-8", filename=f"{job_id}-summary.md")


@router.get("/jobs/{job_id}/report")
def report(job_id: str):
    """Step 9's summary, with which runs still have an evidence report."""
    p = get_settings().job_dir(_get_job(job_id).id) / "artifacts" / "summary.json"
    if not p.exists():
        raise HTTPException(404, "No report yet: step 9 writes it")
    summary = json.loads(p.read_text())
    ids = {r["run_id"] for r in summary.get("runs", [])} | {
        pr.get("run_id") for f in summary.get("flows", []) for pr in (f.get("platforms") or {}).values()}
    with session() as s:
        runs = {r.id: r for r in s.exec(select(Run).where(Run.job_id == job_id, Run.id.in_([i for i in ids if i]))).all()}
    summary["evidence"] = {i: bool(r.report_dir and (Path(r.report_dir) / "evidence.html").exists()) for i, r in runs.items()}
    return summary


@router.get("/inputs/{input_id}/download")
def download_input(input_id: int):
    with session() as s:
        i = s.get(Input, input_id)
    if not i or not i.path or not Path(i.path).exists():
        raise HTTPException(404, "No file")
    return FileResponse(i.path, filename=i.filename or Path(i.path).name)
