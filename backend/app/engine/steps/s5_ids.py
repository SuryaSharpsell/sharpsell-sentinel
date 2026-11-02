"""Step 5: which semantics IDs each automated case needs, and which the app code already has.

Code search (app/maestro/semantics.py) finds the IDs in the feature folder; the AI (prompt s5_ids) lists the
elements each approved auto_e2e case touches and picks an existing ID or proposes one. Code then checks every
ID against the app code (the AI's own `existing` flag is not trusted), saves the ID contract (id_contract
table, artifacts/ids/id_contract.json) and writes the missing ones as a patch to the IDs file
(artifacts/ids/proposed_ids.patch) for the app team. The app repo is never changed.
Done when every automated case has its elements listed; missing IDs are flagged, not a failure.
"""
from __future__ import annotations

import asyncio
import json
import shutil

from sqlmodel import delete

from app.agents.claude import ask_json, cache_file
from app.agents.schemas import IdsOut
from app.db import session
from app.db.models import IdContract
from app.engine.context import StepContext, StepError, StepResult
from app.engine.steps.s2_requirements import _screens_context
from app.maestro import semantics
from app.maestro.workspace import flow_cases

BATCH = 10
MAX_TOKENS = 16000


async def run(ctx: StepContext) -> StepResult:
    return await asyncio.to_thread(_run, ctx)


def code_folder(ctx: StepContext) -> str:
    return (ctx.job.code_path if ctx.job.code_path is not None else ctx.settings.flows_code_path).strip().strip("/")


def _case_block(c: dict) -> str:
    return (f"{c['tc_id']}: {c['title']}\nPlatforms: {', '.join(c['platforms'])}\n"
            + (f"Preconditions: {c['preconditions']}\n" if c["preconditions"] else "")
            + "Steps:\n" + "\n".join(f"- {s}" for s in c["steps"]) + f"\nExpected: {c['expected']}"
            + (f"\nTest data: {c['test_data']}" if c["test_data"] else ""))


def _ids_block(ids: list[semantics.SemanticsId]) -> str:
    lines = []
    for i in ids:
        ref = i.constant or "literal Semantics(identifier:)"
        lines.append(f"- {i.id}  ({ref}{', pattern' if i.pattern else ''}{', not used by any widget' if not i.used else ''})"
                     + (f": {i.doc}" if i.doc else ""))
    return "\n".join(lines)


