"""Test case versions: create, copy-on-write edits, coverage and diff.

Every saved state of the plan is a numbered version (build spec, "Test case versions, diff and export"):
v0 = the user's uploaded file, v1 = first AI plan, v2+ = first edit after an approval, a regenerated plan,
or a re-uploaded XLSX. Edits to a version that is not locked (approved, or v0) update it in place.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

from sqlmodel import delete, func, select

from app.db import session
from app.db.models import Requirement, TestCase, TestcaseVersion, now
from app.events import bus

TYPES = ("auto_e2e", "auto_lower", "auto_stubbed", "manual_assisted", "manual_exploratory")
MANUAL_TYPES = ("manual_assisted", "manual_exploratory")
PRIORITIES = ("P0", "P1", "P2", "P3")
PLATFORMS = ("android", "ios", "web")

# Fields a user can edit and the diff compares, in display order.
FIELDS = (
    "title", "group", "requirement_ids", "priority", "type", "reason", "platforms", "preconditions",
    "steps", "expected", "test_data", "fixtures", "automation_path", "notes",
)
LIST_FIELDS = ("requirement_ids", "platforms", "steps")


class VersionError(Exception):
    """A request the version rules don't allow; the message is for the user."""


# ------------------------------------------------------------------ normalising
def norm_priority(v: Any) -> str:
    s = str(v or "").strip().upper()
    if s in PRIORITIES:
        return s
    m = re.fullmatch(r"P?\s*([0-3])", s)
    if m:
        return f"P{m.group(1)}"
    words = {"CRITICAL": "P0", "BLOCKER": "P0", "HIGHEST": "P0", "HIGH": "P1", "MAJOR": "P1",
             "MEDIUM": "P2", "NORMAL": "P2", "LOW": "P3", "MINOR": "P3", "LOWEST": "P3"}
    return words.get(s, "")


def norm_group(v: Any) -> str:
    """ "share flow " / "SHARE FLOW" -> "Share flow": one spelling per feature across jobs."""
    s = re.sub(r"\s+", " ", str(v or "")).strip()[:60]
    return s[:1].upper() + s[1:] if s else ""


def norm_type(v: Any) -> str:
    s = re.sub(r"[\s-]+", "_", str(v or "").strip().lower())
    return s if s in TYPES else ""


def split_list(v: Any) -> list[str]:
    if isinstance(v, list):
        items = v
    else:
        items = re.split(r"[,;\n]+", str(v or ""))
    out: list[str] = []
    for i in items:
        i = str(i).strip()
        if i and i not in out:
            out.append(i)
    return out


def norm_platforms(v: Any) -> list[str]:
    alias = {"android": "android", "ios": "ios", "iphone": "ios", "web": "web", "chrome": "web", "browser": "web"}
    out = []
    for p in split_list(v):
        k = alias.get(p.lower())
        if k and k not in out:
            out.append(k)
    return [p for p in PLATFORMS if p in out]


def split_steps(v: Any) -> list[str]:
    """Steps from a list or a cell ("1. Open\\n2. Tap"), with numbering removed."""
    lines = v if isinstance(v, list) else str(v or "").splitlines()
    out = []
    for line in lines:
        line = re.sub(r"^\s*(?:step\s*)?\d+\s*[.):-]\s*", "", str(line), flags=re.I).strip()
        if line:
            out.append(line)
    return out


def steps_text(steps: list[str]) -> str:
    return "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))


def clean_fields(raw: dict[str, Any]) -> dict[str, Any]:
    """Takes user, AI or spreadsheet values and returns normalised case fields (only keys present in raw)."""
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k not in FIELDS:
            continue
        if k == "requirement_ids":
            out[k] = [r.upper() for r in split_list(v)]
        elif k == "platforms":
            out[k] = norm_platforms(v)
        elif k == "steps":
            out[k] = split_steps(v)
        elif k == "priority":
            out[k] = norm_priority(v)
        elif k == "type":
            out[k] = norm_type(v)
        elif k == "group":
            out[k] = norm_group(v)
        else:
            out[k] = str(v if v is not None else "").strip()
    return out


