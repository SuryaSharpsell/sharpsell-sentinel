"""The Flows tab: the job's draft Maestro suite as Maestro Studio shows it (folders and files), one file read as
plain steps beside the test case it automates, and approving flows one at a time."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from sqlmodel import select

from app import versions
from app.api.generated import _case_ids, _unknown_ids, flow_out, generated_flow, missing_steps
from app.api.jobs import _get_job
from app.config import get_settings
from app.db import session
from app.db.models import Flow, IdContract, now
from app.engine.steps.s5_ids import app_ids, id_set
from app.maestro import casemap, lint, priority_tags, readable
from app.maestro.flows import suite_config
from app.maestro.workspace import flow_cases, selected_tc_ids, suite_root

router = APIRouter(prefix="/api")

HIDDEN = {".DS_Store", "__pycache__", ".maestro"}


def _role(rel: str, job_paths: dict[str, Flow], web_paths: dict[str, Flow]) -> str:
    name = rel.rsplit("/", 1)[-1]
    if rel in job_paths:
        return "flow"
    if rel in web_paths:
        return "web"
    if not name.endswith((".yaml", ".yml")):
        return "doc" if name.endswith(".md") else "script" if name.endswith((".py", ".sh", ".js")) else "other"
    if name == "config.yaml" and "/" not in rel:
        return "config"
    if "subflows/" in rel or rel.startswith("subflows"):
        return "subflow"
    if rel.startswith("web/") or "/web/" in rel:
        return "web"
    return "app_flow"


def _flows(job_id: str) -> list[Flow]:
    with session() as s:
        return list(s.exec(select(Flow).where(Flow.job_id == job_id)).all())


def _reviewable(f: Flow) -> bool:
    return f.state != "drafting" and not (f.state == "blocked" and f.blocked_reason in ("lint", "missing_id"))


@router.get("/jobs/{job_id}/suite")
def suite_tree(job_id: str):
    """Folders and files of the job's draft suite; this job's folders first."""
    _get_job(job_id)
    st = get_settings()
    root = suite_root(st, job_id)
    if not root.is_dir():
        return {"exists": False, "tree": [], "summary": None}
    flows = _flows(job_id)
    chosen = set(selected_tc_ids(st, job_id, latest_ok=True))
    cases = {c["tc_id"]: c for c in flow_cases(job_id, latest_ok=True)}
    known = id_set(job_id, st)
    job_paths = {f.path: f for f in flows}
    web_paths = {f.web_path: f for f in flows if f.web_path}
    mine = {p.split("/", 1)[0] for p in job_paths if "/" in p}
    cfg = suite_config(root)
    excluded = set(cfg.get("excludeTags") or [])

    def node(p: Path) -> dict | None:
        rel = p.relative_to(root).as_posix()
        if p.name in HIDDEN or p.name.startswith("."):
            return None
        if p.is_dir():
            kids = [n for n in (node(c) for c in sorted(p.iterdir(), key=lambda c: (c.is_file(), c.name))) if n]
            return {"name": p.name, "path": rel, "dir": True, "mine": rel.split("/", 1)[0] in mine, "children": kids}
        role = _role(rel, job_paths, web_paths)
        out = {"name": p.name, "path": rel, "dir": False, "role": role, "mine": rel.split("/", 1)[0] in mine}
        f = job_paths.get(rel) or web_paths.get(rel)
        if f:
            c = cases.get(f.tc_id) or {}
            out.update({"tc_id": f.tc_id, "flow_id": f.id, "title": c.get("title", ""), "priority": c.get("priority", ""),
                        "state": f.state, "approved": bool(f.approved_at), "picked": f.tc_id in chosen,
                        "problem": _problem(f, known) if role == "flow" else None})
        if role in ("flow", "app_flow") and p.suffix in (".yaml", ".yml"):
            tags = readable.header(p.read_text(errors="replace"))["tags"]
            out["excluded_by"] = sorted(excluded & set(tags))
        return out

    kids = [n for n in (node(c) for c in sorted(root.iterdir(), key=lambda c: (c.is_file(), c.name))) if n]
    kids.sort(key=lambda n: (not n.get("mine"), not n["dir"], n["name"]))
    picked = [f for f in flows if f.tc_id in chosen]
    return {
        "exists": True,
        "root": root.as_posix(),
        "tree": kids,
        "summary": {
            "flows": len(picked), "folders": sorted(mine),
            "approved": sum(1 for f in picked if f.approved_at),
            "to_review": sum(1 for f in picked if _reviewable(f) and not f.approved_at and not _problem(f, known)),
            "problems": sum(1 for f in picked if _problem(f, known)),
            "passed": sum(1 for f in picked if f.state == "passed"),
            "excluded_tags": sorted(excluded), "default_globs": [str(g) for g in cfg.get("flows") or []],
        },
    }


def _problem(f: Flow, known) -> str | None:
    """Why this flow can't be approved, or None."""
    if f.state == "drafting":
        return "Still being written"
    if f.state == "blocked" and f.blocked_reason == "missing_id":
        return "The app has no ID for an element this case needs"
    if f.state == "blocked" and f.blocked_reason == "lint":
        return "The YAML breaks a lint rule"
    bad = _unknown_ids(f, known)
    if bad:
        return f"Uses {len(bad)} ID{'s' if len(bad) > 1 else ''} the app doesn't have"
    gap = missing_steps(f)
    if gap:
        return f"Leaves out step{'s' if len(gap) > 1 else ''} {', '.join(map(str, gap))} of the test case"
    return None


