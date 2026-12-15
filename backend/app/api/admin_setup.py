"""Admin settings an app job's cases need: the panel's URL, the actions there are, the normal values a person saves,
and what is changed right now (app/maestro/admin_setup.py has the rules)."""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException
from sqlmodel import select

from app import versions
from app.api.jobs import _get_job
from app.config import get_settings
from app.db import session
from app.db.models import Input
from app.maestro import admin_setup
from app.maestro.runner import runs

router = APIRouter(prefix="/api")


def checked_url(url: str) -> str:
    url = url.strip()
    if url and not re.match(r"^https?://[^\s/]+", url):
        raise HTTPException(400, "The Admin web app URL must start with http:// or https://")
    return url


def _app_job(job_id: str):
    job, st = _get_job(job_id), get_settings()
    if st.is_web_app(job.app):
        raise HTTPException(400, "This job tests the admin panel itself. Admin settings are for app jobs.")
    if not st.is_web_app(admin_setup.ADMIN_APP):
        raise HTTPException(400, "config.toml has no [apps.admin] section. Copy it from config.example.toml.")
    return job, st


@router.get("/jobs/{job_id}/admin-setup")
def get_admin_setup(job_id: str):
    _, st = _app_job(job_id)
    url = admin_setup.job_url(job_id)
    actions = admin_setup.read_actions(st)
    v = versions.get_version(job_id, "approved") or versions.get_version(job_id, "latest")
    used: dict[str, dict[str, set[str]]] = {}  # setting -> parameter -> cases
    problems = []
    for c in (versions.case_to_dict(x) for x in versions.cases(v.id)) if v else []:
        lines = admin_setup.lines_in(c["preconditions"])
        if not lines:
            continue
        needs, bad = admin_setup.parse(lines, actions)
        problems += [{"tc_id": c["tc_id"], "text": p} for p in bad]
        for setting, vals in needs.items():
            for k in vals:
                used.setdefault(setting, {}).setdefault(k, set()).add(c["tc_id"])
    data = admin_setup.load(url, st) if url else {"normal": {}, "set": {}}
    settings = []
    for setting in sorted(set(used) | set(data["normal"])):
        a = actions.get(setting.split("|")[0].strip())
        if not a:
            continue
        normal = data["normal"].get(setting, {})
        params = [k for k in a.values if k in used.get(setting, {}) or k in normal]
        settings.append({"setting": setting, "warning": a.warning,
                         "params": [{"name": k, "allowed": a.values[k], "normal": normal.get(k, ""),
                                     "used_by": sorted(used.get(setting, {}).get(k, []))} for k in params]})
    back = admin_setup.changed(data)
    return {"url": url or "", "actions": [a.to_dict() for a in actions.values()], "settings": settings, "problems": problems,
            "missing_login": st.for_app(admin_setup.ADMIN_APP).missing_login(),
            "changed": admin_setup.describe(back), "busy": bool(url and runs.admin_busy(url))}


@router.put("/jobs/{job_id}/admin-setup")
def put_admin_setup(job_id: str, body: dict):
    """{url?: "https://...", normal?: {setting: {PARAMETER: value}}}: replaces what it gives."""
    _, st = _app_job(job_id)
    if "url" in body:
        url, old = checked_url(str(body["url"] or "")), admin_setup.job_url(job_id)
        if old and admin_setup.norm_url(old) != admin_setup.norm_url(url) and runs.admin_busy(old):
            raise HTTPException(409, "A run is using this admin panel's settings. Wait for it to finish, then change the URL.")
        with session() as s:
            for i in s.exec(select(Input).where(Input.job_id == job_id, Input.kind == "admin_url")).all():
                s.delete(i)
            if url:
                s.add(Input(job_id=job_id, kind="admin_url", url=url))
            s.commit()
    if "normal" in body:
        url = admin_setup.job_url(job_id)
        normal = body["normal"]
        if not url:
            raise HTTPException(400, "Add the Admin web app URL first")
        if not isinstance(normal, dict) or not all(isinstance(v, dict) for v in normal.values()):
            raise HTTPException(400, "normal must be {setting: {PARAMETER: value}}")
        try:
            admin_setup.save_normal(url, normal, st)
        except admin_setup.AdminSetupError as e:
            raise HTTPException(400, str(e)) from e
    return get_admin_setup(job_id)


@router.get("/admin-setup/changed")
def changed():
    """Admin panels whose settings Test Pilot changed and no run is using: a put back failed, or Test Pilot was
    stopped in the middle."""
    return [x for x in admin_setup.left_changed() if not runs.admin_busy(x["url"])]


@router.post("/admin-setup/put-back")
async def put_back(body: dict):
    url = str(body.get("url") or "")
    if admin_setup.norm_url(url) not in {x["url"] for x in admin_setup.left_changed()}:
        raise HTTPException(404, "Nothing to put back for this admin panel")
    if runs.admin_busy(url):
        raise HTTPException(409, "A run is using this admin panel's settings. They are put back when it ends.")
    if err := await runs.put_back_now(url):
        raise HTTPException(502, f"Could not put the settings back: {err}")
    return {"ok": True}
