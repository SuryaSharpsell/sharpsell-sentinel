"""Test data per environment: the values behind the variables the job's flows use (app/maestro/testdata.py)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlmodel import select

from app.api.jobs import _get_job
from app.config import get_settings
from app.db import session
from app.db.models import Flow
from app.maestro import testdata
from app.maestro.workspace import flow_cases, suite_root

router = APIRouter(prefix="/api")


@router.get("/jobs/{job_id}/testdata")
def get_testdata(job_id: str):
    """Every variable the job's flows need, which flows use it, and its value or list for the job's environment."""
    job = _get_job(job_id)
    st = get_settings()
    root = suite_root(st, job_id)
    with session() as s:
        flows = s.exec(select(Flow).where(Flow.job_id == job_id).order_by(Flow.tc_id)).all()
    used_by: dict[str, list[str]] = {}
    case_of = {p: f.tc_id for f in flows for p in (f.path, f.web_path) if p}
    for f in flows:
        for name in testdata.needs(root, f.path):
            used_by.setdefault(name, []).append(f.tc_id)
    data = testdata.load(job.environment, st)
    names = sorted(set(used_by) | set(data["values"]) | set(data["lists"]), key=lambda n: (-len(used_by.get(n, [])), n))
    cases = {c["tc_id"]: c for c in flow_cases(job_id, latest_ok=True)}
    out = []
    for n in names:
        kind = "list" if n in data["lists"] else "value" if n in data["values"] else "missing"
        per_case = {tc: data["cases"].get(tc, {}).get(n, "") for tc in used_by.get(n, [])}
        last: dict[str, dict] = {}  # the newest value each case was given (a list entry or a made-up number)
        for u in data["used"].get(n, []):
            tc = case_of.get(u.get("flow", ""))
            if tc:
                last[tc] = {"value": u["value"], "run": u.get("run"), "at": u.get("at")}
        shared = kind == "value" or (kind == "list" and len(data["lists"][n]) > 0)
        # a list gives one entry per flow per run: fewer entries than the flows drawing from it = a run will run out
        draw = [tc for tc in used_by.get(n, []) if not per_case.get(tc)]
        short = max(0, len(draw) - len(data["lists"][n])) if kind == "list" else 0
        out.append({"name": n, "used_by": used_by.get(n, []), "kind": kind, "value": data["values"].get(n, ""), "short": short,
                    "draws": len(draw),
                    "list": data["lists"].get(n, []), "used": sum(1 for u in data["used"].get(n, []) if not u.get("fixed")), "cases": per_case, "last": last,
                    "unset": [tc for tc, v in per_case.items() if not v and not shared]})
    involved = {tc for v in out for tc in v["used_by"]}
    # each case's variables, with how its flow uses each one (for asking a person case by case)
    needs_of: dict[str, dict[str, list[str]]] = {}
    for f in flows:
        if f.tc_id in needs_of:
            continue
        hows = testdata.usage(root, f.path)
        needs_of[f.tc_id] = {n: hows.get(n, []) for n in sorted(testdata.needs(root, f.path))}
    return {"env": job.environment, "vars": out,
            "missing": [v["name"] for v in out if v["unset"]],
            # what each case says about its data, to fill its values from
            "case_info": {tc: {"title": cases[tc]["title"], "preconditions": cases[tc]["preconditions"],
                               "test_data": cases[tc]["test_data"], "steps": cases[tc].get("steps") or [],
                               "needs": needs_of.get(tc, {})}
                          for tc in sorted(involved) if tc in cases}}


@router.put("/jobs/{job_id}/testdata")
def put_testdata(job_id: str, body: dict):
    """{values: {NAME: value}, lists: {NAME: [value, ...]}, cases: {TC_ID: {NAME: value}}} for the job's environment
    (replaces what it gives; cases left out of the body are kept)."""
    job = _get_job(job_id)
    values, lists, cases = body.get("values") or {}, body.get("lists") or {}, body.get("cases")
    if cases is not None and not (isinstance(cases, dict) and all(isinstance(v, dict) for v in cases.values())):
        raise HTTPException(400, "cases must be {TC_ID: {NAME: value}}")
    if not isinstance(values, dict) or not isinstance(lists, dict) or not all(isinstance(v, list) for v in lists.values()):
        raise HTTPException(400, "values must be {NAME: value} and lists {NAME: [values]}")
    both = set(values) & set(lists)
    if both:
        raise HTTPException(400, f"{', '.join(sorted(both))}: a variable is either one value or a list, not both")
    bad = [k for k in [*values, *lists, *[n for v in (cases or {}).values() for n in v]] if not testdata.VAR.fullmatch("${" + str(k))]
    if bad:
        raise HTTPException(400, f"Not a variable name (CAPITALS, digits, _): {', '.join(bad)}")
    testdata.save(job.environment, values, lists, cases=cases)
    return get_testdata(job_id)