def case_to_dict(tc: TestCase) -> dict[str, Any]:
    return {
        "id": tc.id, "version_id": tc.version_id, "tc_id": tc.tc_id, "title": tc.title,
        "requirement_ids": json.loads(tc.requirement_ids_json or "[]"), "priority": tc.priority,
        "type": tc.type, "reason": tc.reason, "platforms": json.loads(tc.platforms_json or "[]"),
        "preconditions": tc.preconditions, "steps": json.loads(tc.steps_json or "[]"),
        "expected": tc.expected, "test_data": tc.test_data, "fixtures": tc.fixtures,
        "automation_path": tc.automation_path, "notes": tc.notes, "source_tc_id": tc.source_tc_id,
        "group": tc.feature_group, "origin": tc.origin,
    }


def _apply(tc: TestCase, fields: dict[str, Any]) -> None:
    for k, v in fields.items():
        if k == "requirement_ids":
            tc.requirement_ids_json = json.dumps(v)
        elif k == "platforms":
            tc.platforms_json = json.dumps(v)
        elif k == "steps":
            tc.steps_json = json.dumps(v)
        elif k == "group":
            tc.feature_group = v
        else:
            setattr(tc, k, v)


def make_case(version_id: int, order: int, tc_id: str, fields: dict[str, Any], source_tc_id: str | None = None) -> TestCase:
    tc = TestCase(version_id=version_id, order=order, tc_id=tc_id, title=fields.get("title") or "(untitled)", source_tc_id=source_tc_id)
    _apply(tc, {k: v for k, v in fields.items() if k != "title"})
    return tc


def version_to_dict(v: TestcaseVersion, n_cases: int | None = None, latest_no: int | None = None) -> dict[str, Any]:
    return {
        "id": v.id, "version_no": v.version_no, "label": f"v{v.version_no}", "source": v.source, "note": v.note,
        "created_at": v.created_at.isoformat(), "approved_at": v.approved_at.isoformat() if v.approved_at else None,
        "locked": is_locked(v), "n_cases": n_cases, "is_latest": latest_no is not None and v.version_no == latest_no,
    }


def is_locked(v: TestcaseVersion) -> bool:
    return v.approved_at is not None or v.source == "uploaded"


# ------------------------------------------------------------------ reading
def versions(job_id: str) -> list[TestcaseVersion]:
    with session() as s:
        return list(s.exec(select(TestcaseVersion).where(TestcaseVersion.job_id == job_id).order_by(TestcaseVersion.version_no)).all())


def latest(job_id: str) -> TestcaseVersion | None:
    vs = versions(job_id)
    return vs[-1] if vs else None


def get_version(job_id: str, ref: str | int | None) -> TestcaseVersion | None:
    """ref: a version number, 'latest' / None, 'uploaded' (v0), 'ai' (latest AI version) or 'approved' (latest approved)."""
    vs = versions(job_id)
    if not vs:
        return None
    if ref is None or ref == "" or ref == "latest":
        return vs[-1]
    if ref == "uploaded":
        return next((v for v in vs if v.source == "uploaded"), None)
    if ref == "ai":
        return next((v for v in reversed(vs) if v.source == "ai"), None)
    if ref == "approved":
        return next((v for v in reversed(vs) if v.approved_at), None)
    try:
        n = int(str(ref).lstrip("vV"))
    except ValueError:
        return None
    return next((v for v in vs if v.version_no == n), None)


def cases(version_id: int) -> list[TestCase]:
    with session() as s:
        return list(s.exec(select(TestCase).where(TestCase.version_id == version_id).order_by(TestCase.order, TestCase.id)).all())


def count_cases(version_ids: Iterable[int]) -> dict[int, int]:
    ids = list(version_ids)
    if not ids:
        return {}
    with session() as s:
        rows = s.exec(select(TestCase.version_id, func.count()).where(TestCase.version_id.in_(ids)).group_by(TestCase.version_id)).all()
    return {vid: n for vid, n in rows}