def _labels(job_id: str) -> dict[str, str]:
    """Semantics ID -> what it is: step 5's element name, else the doc comment in the app's IDs file."""
    out: dict[str, str] = {}
    for i in app_ids(job_id):
        first = (i.doc or "").split(". ")[0].strip()
        if first and len(first) <= 60 and not first.endswith(":"):  # a short name, not a doc sentence cut short
            out[i.id] = first
    with session() as s:
        for r in s.exec(select(IdContract).where(IdContract.job_id == job_id)).all():
            out[r.semantics_id] = r.element + (f" · {r.screen}" if r.screen else "")
    return out


def _used_by(root: Path, rel: str) -> list[str]:
    """Files whose runFlow points at `rel`."""
    out = []
    for p in sorted(root.rglob("*.yaml")):
        other = p.relative_to(root).as_posix()
        if other == rel or any(part.startswith(".") for part in p.parts):
            continue
        try:
            targets = lint._runflow_targets(p.read_text(errors="replace"))
        except OSError:
            continue
        if any(readable.resolve(other, t) == rel for t in targets):
            out.append(other)
    return out


@router.get("/jobs/{job_id}/suite/file")
def suite_file(job_id: str, path: str):
    """One file of the suite: its text, its steps in words, the IDs it uses, and for a job flow its case."""
    _get_job(job_id)
    st = get_settings()
    root = suite_root(st, job_id).resolve()
    p = (root / path).resolve()
    if root not in p.parents or not p.is_file():
        raise HTTPException(404, "No such file in the suite")
    rel = p.relative_to(root).as_posix()
    text = p.read_text(errors="replace")
    flows = _flows(job_id)
    job_paths = {f.path: f for f in flows}
    web_paths = {f.web_path: f for f in flows if f.web_path}
    role = _role(rel, job_paths, web_paths)
    out: dict = {"path": rel, "role": role, "text": text, "steps": [], "header": None, "error": None, "ids": {},
                 "flow": None, "case": None, "used_by": [], "excluded_by": [], "map": None}
    if p.suffix not in (".yaml", ".yml") or role == "config":
        return out
    r = readable.read(text)
    out.update(r)
    for s in _walk(r["steps"]):
        if s["file"]:
            s["file"] = readable.resolve(rel, s["file"])
    known = id_set(job_id, st)
    labels = _labels(job_id)
    out["ids"] = {i: {"known": known is None or i in known, "label": labels.get(i, "")} for i in readable.ids_in(r["steps"])}
    excluded = set(suite_config(root).get("excludeTags") or [])
    out["excluded_by"] = sorted(excluded & set(r["header"]["tags"]))
    if role in ("subflow", "app_flow"):
        out["used_by"] = _used_by(root, rel)
    f = job_paths.get(rel) or web_paths.get(rel)
    if f:
        out["flow"] = {**generated_flow(f.id), "problem": _problem(f, known)}
        out["case"] = next((c for c in flow_cases(job_id, latest_ok=True) if c["tc_id"] == f.tc_id), None)
        if out["case"] and role == "flow":
            out["map"] = casemap.link(out["case"].get("steps") or [], r["steps"], labels,
                                      subflow_words=lambda target: _subflow_words(root, target))
    return out


def _subflow_words(root: Path, rel: str) -> set[str]:
    """What a subflow does, as words: the IDs it uses and the files it runs (open_share_sheet...)."""
    p = (root / rel).resolve()
    if root not in p.parents or not p.is_file():
        return set()
    text = p.read_text(errors="replace")
    words = set()
    for t in lint._runflow_targets(text):
        words |= casemap._words(t.rsplit("/", 1)[-1].rsplit(".", 1)[0])
    for i in readable.ids_in(readable.read(text)["steps"]):
        words |= casemap._words(i)
    return words


