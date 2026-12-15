"""The shared Test Pilot suite: every flow that passed step 7, from every job, grouped by feature.

data/suite/ is a copy of the app repo's Maestro suite (config.yaml, subflows/, ...) plus one folder per feature
group (share-flow/, conversation-screen/) with that group's flows, its own subflows (start.yaml) and web wrappers.
Each group has a _suite.yaml and the top level a testpilot_suite.yaml: Maestro workspace configs that run the
group (or every group) in order, carrying on after a failure, so the CLI can run them too:

    maestro test --config share-flow/_suite.yaml share-flow
    maestro test --config testpilot_suite.yaml .

Within a group the app keeps running between flows (lint rule 10); cases tagged fresh-app go first.
Runs from the Suite page belong to the hidden job "suite". The suite is rebuilt from the jobs' draft suites, so a
job's newest passed flow wins; "Commit suite" puts it on the local branch testpilot/suite (never pushed).
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import yaml
from sqlmodel import select

from app import versions
from app.config import Settings, get_settings
from app.db import session
from app.db.models import Flow, Job
from app.maestro import lint
from app.maestro.workspace import SKIP, flow_cases, suite_root

SUITE_JOB = "suite"
SEND_TAGS = sorted(lint.SEND_TAGS)


def root(settings: Settings | None = None) -> Path:
    return (settings or get_settings()).data_dir / "suite"


def index_path(settings: Settings | None = None) -> Path:
    return root(settings) / "index.json"


def suite_job() -> Job:
    """The hidden job that owns Suite page runs (their events and evidence)."""
    st = get_settings()
    with session() as s:
        job = s.get(Job, SUITE_JOB)
        if job is None:
            app = next(iter(st.apps), "both") if len(st.apps) == 1 else "both"
            job = Job(id=SUITE_JOB, name="Test Pilot suite", feature_key="SUITE", app=app, environment="uat",
                      status="done", source="suite")
            s.add(job)
            s.commit()
            s.refresh(job)
    return job


def _head(text: str) -> dict:
    try:
        head = yaml.safe_load(lint._split(text)[0] or "{}") or {}
    except yaml.YAMLError:
        return {}
    return head if isinstance(head, dict) else {}


def rebuild(settings: Settings | None = None) -> dict:
    """Copies every job's passed flows into the shared suite, writes the suite files and index.json."""
    st = settings or get_settings()
    dst = root(st)
    dst.mkdir(parents=True, exist_ok=True)
    groups: dict[str, dict] = {}
    with session() as s:
        jobs = [j for j in s.exec(select(Job).where(Job.id != SUITE_JOB).order_by(Job.created_at)).all()
                if not st.is_web_app(j.app)]  # the admin panel's flows belong to its own repo, not the app's suite
        flows_by_job = {j.id: s.exec(select(Flow).where(Flow.job_id == j.id, Flow.state == "passed")).all() for j in jobs}

    # Group folders are rewritten from scratch; the rest is the app repo's suite
    for d in dst.iterdir() if dst.exists() else []:
        if d.is_dir() and (d / "_suite.yaml").exists():
            shutil.rmtree(d)
    src = st.maestro_dir
    if src.is_dir():
        for item in src.iterdir():
            if item.name in ("reports", "__pycache__") or item.name.startswith("."):
                continue
            if item.is_dir():
                shutil.copytree(item, dst / item.name, ignore=SKIP, dirs_exist_ok=True)
            elif item.is_file():
                shutil.copy2(item, dst / item.name)

    for job in jobs:
        jroot = suite_root(st, job.id)
        cases = {c["tc_id"]: c for c in flow_cases(job.id)}
        for f in flows_by_job[job.id]:
            if not (jroot / f.path).exists():
                continue
            slug = Path(f.path).parts[0]
            c = cases.get(f.tc_id, {})
            g = groups.setdefault(slug, {"slug": slug, "name": c.get("group") or job.name, "flows": [], "jobs": []})
            if job.id not in g["jobs"]:
                g["jobs"].append(job.id)
            for rel in (f.path, f.web_path):
                if rel and (jroot / rel).exists():
                    (dst / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(jroot / rel, dst / rel)
            for sub in (jroot / slug / "subflows").glob("*.yaml"):
                (dst / slug / "subflows").mkdir(parents=True, exist_ok=True)
                shutil.copy2(sub, dst / slug / "subflows" / sub.name)
            text = (jroot / f.path).read_text(errors="replace")
            head = _head(text)
            tags = [str(t) for t in head.get("tags") or []]
            g["flows"] = [x for x in g["flows"] if x["tc_id"] != f.tc_id] + [{
                "tc_id": f.tc_id, "title": c.get("title") or str(head.get("name", "")), "priority": c.get("priority") or "",
                "platforms": c.get("platforms") or [], "file": f.path,
                "web_file": f.web_path if f.web_path and (jroot / f.web_path).exists() else None,
                "name": str(head.get("name", "")), "tags": tags, "fresh_app": lint.FRESH_TAG in tags,
                "sends": bool(lint.SEND_TAGS & set(tags)), "job_id": job.id, "job_name": job.name,
                "verified_at": f.updated_at.isoformat()}]

    order = {p: i for i, p in enumerate(versions.PRIORITIES)}
    for g in groups.values():
        # fresh-app cases first (they restart anyway), then by priority: the rest share one running app
        g["flows"].sort(key=lambda x: (not x["fresh_app"], order.get(x["priority"], 9), x["tc_id"]))
        (dst / g["slug"] / "_suite.yaml").write_text(_suite_yaml(
            f'the "{g["name"]}" feature', ["tc_*.yaml"], [x["name"] for x in g["flows"]],
            f"maestro test --config {g['slug']}/_suite.yaml {g['slug']}"))
    ordered = sorted(groups.values(), key=lambda g: g["name"].lower())
    (dst / "testpilot_suite.yaml").write_text(_suite_yaml(
        "every Test Pilot feature group", [f"{g['slug']}/tc_*.yaml" for g in ordered],
        [x["name"] for g in ordered for x in g["flows"]], "maestro test --config testpilot_suite.yaml ."))
    index = {"built_at": datetime.now(timezone.utc).isoformat(), "groups": ordered}
    index_path(st).write_text(json.dumps(index, indent=2))
    return index


def _suite_yaml(what: str, globs: list[str], names: list[str], cli: str) -> str:
    body = {"flows": globs, "excludeTags": SEND_TAGS,
            "executionOrder": {"continueOnFailure": True, "flowsOrder": names}}
    return (f"# Test Pilot suite for {what}, written by Test Pilot (don't edit: it is rebuilt).\n"
            f"# Runs in this order without restarting the app between cases. Flows that send a real message are left out.\n"
            f"# Run it: {cli}\n" + yaml.safe_dump(body, sort_keys=False, allow_unicode=True))


def index(settings: Settings | None = None) -> dict:
    """The suite's groups and flows, rebuilt when a job has verified a flow since the last build."""
    st = settings or get_settings()
    p = index_path(st)
    with session() as s:
        newest = s.exec(select(Flow.updated_at).where(Flow.state == "passed").order_by(Flow.updated_at.desc())).first()
    if p.exists():
        data = json.loads(p.read_text())
        built = datetime.fromisoformat(data["built_at"]).replace(tzinfo=None)
        if newest is None or newest.replace(tzinfo=None) <= built:
            return data
    return rebuild(st)


def run_files(idx: dict, slugs: list[str], platform: str, include_sends: bool) -> list[str]:
    """The flow files of these groups (all when empty), in suite order, for one platform."""
    out = []
    for g in idx["groups"]:
        if slugs and g["slug"] not in slugs:
            continue
        for f in g["flows"]:
            if f["sends"] and not include_sends:
                continue
            if f["platforms"] and platform not in f["platforms"]:
                continue
            if platform == "web":
                if f["web_file"]:
                    out.append(f["web_file"])
            else:
                out.append(f["file"])
    return out


def commit_files(settings: Settings | None = None) -> dict[str, str]:
    """The suite's own files (group folders and testpilot_suite.yaml) as {repo path: text} for the app repo."""
    st = settings or get_settings()
    dst, base = root(st), st.maestro_suite.strip("/")
    idx = index(st)
    files = {f"{base}/testpilot_suite.yaml": (dst / "testpilot_suite.yaml").read_text()}
    for g in idx["groups"]:
        for p in sorted((dst / g["slug"]).rglob("*.yaml")):
            files[f"{base}/{p.relative_to(dst).as_posix()}"] = p.read_text()
    return files