def requirement_ids(job_id: str) -> list[str]:
    with session() as s:
        return [r.req_id for r in s.exec(select(Requirement).where(Requirement.job_id == job_id).order_by(Requirement.id)).all()]


def coverage(job_id: str, case_dicts: list[dict[str, Any]]) -> dict[str, Any]:
    reqs = requirement_ids(job_id)
    by_req: dict[str, list[str]] = {r: [] for r in reqs}
    for c in case_dicts:
        for r in c["requirement_ids"]:
            if r in by_req:
                by_req[r].append(c["tc_id"])
    return {
        "requirements": len(reqs),
        "covered": sum(1 for v in by_req.values() if v),
        "uncovered": [r for r, v in by_req.items() if not v],
        "by_requirement": by_req,
    }


# ------------------------------------------------------------------ writing
def known_groups() -> list[str]:
    """Feature group names used by any job's cases, so the same feature keeps one spelling."""
    with session() as s:
        names = s.exec(select(TestCase.feature_group).where(TestCase.feature_group != "").distinct()).all()
    return sorted({n for n in names if n}, key=str.lower)


def next_version_no(job_id: str) -> int:
    vs = versions(job_id)
    return max([v.version_no for v in vs], default=0) + 1


def create_version(job_id: str, source: str, note: str, rows: list[tuple[str, dict[str, Any], str | None]],
                   version_no: int | None = None) -> TestcaseVersion:
    """rows: (tc_id, fields, source_tc_id). Emits testcases.version_created."""
    with session() as s:
        v = TestcaseVersion(job_id=job_id, version_no=next_version_no(job_id) if version_no is None else version_no,
                            source=source, note=note)
        s.add(v)
        s.commit()
        s.refresh(v)
        for i, (tc_id, fields, src) in enumerate(rows):
            s.add(make_case(v.id, i, tc_id, fields, src))
        s.commit()
    bus.emit(job_id, "testcases.version_created", f"Test plan v{v.version_no} saved ({len(rows)} cases, {source})",
             data={"version": v.version_no, "source": source, "cases": len(rows)})
    return v


def replace_uploaded(job_id: str, rows: list[tuple[str, dict[str, Any], str | None]], note: str) -> TestcaseVersion:
    """v0 = the uploaded file. Re-reading inputs replaces its cases in place."""
    with session() as s:
        v = s.exec(select(TestcaseVersion).where(TestcaseVersion.job_id == job_id, TestcaseVersion.version_no == 0)).first()
        if v is None:
            v = TestcaseVersion(job_id=job_id, version_no=0, source="uploaded", note=note)
        v.note = note
        s.add(v)
        s.commit()
        s.refresh(v)
        s.exec(delete(TestCase).where(TestCase.version_id == v.id))
        for i, (tc_id, fields, src) in enumerate(rows):
            s.add(make_case(v.id, i, tc_id, fields, src))
        s.commit()
    bus.emit(job_id, "testcases.version_created", f"Uploaded test cases saved as v0 ({len(rows)} cases)",
             data={"version": 0, "source": "uploaded", "cases": len(rows)})
    return v


def _editable_latest(job_id: str, why: str) -> tuple[TestcaseVersion, dict[int, int]]:
    """Returns the latest version, copying it into a new 'edited' version first if it is locked.

    The second value maps old case row ids to their copies (empty when nothing was copied).
    """
    v = latest(job_id)
    if v is None:
        raise VersionError("There is no test plan yet")
    if not is_locked(v):
        return v, {}
    old = cases(v.id)
    with session() as s:
        nv = TestcaseVersion(job_id=job_id, version_no=v.version_no + 1, source="edited", note=f"Edited from v{v.version_no}")
        s.add(nv)
        s.commit()
        s.refresh(nv)
        copies = []
        for tc in old:
            d = tc.model_dump(exclude={"id", "version_id"})
            c = TestCase(version_id=nv.id, **d)
            s.add(c)
            copies.append((tc.id, c))
        s.commit()
        id_map = {old_id: c.id for old_id, c in copies}
    bus.emit(job_id, "testcases.version_created", f"v{nv.version_no} started: {why} after v{v.version_no} was locked",
             data={"version": nv.version_no, "source": "edited", "cases": len(old)})
    return nv, id_map


