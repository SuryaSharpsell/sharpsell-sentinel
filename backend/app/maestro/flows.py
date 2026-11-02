"""Flows in the app repo's Maestro suite: file, name, tags, test case IDs, and whether the default suite
(config.yaml: flows globs minus excludeTags) runs it. Web wrappers live in web/."""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import yaml


def _header(path: Path) -> dict:
    """The flow's config section (before the first `---`)."""
    text = path.read_text(errors="replace")
    head = text.split("\n---", 1)[0] if "\n---" in text else ""
    try:
        data = yaml.safe_load(head) if head.strip() else {}
    except yaml.YAMLError:
        data = {}
    return data if isinstance(data, dict) else {}


def suite_config(suite: Path) -> dict:
    try:
        data = yaml.safe_load((suite / "config.yaml").read_text())
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def list_flows(suite: Path) -> list[dict]:
    if not suite.is_dir():
        return []
    cfg = suite_config(suite)
    globs = cfg.get("flows") or ["*"]
    excluded = set(cfg.get("excludeTags") or [])
    out = []
    files = sorted(suite.glob("*.yaml")) + sorted((suite / "web").glob("*.yaml"))
    for f in files:
        if f.name == "config.yaml":
            continue
        rel = f.relative_to(suite).as_posix()
        head = _header(f)
        tags = [str(t) for t in head.get("tags") or []]
        text = f.read_text(errors="replace")
        tc_ids = sorted(set(re.findall(r"TC-[A-Z]+-\d+", text.split("\n---", 1)[0])))
        platform = "web" if rel.startswith("web/") else "mobile"
        in_default = (platform == "mobile" and any(fnmatch.fnmatch(f.stem, g) for g in globs)
                      and not (excluded & set(tags)))
        out.append({
            "file": rel, "stem": f.stem, "name": str(head.get("name") or f.stem), "tags": tags, "tc_ids": tc_ids,
            "platform": platform, "default": in_default,
            "excluded_by": sorted(excluded & set(tags)),
        })
    return out
