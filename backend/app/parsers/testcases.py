"""Uploaded test cases (XLSX or CSV) -> rows with standard column names."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# Standard columns (the XLSX export uses the same headers, so a downloaded file uploads back cleanly)
STANDARD = [
    "id", "title", "group", "requirement", "priority", "type", "reason", "platforms", "preconditions",
    "steps", "expected", "test_data", "automation_path", "notes",
]

SYNONYMS: dict[str, list[str]] = {
    "id": ["id", "tc id", "test case id", "testcase id", "tc no", "tc #", "case id", "s no", "sl no", "test id"],
    "title": ["title", "test case", "test case title", "testcase", "scenario", "test scenario", "summary", "name", "description", "test case description"],
    "group": ["group", "feature", "feature group", "feature name", "module", "area", "component", "epic", "section", "screen group"],
    "requirement": ["requirement", "req", "req id", "requirement id", "user story", "story", "jira"],
    "priority": ["priority", "severity", "p"],
    "type": ["type", "test type", "category", "automation", "manual/automation"],
    "reason": ["reason", "rationale", "type reason", "disposition reason"],
    "preconditions": ["precondition", "preconditions", "pre condition", "pre-condition", "prerequisite", "prerequisites", "setup"],
    "steps": ["steps", "test steps", "step", "procedure", "actions", "steps to reproduce", "test procedure"],
    "expected": ["expected", "expected result", "expected results", "expected outcome", "expected behaviour", "expected behavior"],
    "test_data": ["test data", "data", "input", "inputs"],
    "platforms": ["platform", "platforms", "device", "os"],
    "automation_path": ["automation path", "path to automation", "automatable when", "to automate"],
    "notes": ["notes", "remarks", "comments", "comment", "actual result", "status"],
}


class TestCaseParseError(Exception):
    pass


@dataclass
class ParsedCases:
    mapping: dict[str, str]  # original header -> standard column ("" = ignored)
    rows: list[dict[str, str]]
    unmapped: list[str] = field(default_factory=list)
    sheet: str | None = None


def _norm(h: str) -> str:
    return re.sub(r"[^a-z0-9#/ ]+", " ", h.lower()).strip()


def guess_mapping(headers: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for h in headers:
        n = re.sub(r"\s+", " ", _norm(h))
        for std, words in SYNONYMS.items():
            if std in used:
                continue
            if n in words:
                mapping[h] = std
                used.add(std)
                break
    # second pass: contains-match for leftovers
    for h in headers:
        if h in mapping:
            continue
        n = _norm(h)
        for std, words in SYNONYMS.items():
            if std not in used and any(len(w) > 3 and w in n for w in words):
                mapping[h] = std
                used.add(std)
                break
    return mapping


def _read_rows(path: Path) -> tuple[list[str], list[list[str]], str | None]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t") if text.strip() else csv.excel
        rows = [list(r) for r in csv.reader(io.StringIO(text), dialect)]
        sheet = None
    elif suffix in (".xlsx", ".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        best = None
        named = [ws for ws in wb.worksheets if ws.title.strip().lower() == "test cases"]  # our own export
        for ws in named or wb.worksheets:
            rows = [["" if v is None else str(v).strip() for v in r] for r in ws.iter_rows(values_only=True)]
            filled = sum(1 for r in rows if sum(1 for v in r if v) >= 2)
            if best is None or filled > best[0]:
                best = (filled, ws.title, rows)
        if best is None:
            raise TestCaseParseError("The workbook has no sheets")
        _, sheet, rows = best
    else:
        raise TestCaseParseError(f"Unsupported test case format {suffix}. Use XLSX or CSV.")

    # header = first row (within the first 10) with at least 2 filled cells
    header_idx = next((i for i, r in enumerate(rows[:10]) if sum(1 for v in r if str(v).strip()) >= 2), None)
    if header_idx is None:
        raise TestCaseParseError("Could not find a header row in the test case file")
    headers = [str(h).strip() or f"Column {i + 1}" for i, h in enumerate(rows[header_idx])]
    body = [r for r in rows[header_idx + 1 :] if any(str(v).strip() for v in r)]
    return headers, body, sheet


def parse_testcases(
    path: Path, ai_mapper: Callable[[list[str], list[list[str]]], dict[str, str]] | None = None
) -> ParsedCases:
    headers, body, sheet = _read_rows(path)
    mapping = guess_mapping(headers)
    if ("title" not in mapping.values() or "steps" not in mapping.values()) and ai_mapper:
        ai = ai_mapper(headers, body[:3])
        for h, std in ai.items():
            if h in headers and std in STANDARD and std not in mapping.values() and h not in mapping:
                mapping[h] = std
    if "title" not in mapping.values() and "steps" not in mapping.values():
        raise TestCaseParseError(
            "Could not find a title or steps column. Rename the headers to match the template "
            f"({', '.join(STANDARD)}) and upload again."
        )
    rows: list[dict[str, str]] = []
    for r in body:
        row = {std: "" for std in STANDARD}
        extra = []
        for i, h in enumerate(headers):
            v = str(r[i]).strip() if i < len(r) else ""
            if not v:
                continue
            std = mapping.get(h)
            if std:
                row[std] = f"{row[std]}\n{v}".strip() if row[std] else v
            else:
                extra.append(f"{h}: {v}")
        if extra:
            row["notes"] = "\n".join([row["notes"], *extra]).strip()
        if row["title"] or row["steps"]:
            rows.append(row)
    unmapped = [h for h in headers if h not in mapping]
    return ParsedCases(mapping={h: mapping.get(h, "") for h in headers}, rows=rows, unmapped=unmapped, sheet=sheet)