def _run(ctx: StepContext) -> StepResult:
    repo = ctx.settings.app_repo_path
    if not repo.is_dir():
        raise StepError(f"App repo not found at {repo}. Fix app_repo_path in config.toml, then Retry.")
    cases = flow_cases(ctx.job_id)
    if not cases:
        return StepResult("done", "No approved auto_e2e cases, so no flows to write")

    folder = code_folder(ctx)
    files, ids = semantics.scan(repo, folder)
    where = folder or "the whole app repo"
    if not ids:
        ctx.warn(f"No semantics IDs found in {where}. Every element will be proposed as new. "
                 "Set the feature's code folder ([flows] code_path in config.toml) if this is wrong.")
    else:
        ctx.log(f"Found {len(ids)} semantics IDs in {where} ({', '.join(f.path.rsplit('/', 1)[-1] for f in files) or 'literals only'})"
                + (f"; {sum(not i.used for i in ids)} are defined but not used by any widget" if any(not i.used for i in ids) else ""))

    context = "\n\n".join(x for x in [
        f"Feature: {ctx.job.name} (key {ctx.job.feature_key}).",
        _screens_context(ctx.job_id),
        "Semantics IDs in the app code:\n" + (_ids_block(ids) or "(none)"),
    ] if x)
    cache_dir = ctx.artifacts_dir("ai", "s5_cache")
    found: dict[str, list] = {}
    batches = [cases[i : i + BATCH] for i in range(0, len(cases), BATCH)]
    for n, batch in enumerate(batches, start=1):
        ctx.check_cancel()
        ctx.progress(f"Listing elements for {batch[0]['tc_id']} to {batch[-1]['tc_id']}", n - 1, len(batches))
        user = f"{context}\n\nTest cases ({n} of {len(batches)}):\n\n" + "\n\n".join(_case_block(c) for c in batch)
        out = ask_json(job_id=ctx.job_id, step_key=ctx.step_key, model_kind="write", prompt="s5_ids", user=user,
                       schema=IdsOut, max_tokens=MAX_TOKENS, raw_dir=ctx.artifacts_dir("ai"),
                       cache=cache_file(cache_dir, "s5_ids", "write", user, ctx.job_id))
        for ce in out.cases:
            if ce.tc_id in {c["tc_id"] for c in batch} and ce.elements:
                found[ce.tc_id] = ce.elements
    missing_cases = [c["tc_id"] for c in cases if c["tc_id"] not in found]
    if missing_cases:
        raise StepError(f"The AI listed no elements for {', '.join(missing_cases[:10])}. Retry this step.")

    # One contract row per semantics ID, with the cases that need it and where it is in the code
    rows: dict[str, dict] = {}
    for c in cases:
        for e in found[c["tc_id"]]:
            r = rows.setdefault(e.semantics_id, {"screen": e.screen, "element": e.element, "tc_ids": []})
            if c["tc_id"] not in r["tc_ids"]:
                r["tc_ids"].append(c["tc_id"])
    prefix = files[0].prefix if files else ""
    contract = []
    for sid, r in rows.items():
        hit = semantics.find(ids, sid)
        contract.append(IdContract(
            job_id=ctx.job_id, screen=r["screen"], element=r["element"], semantics_id=sid,
            exists_in_code=hit is not None, used_in_code=bool(hit and hit.used),
            code_path=f"{hit.file}:{hit.line}" if hit else None, tc_ids_json=json.dumps(r["tc_ids"]),
            proposed_constant=None if hit else semantics.constant_name(sid, prefix),
        ))
    with session() as s:
        s.exec(delete(IdContract).where(IdContract.job_id == ctx.job_id))
        s.add_all(contract)
        s.commit()

    missing = [r for r in contract if not r.exists_in_code]
    unused = [r for r in contract if r.exists_in_code and not r.used_in_code]
    art = ctx.artifacts_dir("ids")
    (art / "id_contract.json").write_text(json.dumps([{
        "semantics_id": r.semantics_id, "screen": r.screen, "element": r.element, "exists_in_code": r.exists_in_code,
        "used_in_code": r.used_in_code, "code_path": r.code_path, "test_cases": json.loads(r.tc_ids_json),
    } for r in contract], indent=2))
    patch_path = art / "proposed_ids.patch"
    if missing:
        new_file = f"{folder}/utils/{ctx.job.feature_key.lower()}_semantics_ids.dart" if folder else None
        patch = semantics.proposed_patch(repo, files[0] if files else None, [
            {"semantics_id": r.semantics_id, "screen": r.screen, "element": r.element, "constant": r.proposed_constant}
            for r in missing], new_file)
        patch_path.write_text(patch)
        ctx.warn(f"{len(missing)} element ID(s) are not in the app yet: "
                 + ", ".join(r.semantics_id for r in missing[:8]) + ("…" if len(missing) > 8 else "")
                 + ". Flows that need them will be blocked until the app adds them; proposed_ids.patch has the constants "
                 "(each still needs a Semantics widget where the element is drawn).", data={"artifact": "ids/proposed_ids.patch"})
    else:
        patch_path.unlink(missing_ok=True)
    if unused:
        ctx.warn(f"{len(unused)} ID(s) are defined but no widget uses them, so Maestro can't find them: "
                 + ", ".join(r.semantics_id for r in unused[:8]))
    shutil.rmtree(cache_dir, ignore_errors=True)
    needs = {t for r in missing for t in json.loads(r.tc_ids_json)}
    ctx.log(f"ID contract: {len(contract)} elements for {len(cases)} cases · {len(contract) - len(missing)} in the app · "
            f"{len(missing)} missing ({len(needs)} case(s) need one)", data={"elements": len(contract), "missing": len(missing)})
    return StepResult("done", f"{len(contract)} elements · {len(missing)} missing ID{'s' if len(missing) != 1 else ''}"
                      + (" · patch ready" if missing else ""))
