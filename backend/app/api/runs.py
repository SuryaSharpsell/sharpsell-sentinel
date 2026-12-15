"""Devices, flows and Maestro runs (build spec: /api/devices, /api/jobs/{id}/flows, /api/jobs/{id}/runs,
/api/runs/{id}, /api/tools/maestro-studio)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from sqlmodel import select

from app.api.jobs import _get_job, _save_upload
from app.config import get_settings
from app.db import session
from app.db.models import Flow, Input, Run, RunResult
from app.maestro import admin_setup, devices, lint
from app.maestro.flows import list_flows
from app.maestro.workspace import suite_root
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
    d["admin"] = json.loads(d.pop("admin_json", "") or "null")
    if d["admin"]:
        d["admin"]["has_evidence"] = bool(r.report_dir and (Path(r.report_dir) / "admin" / "evidence.html").exists())
    if results is not None:
        d["results"] = [{
            **x.model_dump(exclude={"screenshot_path", "evidence_dir"}),
            "has_screenshot": bool(x.screenshot_path and Path(x.screenshot_path).exists()),
        } for x in results]
    return d


@router.get("/devices")
def get_devices():
    return devices.list_devices()


@router.get("/devices/{platform}/{device_id}/screen")
def device_screen(platform: str, device_id: str):
    try:
        data, media = devices.screen(platform, device_id)
    except devices.DeviceError as e:
        raise HTTPException(404, str(e)) from e
    return Response(data, media_type=media, headers={"Cache-Control": "no-store"})


@router.post("/devices/boot")
def boot_device(body: dict):
    try:
        return {"message": devices.boot(body.get("platform", ""), body.get("id", ""))}
    except devices.DeviceError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/jobs/{job_id}/flows")
def get_flows(job_id: str):
    st = get_settings().for_app(_get_job(job_id).app)
    web_only = st.is_web_app(_get_job(job_id).app)  # the admin panel: only the flows this job wrote, on web
    suite = st.suite_source
    flows = [] if web_only else list_flows(suite)
    # last result per flow and platform, from this job's runs
    with session() as s:
        rows = s.exec(
            select(RunResult, Run).join(Run, RunResult.run_id == Run.id).where(Run.job_id == job_id).order_by(Run.id)
        ).all()
    last: dict[str, dict[str, dict]] = {}
    for res, run in rows:
        last.setdefault(res.flow_file, {})[run.platform] = {"status": res.status, "run_id": run.id, "error": res.error}
    plan = _plan_cases(job_id)
    for f in flows:
        f["results"] = last.get(f["stem"], {})
        f["priority"] = min((plan[t][0] for t in f["tc_ids"] if t in plan), default=None)
    return {"suite": str(suite), "exists": suite.is_dir(), "flows": flows, "job_flows": job_flows(job_id, plan, last),
            "web_only": web_only}


def _plan_cases(job_id: str) -> dict[str, tuple[str, str]]:
    """Test case ID -> (priority, title), from the approved plan (else the latest)."""
    from app import versions

    v = versions.get_version(job_id, "approved") or versions.get_version(job_id, "latest")
    return {c.tc_id: (c.priority, c.title) for c in versions.cases(v.id)} if v else {}


def job_flows(job_id: str, plan: dict[str, tuple[str, str]], last: dict[str, dict]) -> list[dict]:
    """The flows Test Pilot wrote for this job (steps 6-7), in its draft suite, with their case's priority."""
    root = suite_root(get_settings(), job_id)
    with session() as s:
        rows = s.exec(select(Flow).where(Flow.job_id == job_id).order_by(Flow.id)).all()
    return [{"tc_id": f.tc_id, "title": plan.get(f.tc_id, ("", ""))[1], "priority": plan.get(f.tc_id, (None,))[0],
             "state": f.state, "blocked_reason": f.blocked_reason, "file": f.path,
             "web_file": f.web_path if f.web_path and (root / f.web_path).exists() else None,
             "tags": _tags(root / f.path), "admin": admin_setup.flow_lines(root, f.path), "results": last.get(Path(f.path).stem, {})}
            for f in rows if (root / f.path).exists()]


def _tags(path: Path) -> list[str]:
    try:
        head = yaml.safe_load(lint._split(path.read_text(errors="replace"))[0]) or {}
    except yaml.YAMLError:
        return []
    return [str(t) for t in head.get("tags") or []] if isinstance(head, dict) else []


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
    st = get_settings().for_app(job.app)
    if st.is_web_app(job.app):
        if platform != "web":
            raise HTTPException(400, f"{st.apps[job.app].label} runs on web only")
        if body.get("source") != "job":
            raise HTTPException(400, f"{st.apps[job.app].label}: run the flows this job wrote")
        if missing := st.missing_login():
            raise HTTPException(400, f"{' and '.join(missing)} not set, so no flow can log in. Add the test account to .env and restart Test Pilot.")
    if not maestro_bin():
        raise HTTPException(400, "Maestro CLI not found. Install it: curl -Ls https://get.maestro.mobile.dev | bash")
    if not st.is_web_app(job.app) and not st.maestro_dir.is_dir():
        raise HTTPException(400, f"Maestro suite not found at {st.maestro_dir}. Check app_repo_path in config.toml.")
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
    suite_dir = None
    if body.get("source") == "job":  # the flows Test Pilot wrote, from the job's draft suite
        root = suite_root(get_settings(), job_id)
        if not flows:
            raise HTTPException(400, "Pick at least one of this job's flows")
        if missing := [f for f in flows if not (root / f).is_file()]:
            raise HTTPException(400, f"Not in this job's flows: {', '.join(missing[:3])}")
        suite_dir = str(root)
    root = Path(suite_dir) if suite_dir else st.maestro_dir
    batches = [flows]  # one run per set of admin settings the picked flows need, normal values first
    if flows and not st.is_web_app(job.app):
        if why := admin_setup.check_files(job_id, root, flows, st):
            raise HTTPException(400, why)
        batches = [files for _, files in admin_setup.grouped(root, flows, st)]
    made = [Run(
        job_id=job_id, platform=platform, device_id=device_id, device_name=dev["name"],
        flows_json=json.dumps(files), include_tags=",".join(body.get("include_tags") or []),
        exclude_tags=",".join(body.get("exclude_tags") or []),
        app_id=(body.get("app_id") or app_id_for(job, platform)) if platform != "web" else "",
        install_build=bool(body.get("install_build", True)), headless=bool(body.get("headless", False)),
        suite_dir=suite_dir,
    ) for files in batches]
    return start_all(made)


def start_all(made: list[Run]) -> dict:
    """Starts the runs; on one device they follow each other. The first one, with the IDs of all in `also`."""
    with session() as s:
        for r in made:  # one by one: their IDs follow their order
            s.add(r)
            s.commit()
            s.refresh(r)
    for r in made:
        runs.start(r.id)
    return {**run_out(made[0]), "also": [r.id for r in made[1:]]}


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
    if get_settings().is_web_app(job.app):
        raise HTTPException(400, f"{get_settings().apps[job.app].label} is tested by its web URL, so it takes no APK or iOS build")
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
