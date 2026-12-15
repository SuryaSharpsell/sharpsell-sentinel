"""Test Pilot's draft suite for steps 6-8: data/jobs/<job>/suite/ is a copy of the app repo's Maestro suite
(config.yaml, subflows/, make_evidence_report.py, the existing flows) with the job's own flows in
<suite>/<feature-slug>/, so `runFlow: ../subflows/login.yaml` works exactly as it will in the app repo.
The app repo is only read; step 9 commits the passed flows to the branch testpilot/<feature-slug>.

The AI's file tools are confined here: it may read anything in the draft suite and write only .yaml files in
the feature folder.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from app import versions
from app.agents.claude import Tool, ToolError
from app.config import Settings
from app.maestro import lint

SKIP = shutil.ignore_patterns("reports", "__pycache__", "*.html", "*.zip", ".DS_Store", "evidence*")
RESERVED = {"web", "subflows", "tools", "reports", "scripts"}  # the suite's own folders
AUTOMATED_FLOW_TYPES = ("auto_e2e",)  # cases that get a Maestro flow (auto_lower is unit/widget tests)
PRIORITY_ORDER = {p: i for i, p in enumerate(versions.PRIORITIES)}


def feature_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "feature"


def group_slug(case: dict, job_name: str) -> str:
    """The case's folder in the suite: its feature group, else the job's name. Never one of the suite's own folders."""
    slug = feature_slug(case.get("group") or job_name)
    return f"{slug}-flows" if slug in RESERVED else slug


def suite_root(settings: Settings, job_id: str) -> Path:
    return settings.job_dir(job_id) / "suite"


def sync_suite(settings: Settings, job_id: str, slugs: set[str] | str) -> Path:
    """Refresh the copy from the app repo, keeping the job's own (group) folders."""
    slugs = {slugs} if isinstance(slugs, str) else slugs
    src, dst = settings.suite_source, suite_root(settings, job_id)
    if not src.is_dir():
        raise FileNotFoundError(f"Maestro suite not found at {src}")
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.name in slugs or item.name in ("reports", "__pycache__") or item.name.startswith("."):
            continue
        target = dst / item.name
        if item.is_dir():
            shutil.copytree(item, target, ignore=SKIP, dirs_exist_ok=True)
        elif item.is_file():
            shutil.copy2(item, target)
    for slug in slugs:
        (dst / slug / "subflows").mkdir(parents=True, exist_ok=True)
    return dst


def flow_file(slug: str, tc_id: str) -> str:
    return f"{slug}/{re.sub(r'[^a-z0-9]+', '_', tc_id.lower()).strip('_')}.yaml"


def panel_url(web_url: str) -> str:
    """The admin panel's start URL with its test switch. The switch goes after `#`: the panel uses path URLs and its
    router rejects one with a query (`/splash?e2e=1` is its invalid-path page), but never sees the fragment."""
    return web_url.strip().split("#")[0] + "#e2e=1"


def web_wrapper(flow_rel: str, case: dict, web_url: str, panel: bool = False) -> tuple[str, str]:
    """(path, text) of the web version: sets url: and APP_ID to the site and runs the mobile flow, like the
    suite's own web/ wrappers. The URL keeps ?e2e=1 and `r=app/#/splash` (see the suite README).
    `panel`: the admin panel instead, which opens at panel_url()."""
    slug, name = flow_rel.split("/", 1)
    base = web_url.split("#")[0]
    if "e2e=1" not in base:
        base += ("&" if "?" in base else "?") + "e2e=1"
    if "r=app/" not in base:
        base += "&r=app/"
    expr = f"${{(WEB_URL || '{base}') + '#/splash'}}"
    keep = "?e2e=1"
    if panel:
        expr, keep = f"${{WEB_URL || '{panel_url(web_url)}'}}", "#e2e=1"
    text = (f"# Web version of ../{name}, written by Test Pilot. WEB_URL overrides the site; keep {keep}.\n"
            f"url: {expr}\nname: \"{case['tc_id']}: {case['title'][:90].replace(chr(34), chr(39))} (Web)\"\n"
            f"tags:\n" + "".join(f"  - {t}\n" for t in ["web", case['tc_id'], *([case['priority']] if case.get('priority') else [])]) +
            f"env:\n  APP_ID: {expr}\n---\n- runFlow: ../{name}\n")
    return f"{slug}/web/{name}", text


# ---------------------------------------------------------------- case selection


def flow_cases(job_id: str, latest_ok: bool = False) -> list[dict]:
    """Approved cases that get a Maestro flow, best priority first. `latest_ok`: before approval, use the latest
    version (the Flows tab lets the user pick cases while reviewing the plan)."""
    v = versions.get_version(job_id, "approved") or (versions.get_version(job_id, "latest") if latest_ok else None)
    if v is None:
        return []
    cases = [versions.case_to_dict(c) for c in versions.cases(v.id) if c.type in AUTOMATED_FLOW_TYPES]
    return sorted(cases, key=lambda c: (PRIORITY_ORDER.get(c["priority"], 9), c["tc_id"]))


def selection_file(settings: Settings, job_id: str) -> Path:
    return settings.job_dir(job_id) / "artifacts" / "flow_selection.json"


