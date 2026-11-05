"""Test case sheet columns, shared by the XLSX and CSV exporters.

The build spec's fixed order, with Feature (the case's group) after the title. Automation path and Notes come last so a downloaded file
uploads back as a new version without losing them. Headers match parsers.testcases synonyms.
"""
from __future__ import annotations

from typing import Any

from app.versions import steps_text

COLUMNS: list[tuple[str, str]] = [
    ("ID", "tc_id"), ("Title", "title"), ("Feature", "group"), ("Requirement", "requirement_ids"), ("Priority", "priority"),
    ("Type", "type"), ("Reason", "reason"), ("Platforms", "platforms"), ("Preconditions", "preconditions"),
    ("Steps", "steps"), ("Expected", "expected"), ("Test data", "test_data"),
    ("Automation path", "automation_path"), ("Notes", "notes"),
]


def cell(case: dict[str, Any], field: str) -> str:
    v = case.get(field)
    if field == "steps":
        return steps_text(v or [])
    if isinstance(v, list):
        return ", ".join(v)
    return "" if v is None else str(v)


def row(case: dict[str, Any]) -> list[str]:
    return [cell(case, f) for _, f in COLUMNS]