def _case_job(case_id: int) -> tuple[TestCase, TestcaseVersion]:
    with session() as s:
        tc = s.get(TestCase, case_id)
        if not tc:
            raise LookupError("Test case not found")
        v = s.get(TestcaseVersion, tc.version_id)
    return tc, v


def edit_case(case_id: int, raw: dict[str, Any]) -> dict[str, Any]:
    tc, v = _case_job(case_id)
    lv = latest(v.job_id)
    if lv is None or lv.id != v.id:
        raise VersionError(f"Only the latest version (v{lv.version_no if lv else '?'}) can be edited. You are looking at v{v.version_no}.")
    fields = clean_fields(raw)
    if "title" in fields and not fields["title"]:
        raise VersionError("Title can't be empty")
    before = case_to_dict(tc)
    changed = [k for k, val in fields.items() if before.get(k) != val]
    new_tc_id = str(raw.get("tc_id") or "").strip()
    if new_tc_id and new_tc_id != tc.tc_id:
        if any(c.tc_id == new_tc_id for c in cases(v.id)):
            raise VersionError(f"{new_tc_id} is already used in this version")
        changed.append("tc_id")
    if not changed:
        return case_to_dict(tc)
    target_v, id_map = _editable_latest(v.job_id, "edit")
    with session() as s:
        row = s.get(TestCase, id_map.get(tc.id, tc.id))
        _apply(row, {k: fields[k] for k in changed if k != "tc_id"})
        if "tc_id" in changed:
            row.tc_id = new_tc_id
        s.add(row)
        s.commit()
        s.refresh(row)
        out = case_to_dict(row)
    bus.emit(v.job_id, "testcases.edited", f"{out['tc_id']} edited in v{target_v.version_no}: {', '.join(changed)}",
             data={"version": target_v.version_no, "case_id": out["id"], "fields": changed})
    if changed == ["priority"] and v.approved_at and target_v.id != v.id:
        # Priority changes which flows run first, not what a test does: the plan stays approved (the diff shows it)
        with session() as s:
            row = s.get(TestcaseVersion, target_v.id)
            row.approved_at = now()
            row.note = f"Priority of {out['tc_id']} changed from v{v.version_no} ({before['priority']} → {out['priority']}); kept approved"
            s.add(row)
            s.commit()
        bus.emit(v.job_id, "testcases.approved", f"Test plan v{target_v.version_no} kept approved: only {out['tc_id']}'s priority changed",
                 data={"version": target_v.version_no})
    return out


def set_priority(job_id: str, tc_id: str, priority: str) -> dict[str, Any] | None:
    """Sets one case's priority in the latest version (see edit_case: an approved plan stays approved). None when the
    latest version has no such case."""
    if priority not in PRIORITIES:
        raise VersionError(f"Priority must be one of {', '.join(PRIORITIES)}")
    v = latest(job_id)
    tc = next((c for c in cases(v.id) if c.tc_id == tc_id), None) if v else None
    return edit_case(tc.id, {"priority": priority}) if tc else None


def add_case(job_id: str, raw: dict[str, Any], feature_key: str) -> dict[str, Any]:
    fields = clean_fields(raw)
    if not fields.get("title"):
        raise VersionError("Title is required")
    target_v, _ = _editable_latest(job_id, "new case")
    existing = cases(target_v.id)
    tc_id = str(raw.get("tc_id") or "").strip() or next_tc_id(feature_key, all_tc_ids(job_id))
    if any(c.tc_id == tc_id for c in existing):
        raise VersionError(f"{tc_id} is already used in this version")
    with session() as s:
        row = make_case(target_v.id, (max([c.order for c in existing], default=-1) + 1), tc_id, fields)
        s.add(row)
        s.commit()
        s.refresh(row)
        out = case_to_dict(row)
    bus.emit(job_id, "testcases.edited", f"{tc_id} added to v{target_v.version_no}",
             data={"version": target_v.version_no, "case_id": out["id"], "fields": ["added"]})
    return out