def selected_tc_ids(settings: Settings, job_id: str, latest_ok: bool = False) -> list[str]:
    cases = flow_cases(job_id, latest_ok)
    p = selection_file(settings, job_id)
    if p.exists():
        chosen = set(json.loads(p.read_text()).get("tc_ids", []))
        return [c["tc_id"] for c in cases if c["tc_id"] in chosen]
    pick = [c for c in cases if c["priority"] in settings.flows_priorities] or cases
    return [c["tc_id"] for c in (pick[: settings.flows_max_cases] if settings.flows_max_cases > 0 else pick)]


def save_selection(settings: Settings, job_id: str, tc_ids: list[str]) -> list[str]:
    known = {c["tc_id"] for c in flow_cases(job_id, latest_ok=True)}
    keep = [t for t in tc_ids if t in known]
    p = selection_file(settings, job_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"tc_ids": keep}, indent=2))
    return keep


# ---------------------------------------------------------------- AI file tools


def _safe(root: Path, rel: str) -> Path:
    p = (root / rel).resolve()
    if not p.is_relative_to(root.resolve()):
        raise ToolError(f"{rel} is outside the suite folder")
    return p


def file_tools(root: Path, slug: str, maestro: str | None, case: dict | None, feature_key: str,
               writable: set[str] | None = None, written: list[str] | None = None, known_ids=None) -> list[Tool]:
    """list_files, read_file, write_file (only <slug>/**/*.yaml, or just `writable`), lint_flow."""

    def list_files(a: dict) -> str:
        d = _safe(root, a.get("path") or ".")
        if not d.is_dir():
            raise ToolError(f"{a.get('path')} is not a folder")
        items = sorted(p for p in d.rglob("*") if p.is_file() and p.suffix in (".yaml", ".yml", ".md")
                       and "web" not in p.relative_to(root).parts[:1])
        return "\n".join(p.relative_to(root).as_posix() for p in items[:300]) or "(empty)"

    def read_file(a: dict) -> str:
        p = _safe(root, a["path"])
        if not p.is_file():
            raise ToolError(f"No file {a['path']}")
        return p.read_text(errors="replace")[:30000]

    def write_file(a: dict) -> str:
        rel = a["path"].strip().lstrip("./")
        p = _safe(root, rel)
        if not rel.startswith(f"{slug}/") or p.suffix not in (".yaml", ".yml"):
            raise ToolError(f"You may only write .yaml files inside {slug}/ (your flow, or new subflows in {slug}/subflows/)")
        if writable is not None and rel not in writable and not rel.startswith(f"{slug}/subflows/"):
            raise ToolError(f"Write only {', '.join(sorted(writable))} or a subflow in {slug}/subflows/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(a["content"].rstrip() + "\n")
        if written is not None and rel not in written:
            written.append(rel)
        return f"Wrote {rel} ({len(a['content'])} chars). Run lint_flow on it."

    def lint_flow(a: dict) -> str:
        rel = a["path"].strip().lstrip("./")
        p = _safe(root, rel)
        if not p.is_file():
            raise ToolError(f"No file {rel}")
        is_sub = "/subflows/" in rel or case is None
        issues = lint.lint_file(p, maestro=maestro, subflow=is_sub, known_ids=known_ids,
                                **({} if is_sub else {"tc_id": case["tc_id"], "feature_key": feature_key,
                                                      "requirement_ids": case["requirement_ids"],
                                                      "case_steps": case.get("steps") or []}))
        errs = lint.errors(issues)
        return ("PASS" if not errs else f"FAIL: {len(errs)} error(s)") + "\n" + lint.format_issues(issues)

    path = {"path": {"type": "string", "description": "Path relative to the suite folder"}}
    return [
        Tool("list_files", "List the suite's flow and subflow files under a folder (default: the whole suite).",
             {"path": {"type": "string", "description": "Folder relative to the suite, e.g. subflows"}}, list_files,
             optional=("path",)),
        Tool("read_file", "Read a flow, subflow, config.yaml or README.md from the suite.", path, read_file),
        Tool("write_file", f"Create or replace a YAML file inside {slug}/ (your flow, or a new subflow in {slug}/subflows/).",
             {**path, "content": {"type": "string", "description": "The whole file"}}, write_file),
        Tool("lint_flow", "Check a file against the flow conventions and Maestro's syntax check. Fix every error.", path, lint_flow),
    ]


# ---------------------------------------------------------------- failure context for fixes


def compact_hierarchy(path: Path, limit: int = 250) -> str:
    """The visible elements from a Maestro screen-hierarchy JSON: one line per element with id / text / bounds."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return ""
    out: list[str] = []

    def walk(node, depth=0):
        if len(out) >= limit or not isinstance(node, dict):
            return
        a = node.get("attributes") or {}
        rid = a.get("resource-id") or a.get("identifier") or ""
        txt = (a.get("text") or a.get("accessibilityText") or a.get("hintText") or "").strip()
        if rid.startswith("flt-semantic-node"):
            rid = ""
        if rid or txt:
            bits = []
            if rid:
                bits.append(f"id={rid}")
            if txt:
                bits.append(f"text={txt[:80]!r}")
            if str(a.get("enabled")).lower() == "false":
                bits.append("disabled")
            bits += [k for k in ("checked", "selected", "focused") if str(a.get(k)).lower() == "true"]
            if a.get("bounds"):
                bits.append(a["bounds"])
            out.append("  " * min(depth, 8) + " ".join(bits))
        for ch in node.get("children") or []:
            walk(ch, depth + 1)

    walk(data)
    return "\n".join(out)
