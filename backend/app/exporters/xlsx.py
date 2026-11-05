"""XLSX export, 4 sheets: Test cases, Requirements, Manual list, Changes (filled when exported from a comparison)."""
from __future__ import annotations

import io
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from app.exporters.columns import COLUMNS, cell, row
from app.versions import FIELDS, MANUAL_TYPES, PRIORITIES, TYPES

HEAD_FILL = PatternFill("solid", fgColor="1E293B")
HEAD_FONT = Font(bold=True, color="FFFFFF")
WRAP = Alignment(wrap_text=True, vertical="top")
GROUP_FILL = {
    "added": PatternFill("solid", fgColor="DCFCE7"),
    "removed": PatternFill("solid", fgColor="FEE2E2"),
    "changed": PatternFill("solid", fgColor="FEF3C7"),
}
WIDTHS = {"ID": 14, "Title": 40, "Feature": 18, "Requirement": 16, "Priority": 9, "Type": 18, "Reason": 40, "Platforms": 16,
          "Preconditions": 30, "Steps": 50, "Expected": 40, "Test data": 28, "Automation path": 36, "Notes": 30}
FIELD_LABEL = {f: h for h, f in COLUMNS} | {"tc_id": "ID", "fixtures": "Fixtures"}


def _sheet(ws, headers: list[str], rows: list[list[Any]], widths: dict[str, int] | None = None) -> None:
    ws.append(headers)
    for c in ws[1]:
        c.fill, c.font = HEAD_FILL, HEAD_FONT
    for r in rows:
        ws.append(r)
    for i, h in enumerate(headers, start=1):
        ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(h, 24)
    for r in ws.iter_rows(min_row=2):
        for c in r:
            c.alignment = WRAP
    ws.freeze_panes = "B2"
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"


def to_xlsx(
    cases: list[dict[str, Any]],
    requirements: list[dict[str, Any]],
    version_label: str,
    changes: dict[str, Any] | None = None,
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Test cases"
    _sheet(ws, [h for h, _ in COLUMNS], [row(c) for c in cases], WIDTHS)
    # Dropdowns keep Priority and Type valid when the file is edited in Excel and uploaded back
    if cases:
        n = len(cases) + 1
        for header, values in (("Priority", PRIORITIES), ("Type", TYPES)):
            col = get_column_letter([h for h, _ in COLUMNS].index(header) + 1)
            dv = DataValidation(type="list", formula1='"' + ",".join(values) + '"', allow_blank=True)
            dv.add(f"{col}2:{col}{n + 200}")
            ws.add_data_validation(dv)

    covering: dict[str, list[str]] = {}
    for c in cases:
        for r in c["requirement_ids"]:
            covering.setdefault(r, []).append(c["tc_id"])
    _sheet(
        wb.create_sheet("Requirements"),
        ["Requirement", "Title", "Text", "Acceptance criteria", "PRD source", "Test cases"],
        [[r["req_id"], r["title"], r["text"], "\n".join(f"• {a}" for a in r["acceptance_criteria"]), r["source_ref"],
          ", ".join(covering.get(r["req_id"], [])) or "NOT COVERED"] for r in requirements],
        {"Requirement": 14, "Title": 32, "Text": 50, "Acceptance criteria": 50, "PRD source": 20, "Test cases": 30},
    )

    manual = [c for c in cases if c["type"] in MANUAL_TYPES]
    _sheet(
        wb.create_sheet("Manual list"),
        ["ID", "Title", "Type", "Priority", "Reason", "Steps", "Expected", "Evidence and device", "Automation path"],
        [[c["tc_id"], c["title"], c["type"], c["priority"], c["reason"], cell(c, "steps"), c["expected"], c["notes"],
          c["automation_path"]] for c in manual],
        {"ID": 14, "Title": 36, "Type": 18, "Priority": 9, "Reason": 40, "Steps": 50, "Expected": 40,
         "Evidence and device": 30, "Automation path": 36},
    )

    ch = wb.create_sheet("Changes")
    if changes is None:
        ch.append([f"Exported {version_label} on its own. Export from Compare in Test Pilot to list changes here."])
    else:
        rows: list[list[str]] = []
        groups: list[str] = []
        for d in changes["rows"]:
            if d["group"] == "unchanged":
                continue
            if d["group"] == "changed":
                for f in d["changed_fields"]:
                    o = cell(d["old"], f) if f in FIELDS else d["old"][f]
                    nv = cell(d["new"], f) if f in FIELDS else d["new"][f]
                    rows.append([d["group"], d["tc_id"], FIELD_LABEL.get(f, f), o, nv])
                    groups.append(d["group"])
            else:
                c = d["new"] or d["old"]
                rows.append([d["group"], d["tc_id"], "", "" if d["group"] == "added" else c["title"],
                             c["title"] if d["group"] == "added" else ""])
                groups.append(d["group"])
        s = changes["summary"]
        title = (f"{changes['from']['label']} → {changes['to']['label']}: {s['added']} added · {s['removed']} removed · "
                 f"{s['changed']} changed · {s['unchanged']} unchanged")
        _sheet(ch, ["Change", "ID", "Field", "Old value", "New value"], rows,
               {"Change": 10, "ID": 14, "Field": 16, "Old value": 60, "New value": 60})
        for r, g in zip(ch.iter_rows(min_row=2, max_col=1), groups):
            r[0].fill = GROUP_FILL[g]
        ch.insert_rows(1)
        ch["A1"] = title
        ch["A1"].font = Font(bold=True)
        ch.freeze_panes = "B3"
        if rows:
            ch.auto_filter.ref = f"A2:E{len(rows) + 2}"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