def delete_case(case_id: int) -> dict[str, Any]:
    tc, v = _case_job(case_id)
    lv = latest(v.job_id)
    if lv is None or lv.id != v.id:
        raise VersionError("Only cases in the latest version can be deleted")
    target_v, id_map = _editable_latest(v.job_id, "delete")
    with session() as s:
        row = s.get(TestCase, id_map.get(tc.id, tc.id))
        s.delete(row)
        s.commit()
    bus.emit(v.job_id, "testcases.edited", f"{tc.tc_id} deleted from v{target_v.version_no}",
             data={"version": target_v.version_no, "fields": ["deleted"]})
    return {"ok": True, "version": target_v.version_no}


def approve_latest(job_id: str) -> TestcaseVersion:
    v = latest(job_id)
    if v is None:
        raise VersionError("There is no test plan to approve yet")
    if not cases(v.id):
        raise VersionError("The plan has no test cases")
    if v.approved_at is None:
        with session() as s:
            row = s.get(TestcaseVersion, v.id)
            row.approved_at = now()
            s.add(row)
            s.commit()
            s.refresh(row)
            v = row
        bus.emit(job_id, "testcases.approved", f"Test plan v{v.version_no} approved", data={"version": v.version_no})
    return v


def all_tc_ids(job_id: str) -> list[str]:
    """Every ID used in any version, so a new case never takes the ID of a deleted one (the diff matches by ID)."""
    with session() as s:
        return list(s.exec(select(TestCase.tc_id).join(TestcaseVersion, TestCase.version_id == TestcaseVersion.id)
                           .where(TestcaseVersion.job_id == job_id)).all())


def next_tc_id(feature_key: str, used: Iterable[str]) -> str:
    used = set(used)
    nums = [int(m.group(1)) for u in used if (m := re.fullmatch(rf"TC-{re.escape(feature_key)}-(\d+)", u))]
    n = max(nums, default=0) + 1
    while f"TC-{feature_key}-{n:03d}" in used:
        n += 1
    return f"TC-{feature_key}-{n:03d}"


# ------------------------------------------------------------------ diff
def diff(job_id: str, a: TestcaseVersion, b: TestcaseVersion) -> dict[str, Any]:
    """Cases are matched by tc_id; cases left over in `b` are then matched through source_tc_id
    (the uploaded case an AI case came from), so v0 vs an AI version lines up."""
    old = [case_to_dict(c) for c in cases(a.id)]
    new = [case_to_dict(c) for c in cases(b.id)]
    old_by_id = {c["tc_id"]: c for c in old}
    matched_old: set[str] = set()
    pairs: list[tuple[dict | None, dict | None]] = []
    pending_new = []
    for c in new:
        if c["tc_id"] in old_by_id and c["tc_id"] not in matched_old:
            matched_old.add(c["tc_id"])
            pairs.append((old_by_id[c["tc_id"]], c))
        else:
            pending_new.append(c)
    for c in pending_new:
        src = c.get("source_tc_id")
        if src and src in old_by_id and src not in matched_old:
            matched_old.add(src)
            pairs.append((old_by_id[src], c))
        else:
            pairs.append((None, c))
    order = {c["tc_id"]: i for i, c in enumerate(new)}
    pairs.sort(key=lambda p: order.get(p[1]["tc_id"], 0) if p[1] else 0)
    for c in old:  # removed cases go last
        if c["tc_id"] not in matched_old:
            pairs.append((c, None))

    rows = []
    counts = {"added": 0, "removed": 0, "changed": 0, "unchanged": 0}
    for o, n in pairs:
        if o is None:
            group, changed = "added", []
        elif n is None:
            group, changed = "removed", []
        else:
            changed = [f for f in FIELDS if o.get(f) != n.get(f)]
            if o["tc_id"] != n["tc_id"]:
                changed.insert(0, "tc_id")
            group = "changed" if changed else "unchanged"
        counts[group] += 1
        rows.append({"group": group, "tc_id": (n or o)["tc_id"], "old": o, "new": n, "changed_fields": changed})

    cov_a, cov_b = coverage(job_id, old), coverage(job_id, new)
    reqs = requirement_ids(job_id)
    gained = [r for r in reqs if not cov_a["by_requirement"][r] and cov_b["by_requirement"][r]]
    lost = [r for r in reqs if cov_a["by_requirement"][r] and not cov_b["by_requirement"][r]]
    return {
        "from": version_to_dict(a, len(old)), "to": version_to_dict(b, len(new)),
        "summary": counts, "rows": rows,
        "coverage": {
            "gained": gained, "lost": lost,
            "from_uncovered": cov_a["uncovered"], "to_uncovered": cov_b["uncovered"],
            "by_requirement": {r: {"from": cov_a["by_requirement"][r], "to": cov_b["by_requirement"][r]} for r in reqs},
        },
    }


