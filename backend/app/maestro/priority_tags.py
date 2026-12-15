"""Each flow Test Pilot writes carries its test case's priority as a tag (P0-P3), so the suite can be run by priority
with Maestro alone (`maestro test --include-tags=P0`) and a reader of the YAML sees it.

The test case is the source of truth: when its priority changes, set_tag() rewrites the tag in the flow and its web
version (a plain text edit of the config section, no AI). When someone edits the tag in a flow by hand,
tag_of() reads it back so the case can follow (see api/suite_review.save_suite_file).
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

PRIO = re.compile(r"^P[0-3]$")
_ITEM = re.compile(r"^(\s+)-\s*(.*?)\s*$")


def _bare(v: str) -> str:
    return v.strip().strip("\"'")


def set_tag(text: str, priority: str) -> str:
    """The flow with exactly one priority tag, `priority`, in its config section (above `---`). Unchanged text when
    it already has that tag, has no config section, or `priority` isn't P0-P3."""
    if not PRIO.match(priority or "") or (tag_of(text) == priority and _prio_count(text) == 1):
        return text
    lines = text.split("\n")
    end = next((i for i, l in enumerate(lines) if l.strip() == "---"), None)
    if end is None:
        return text
    head, rest = lines[:end], lines[end:]
    at = next((i for i, l in enumerate(head) if re.match(r"^tags\s*:", l)), None)
    if at is None:
        while head and not head[-1].strip():
            head.pop()
        head += ["tags:", f"  - {priority}"]
    elif m := re.match(r"^tags\s*:\s*\[(.*)\]\s*(#.*)?$", head[at]):  # tags: [a, b]
        items = [x.strip() for x in m.group(1).split(",") if x.strip() and not PRIO.match(_bare(x))]
        head[at] = "tags: [" + ", ".join(items + [priority]) + "]"
    else:  # tags:\n  - a\n  - b
        j, items, indent = at + 1, [], "  "
        while j < len(head) and (_ITEM.match(head[j]) or not head[j].strip() or head[j].lstrip().startswith("#")):
            if m := _ITEM.match(head[j]):
                items.append(j)
                indent = m.group(1)
            j += 1
        drop = {i for i in items if PRIO.match(_bare(re.sub(r"\s+#.*$", "", _ITEM.match(head[i]).group(2))))}
        last = max(items, default=at)
        head = [l for i, l in enumerate(head[: last + 1]) if i not in drop] + [f"{indent}- {priority}"] + head[last + 1:]
    return "\n".join(head + rest)


def _tags(text: str) -> list[str]:
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return []
    head = docs[0] if len(docs) > 1 and isinstance(docs[0], dict) else {}
    return [str(t) for t in head.get("tags") or []]


def _prio_count(text: str) -> int:
    return sum(1 for t in _tags(text) if PRIO.match(t))


def tag_of(text: str) -> str | None:
    """The flow's priority tag, if it has one."""
    return next((t for t in _tags(text) if PRIO.match(t)), None)


def sync_file(path: Path, priority: str) -> bool:
    """Writes `priority` into the flow at `path`. True when the file changed."""
    if not path.is_file():
        return False
    old = path.read_text()
    new = set_tag(old, priority)
    if new == old:
        return False
    path.write_text(new)
    return True


def sync_admin(path: Path, case: dict) -> bool:
    """Writes the case's "Admin: ..." preconditions into the flow as comments (admin_setup.py), so a run knows which
    admin settings to set first."""
    from app.maestro import admin_setup

    return admin_setup.sync_file(path, case.get("preconditions") or "")


def sync_job(job_id: str) -> list[str]:
    """Brings every flow of the job (and its web version) in line with its case's priority in the approved plan (or
    the latest one before approval), and the flow with its case's Admin lines. Returns the files it changed."""
    from sqlmodel import select

    from app.config import get_settings
    from app.db import session
    from app.db.models import Flow
    from app.maestro.workspace import flow_cases, suite_root

    cases = {c["tc_id"]: c for c in flow_cases(job_id, latest_ok=True)}
    root = suite_root(get_settings(), job_id)
    with session() as s:
        flows = list(s.exec(select(Flow).where(Flow.job_id == job_id)).all())
    changed = []
    for f in flows:
        c = cases.get(f.tc_id)
        if c and sync_admin(root / f.path, c):
            changed.append(f.path)
        p = c and c["priority"]
        if not p:
            continue
        for rel in (f.path, f.web_path):
            if rel and sync_file(root / rel, p):
                changed.append(rel)
    return changed
