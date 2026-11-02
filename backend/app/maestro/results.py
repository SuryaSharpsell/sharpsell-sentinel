"""Results of a finished run from <report_dir>/evidence/<flow>/commands.json, the final record of every step
(the same files make_evidence_report.py reads)."""
from __future__ import annotations

import json
from pathlib import Path


def _evaluated(entry: dict) -> tuple[str, dict]:
    cmd = entry.get("metadata", {}).get("evaluatedCommand") or entry.get("command") or {}
    name = next(iter(cmd), "")
    return name, cmd.get(name) or {}


def _describe(entry: dict) -> str:
    name, body = _evaluated(entry)
    label = name.removesuffix("Command")
    for key in ("selector", "condition"):
        if key in body:
            return f"{label} {json.dumps(body[key], ensure_ascii=False)[:160]}"
    if "text" in body:
        return f"{label} “{body['text']}”"
    return label


def parse_flow(test_dir: Path) -> dict:
    commands = json.loads((test_dir / "commands.json").read_text())
    flow_file, flow_name = test_dir.name, test_dir.name
    for c in commands:
        name, body = _evaluated(c)
        if name == "defineVariablesCommand":
            flow_file = (body.get("env") or {}).get("MAESTRO_FILENAME", flow_file)
        if name == "applyConfigurationCommand":
            flow_name = (body.get("config") or {}).get("name") or flow_name
    failed = [c for c in commands if c.get("metadata", {}).get("status") == "FAILED"]
    failing = max(failed, key=lambda c: c["metadata"].get("depth", 0)) if failed else None
    err = (failing or {}).get("metadata", {}).get("error") or {}
    failure_shots = sorted((test_dir / "screenshots").glob("*.png"))
    own_shots = sorted(p for p in test_dir.rglob("*.png") if "screenshots" not in p.parts)
    shot = (failure_shots[-1] if failed and failure_shots else (own_shots[-1] if own_shots else None))
    return {
        "flow_file": flow_file,
        "flow_name": flow_name,
        "status": "failed" if failed else "passed",
        "steps": len(commands),
        "duration_s": sum(c["metadata"].get("duration", 0) for c in commands if c["metadata"].get("depth", 0) == 0) / 1000,
        "failed_step": (f"Step {commands.index(failing) + 1}: {_describe(failing)}" if failing else None),
        "error": (err.get("message", "") if isinstance(err, dict) else str(err)) or None,
        "screenshot_path": str(shot) if shot else None,
        "evidence_dir": str(test_dir),
    }


def parse_run(report_dir: Path) -> list[dict]:
    return [parse_flow(p.parent) for p in sorted((report_dir / "evidence").rglob("commands.json"))]