# ------------------------------------------------------------------ spreadsheet rows
# parsers.testcases standard column -> case field
SHEET_FIELDS = {
    "title": "title", "group": "group", "requirement": "requirement_ids", "priority": "priority", "type": "type", "reason": "reason",
    "platforms": "platforms", "preconditions": "preconditions", "steps": "steps", "expected": "expected",
    "test_data": "test_data", "automation_path": "automation_path", "notes": "notes",
}


def rows_from_sheet(sheet_rows: list[dict[str, str]], feature_key: str, base: list[TestCase] | None = None,
                    present: set[str] | None = None, reserved: Iterable[str] = ()) -> tuple[list[tuple[str, dict[str, Any], str | None]], list[str]]:
    """Standard-column rows (parsers.testcases) -> (tc_id, fields, source_tc_id) rows plus warnings.

    `present` = standard columns the sheet has. With `base` (re-uploading an edited export), fields the sheet
    doesn't carry are kept from the case with the same ID, and an invalid priority or type keeps the base value.
    New rows without an ID get the next TC ID that isn't in `reserved` (IDs used in earlier versions).
    """
    present = set(SHEET_FIELDS) if present is None else present
    base_by_id = {c.tc_id: case_to_dict(c) for c in (base or [])}
    out: list[tuple[str, dict[str, Any], str | None]] = []
    warnings: list[str] = []
    used: list[str] = []
    for i, r in enumerate(sheet_rows, start=1):
        fields = clean_fields({f: r.get(col, "") for col, f in SHEET_FIELDS.items() if col in present})
        if not fields.get("title"):
            first = (fields.get("steps") or ["(untitled)"])[0]
            fields["title"] = first[:120]
        tc_id = (r.get("id") or "").strip()
        if re.fullmatch(r"\d+(\.0)?", tc_id):  # bare row numbers from Excel
            tc_id = f"U-{int(float(tc_id)):03d}"
        if tc_id in used:
            warnings.append(f"Row {i}: ID {tc_id} appears twice; the second one got a new ID")
            tc_id = ""
        if not tc_id:
            tc_id = next_tc_id(feature_key, [*used, *base_by_id, *reserved]) if base is not None else f"U-{i:03d}"
        used.append(tc_id)
        prev = base_by_id.get(tc_id)
        src = prev.get("source_tc_id") if prev else None
        if prev:
            for f in FIELDS:
                if f not in fields:
                    fields[f] = prev[f]
        for k in ("priority", "type"):
            raw_val = str(r.get(k, "")).strip()
            if raw_val and not fields.get(k):
                if prev and prev[k]:
                    warnings.append(f"{tc_id}: {k} '{raw_val}' is not valid; kept {prev[k]}")
                    fields[k] = prev[k]
                elif base is not None:
                    warnings.append(f"{tc_id}: {k} '{raw_val}' is not valid; left blank")
        out.append((tc_id, fields, src))
    return out, warnings
