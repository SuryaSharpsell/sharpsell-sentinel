"""Devices, flows and Maestro runs (build spec: /api/devices, /api/jobs/{id}/flows, /api/jobs/{id}/runs,
/api/runs/{id}, /api/tools/maestro-studio)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlmodel import select

from app.api.jobs import _get_job, _save_upload
from app.config import get_settings
from app.db import session
from app.db.models import Input, Run, RunResult
from app.maestro import devices
from app.maestro.flows import list_flows
from app.events import bus
from app.maestro.runner import _builds, app_id_for, build_for, maestro_bin, runs
from app.parsers import builds as builds_parser

router = APIRouter(prefix="/api")
_studio: dict[str, subprocess.Popen] = {}


def run_out(r: Run, results: list[RunResult] | None = None) -> dict:
    d = r.model_dump()
    d["flows"] = json.loads(r.flows_json or "[]")
    d.pop("flows_json", None)
    for k in ("created_at", "started_at", "ended_at"):
        d[k] = d[k].isoformat() if d[k] else None
    d["has_evidence"] = bool(r.report_dir and (Path(r.report_dir) / "evidence.html").exists())
    d["active"] = runs.is_active(r.id)
    if results is not None:
        d["results"] = [{
            **x.model_dump(exclude={"screenshot_path", "evidence_dir"}),
            "has_screenshot": bool(x.screenshot_path and Path(x.screenshot_path).exists()),
        } for x in results]
    return d


@router.get("/devices")
def get_devices():
    return devices.list_devices()


@router.post("/devices/boot")
def boot_device(body: dict):
    try:
        return {"message": devices.boot(body.get("platform", ""), body.get("id", ""))}
    except devices.DeviceError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/jobs/{job_id}/flows")
def get_flows(job_id: str):
    _get_job(job_id)
    suite = get_settings().maestro_dir
    flows = list_flows(suite)
    # last result per flow and platform, from this job's runs
    with session() as s:
        rows = s.exec(
            select(RunResult, Run).join(Run, RunResult.run_id == Run.id).where(Run.job_id == job_id).order_by(Run.id)
        ).all()
    last: dict[str, dict[str, dict]] = {}
    for res, run in rows:
        last.setdefault(res.flow_file, {})[run.platform] = {"status": res.status, "run_id": run.id, "error": res.error}
    for f in flows:
        f["results"] = last.get(f["stem"], {})
    return {"suite": str(suite), "exists": suite.is_dir(), "flows": flows}


@router.get("/flows/{path:path}")
def get_flow(path: str):
    suite = get_settings().maestro_dir.resolve()
    f = (suite / path).resolve()
    if suite not in f.parents or f.suffix != ".yaml" or not f.is_file():
        raise HTTPException(404, "Flow not found")
    return {"file": path, "yaml": f.read_text(errors="replace")}


@router.post("/jobs/{job_id}/runs")
async def start_run(job_id: str, body: dict):
    job = _get_job(job_id)
    platform = body.get("platform")
    if platform not in ("ios", "android", "web"):
        raise HTTPException(400, "platform must be ios, android or web")
    if not maestro_bin():
        raise HTTPException(400, "Maestro CLI not found. Install it: curl -Ls https://get.maestro.mobile.dev | bash")
    if not get_settings().maestro_dir.is_dir():
        raise HTTPException(400, f"Maestro suite not found at {get_settings().maestro_dir}. Check app_repo_path in config.toml.")
    device_id = body.get("device_id") or ("chromium" if platform == "web" else "")
    devs = {d["id"]: d for d in devices.list_devices()}
    dev = devs.get(device_id)
    if not dev or dev["platform"] != platform:
        raise HTTPException(400, "Pick a device for this platform")
    if dev["state"] != "booted":
        raise HTTPException(400, f"{dev['name']} is not running. Click Boot, wait for it to start, then Run.")
    flows = [str(f) for f in body.get("flows") or []]
    if any(".." in f or f.startswith("/") for f in flows):
        raise HTTPException(400, "Flow paths must be inside the suite")
    run = Run(
        job_id=job_id, platform=platform, device_id=device_id, device_name=dev["name"],
        flows_json=json.dumps(flows), include_tags=",".join(body.get("include_tags") or []),
        exclude_tags=",".join(body.get("exclude_tags") or []),
        app_id=(body.get("app_id") or app_id_for(job, platform)) if platform != "web" else "",
        install_build=bool(body.get("install_build", True)), headless=bool(body.get("headless", False)),
    )
    with session() as s:
        s.add(run)
        s.commit()
        s.refresh(run)
    runs.start(run.id)
    return run_out(run)


@router.get("/jobs/{job_id}/runs")
def list_runs(job_id: str):
    _get_job(job_id)
    with session() as s:
        rows = s.exec(select(Run).where(Run.job_id == job_id).order_by(Run.id.desc())).all()
    return [run_out(r) for r in rows]


def _run(run_id: int) -> Run:
    with session() as s:
        r = s.get(Run, run_id)
    if not r:
        raise HTTPException(404, "Run not found")
    return r


@router.get("/runs/{run_id}")
def get_run(run_id: int):
    r = _run(run_id)
    with session() as s:
        results = s.exec(select(RunResult).where(RunResult.run_id == run_id).order_by(RunResult.status, RunResult.id)).all()
    return run_out(r, list(results))


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: int):
    _run(run_id)
    if not runs.cancel(run_id):
        raise HTTPException(409, "Run is not active")
    return {"ok": True}


@router.get("/runs/{run_id}/files/{path:path}")
def run_file(run_id: int, path: str):
    """evidence.html, report.html and files they link to (commands.json, screenshots)."""
    r = _run(run_id)
    if not r.report_dir:
        raise HTTPException(404, "No output yet")
    base = Path(r.report_dir).resolve()
    f = (base / path).resolve()
    if base not in f.parents or not f.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(f)


@router.get("/run-results/{result_id}/screenshot")
def result_screenshot(result_id: int):
    with session() as s:
        x = s.get(RunResult, result_id)
    if not x or not x.screenshot_path or not Path(x.screenshot_path).exists():
        raise HTTPException(404, "No screenshot")
    return FileResponse(x.screenshot_path)


@router.get("/jobs/{job_id}/builds")
def job_builds(job_id: str):
    job = _get_job(job_id)
    info = _builds(job_id)
    return {p: {"app_id": app_id_for(job, p), "has_build": build_for(job_id, p) is not None,
                "file": (info.get(p) or {}).get("file"), "version": (info.get(p) or {}).get("version")}
            for p in ("ios", "android")}


@router.post("/jobs/{job_id}/builds")
async def add_build(job_id: str, file: UploadFile = File(...)):
    """Adds or replaces the job's APK or iOS simulator .app (zipped) without re-running step 1."""
    job = _get_job(job_id)
    name = (file.filename or "").lower()
    kind = "apk" if name.endswith(".apk") else "ios_app" if name.endswith((".zip", ".ipa")) else None
    if not kind:
        raise HTTPException(400, "Upload an Android .apk or a zipped iOS simulator .app")
    inp = await _save_upload(job_id, kind, file)
    art = get_settings().job_dir(job_id) / "artifacts"
    try:
        if kind == "apk":
            info = builds_parser.read_apk(Path(inp.path))
        else:
            import shutil

            shutil.rmtree(art / "ios_app", ignore_errors=True)  # the old .app must not be installed by mistake
            info = builds_parser.read_ios_app(Path(inp.path), art / "ios_app")
    except builds_parser.BuildError as e:
        Path(inp.path).unlink(missing_ok=True)
        raise HTTPException(400, str(e)) from e
    with session() as s:
        for old in s.exec(select(Input).where(Input.job_id == job_id, Input.kind == kind)).all():
            s.delete(old)
        s.add(inp)
        s.commit()
    rows = [b for b in _builds(job_id).values() if b.get("platform") != info.platform]
    rows.append({"platform": info.platform, "file": file.filename, "app_id": info.app_id, "version": info.version, "note": info.note})
    art.mkdir(parents=True, exist_ok=True)
    (art / "builds.json").write_text(json.dumps(rows, indent=2))
    label = "Android" if info.platform == "android" else "iOS"
    keys = ["common", "standalone"] if job.app == "both" else [job.app]
    allowed = {i for k in keys if k in get_settings().apps for i in get_settings().apps[k].ids}
    warn = bool(info.app_id and allowed and info.app_id not in allowed)
    msg = f"{label} build added: {file.filename}" + (f", app ID {info.app_id}" if info.app_id else "") + (
        f", version {info.version}" if info.version else "")
    bus.emit(job_id, "log", msg + (". This app ID is not in config.toml for this app." if warn else ""),
             level="warn" if warn or info.note else "info", data={"build": rows[-1]})
    return {"platform": info.platform, "app_id": info.app_id, "version": info.version, "note": info.note, "warning": warn}


@router.post("/tools/maestro-studio")
def maestro_studio():
    exe = maestro_bin()
    if not exe:
        raise HTTPException(400, "Maestro CLI not found")
    p = _studio.get("proc")
    if p is None or p.poll() is not None:
        # Studio opens the `Maestro` folder inside the folder it starts in, so start it in the app repo
        _studio["proc"] = subprocess.Popen([exe, "studio"], cwd=str(get_settings().app_repo_path),
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return {"ok": True, "message": "Maestro Studio is starting; it opens in your browser"}
    return {"ok": True, "message": "Maestro Studio is already running (http://localhost:9999)"}