def _walk(steps: list[dict]):
    for s in steps:
        yield s
        yield from _walk(s["children"])


@router.post("/jobs/{job_id}/generated/review")
def review_flow(job_id: str, body: dict):
    """Approve (or un-approve) one flow's YAML. Doesn't start step 7: the Flows tab does that once you're done."""
    _get_job(job_id)
    tc_id, approved = str(body.get("tc_id") or ""), bool(body.get("approved", True))
    st = get_settings()
    with session() as s:
        f = s.exec(select(Flow).where(Flow.job_id == job_id, Flow.tc_id == tc_id)).first()
        if f is None:
            raise HTTPException(404, "No flow for that case")
        if approved:
            why = _problem(f, id_set(job_id, st))
            if why:
                raise HTTPException(400, f"{tc_id} can't be approved: {why}.")
            if not (suite_root(st, job_id) / f.path).exists():
                raise HTTPException(400, f"{tc_id}'s flow file is missing; retry step 6.")
        f.approved_at = (f.approved_at or now()) if approved else None
        s.add(f)
        s.commit()
        s.refresh(f)
        return flow_out(f, None, _case_ids(job_id).get(tc_id), None)


@router.put("/jobs/{job_id}/suite/file")
def save_suite_file(job_id: str, body: dict):
    """Saves a YAML file of the job's draft suite (a flow, its web version or a subflow) edited by hand.

    Refused while the job runs (steps 6-7 write these files) or when the YAML doesn't parse. The old text is kept
    in artifacts/edits/. A job flow's lint result comes back; its approval stays (a person wrote this), and a flow
    that broke a rule is marked blocked (lint) so step 7 won't run it until it's fixed."""
    from datetime import datetime, timezone

    import yaml

    from app.engine.pipeline import pipeline
    from app.engine.steps.s6_write_flows import lint_case_file, save_flow

    job = _get_job(job_id)
    if pipeline.is_running(job_id):
        raise HTTPException(409, "The job is running and may be writing these files. Pause or wait, then save.")
    st = get_settings()
    root = suite_root(st, job_id).resolve()
    rel, text = str(body.get("path") or ""), body.get("text")
    p = (root / rel).resolve()
    if root not in p.parents or not p.is_file() or p.suffix not in (".yaml", ".yml"):
        raise HTTPException(404, "No such YAML file in the suite")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(400, "text must be the file's YAML")
    try:
        list(yaml.safe_load_all(text))
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise HTTPException(400, f"The YAML doesn't parse{f' (line {mark.line + 1})' if mark else ''}: {getattr(e, 'problem', e)}") from e
    old = p.read_text()
    if old == text:
        return {"path": rel, "saved": False, "issues": []}
    keep = st.job_dir(job_id) / "artifacts" / "edits"
    keep.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    (keep / f"{stamp}_{rel.replace('/', '__')}").write_text(old)
    p.write_text(text)
    rel = p.relative_to(root).as_posix()
    issues: list = []
    flows = _flows(job_id)
    f = next((x for x in flows if rel in (x.path, x.web_path)), None)
    priority_note = None
    if f:  # a priority tag changed by hand: the test case follows, then the flow's other file (flow / web version)
        tag, was = priority_tags.tag_of(text), priority_tags.tag_of(old)
        c = next((x for x in flow_cases(job_id, latest_ok=True) if x["tc_id"] == f.tc_id), None)
        if tag and tag != was and c and tag != c["priority"]:
            try:
                if versions.set_priority(job_id, f.tc_id, tag):
                    priority_note = f"{f.tc_id}'s priority is now {tag} in the test plan."
            except versions.VersionError as e:
                priority_note = f"The tag says {tag}, but the test case couldn't follow: {e}"
        priority_tags.sync_job(job_id)
    if f and rel == f.path:
        c = next((x for x in flow_cases(job_id, latest_ok=True) if x["tc_id"] == f.tc_id), None)
        if c:
            issues = lint_case_file(root, rel, c, job.feature_key, id_set(job_id, st))
            errs = lint.errors(issues)
            if errs:
                save_flow(f, state="blocked", blocked_reason="lint", last_error=f"Edited by hand; breaks a rule: {errs[0].message}")
            elif f.state == "blocked" and f.blocked_reason == "lint":
                save_flow(f, state="ready", blocked_reason=None, last_error=None)
            else:
                save_flow(f, last_error=None)
    return {"path": rel, "saved": True, "issues": [i.to_dict() for i in issues], "priority_note": priority_note}
