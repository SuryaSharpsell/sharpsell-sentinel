"""Step 3: requirements + screens + gap answers + uploaded cases -> test plan, saved as a new AI version.

Requirements go to the AI a few at a time (prompt s3_plan, which includes rubric.md). Uploaded cases the
batches didn't use go through one more call (s3_uploaded) so none are lost. Code check: every requirement
has at least one case (one fill-in call for any that don't), and every case has a type and reason (schema).

Each AI reply is cached until the plan is saved, so retrying after a failure (e.g. out of API credits) only pays
for the parts that didn't finish. The cache is cleared on success, so Regenerate writes a fresh plan.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil

from sqlmodel import select

from app.agents.claude import ask_json, cache_file
from app.agents.schemas import CaseItem, PlanOut
from app.db import session
from app.db.models import PrdGap, Requirement
from app import versions
from app.engine.context import StepContext, StepError, StepResult
from app.engine.steps.s2_requirements import _screens_context

BATCH = 8  # requirements per AI call; keeps each reply well under max_tokens
MAX_TOKENS = 32000


async def run(ctx: StepContext) -> StepResult:
    return await asyncio.to_thread(_run, ctx)


def _requirements(job_id: str) -> list[Requirement]:
    with session() as s:
        return list(s.exec(select(Requirement).where(Requirement.job_id == job_id).order_by(Requirement.id)).all())


def _answers(job_id: str) -> str:
    with session() as s:
        gaps = s.exec(select(PrdGap).where(PrdGap.job_id == job_id)).all()
    answered = [g for g in gaps if g.status == "answered" and g.answer]
    still_open = [g for g in gaps if g.status == "open"]
    parts = []
    if answered:
        parts.append("Answers from the product manager (part of the PRD):\n" + "\n".join(
            f"- Q: {g.question}\n  A: {g.answer}" for g in answered))
    if still_open:
        parts.append("Questions still open (assume the most likely behaviour and say so in notes):\n" + "\n".join(
            f"- {g.question}" for g in still_open))
    return "\n\n".join(parts)


def _platforms(ctx: StepContext) -> str:
    p = ctx.job_dir / "artifacts" / "builds.json"
    builds = json.loads(p.read_text()) if p.exists() else []
    have = sorted({b["platform"] for b in builds})
    return f"Builds given for: {', '.join(have)}." if have else "No builds given yet; plan for android, ios and web."


def _req_block(reqs: list[Requirement]) -> str:
    return "\n\n".join(
        f"{r.req_id}: {r.title}\n{r.text}\nAcceptance criteria:\n"
        + "\n".join(f"- {c}" for c in json.loads(r.acceptance_criteria_json))
        + f"\nPRD source: {r.source_ref}"
        + (f"\nScreens: {', '.join(json.loads(r.screens_json or '[]'))}" if json.loads(r.screens_json or "[]") else "")
        for r in reqs
    )


def _uploaded_block(cases: list[dict], full: bool = False) -> str:
    lines = []
    for c in cases:
        steps = " > ".join(c["steps"])
        if not full:
            steps = steps[:300]
        line = f"- [{c['tc_id']}] {c['title']}"
        if c["requirement_ids"]:
            line += f" (requirement: {', '.join(c['requirement_ids'])})"
        if c["preconditions"]:
            line += f"\n  Preconditions: {c['preconditions'][:200]}"
        line += f"\n  Steps: {steps}\n  Expected: {c['expected'][:300]}"
        if full and c["notes"]:
            line += f"\n  Notes: {c['notes'][:300]}"
        lines.append(line)
    return "\n".join(lines)


def _cache_dir(ctx: StepContext):
    return ctx.job_dir / "artifacts" / "ai" / "s3_cache"


def _ask(ctx: StepContext, prompt: str, user: str) -> tuple[PlanOut, bool]:
    """Returns (reply, reused from cache)."""
    cache = cache_file(_cache_dir(ctx), prompt, "plan", user, ctx.job_id)
    reused = cache.exists()
    out = ask_json(
        job_id=ctx.job_id, step_key=ctx.step_key, model_kind="plan", prompt=prompt, user=user,
        schema=PlanOut, max_tokens=MAX_TOKENS, raw_dir=ctx.artifacts_dir("ai"), cache=cache,
    )
    return out, reused


def _run(ctx: StepContext) -> StepResult:
    job = ctx.job
    feat = job.feature_key
    reqs = _requirements(ctx.job_id)
    if not reqs:
        raise StepError("There are no requirements to plan from. Retry step 2 first.")
    known = {r.req_id for r in reqs}

    uploaded_v = versions.get_version(ctx.job_id, "uploaded")
    uploaded = [versions.case_to_dict(c) for c in versions.cases(uploaded_v.id)] if uploaded_v else []
    uploaded_ids = {c["tc_id"] for c in uploaded}

    context = "\n\n".join(x for x in [
        f"Feature key: {feat}. App: {job.app}. {_platforms(ctx)}",
        _screens_context(ctx.job_id),
        _answers(ctx.job_id),
        ("Test cases the QA team already wrote:\n" + _uploaded_block(uploaded)) if uploaded else "",
    ] if x)

    batches = [reqs[i : i + BATCH] for i in range(0, len(reqs), BATCH)]
    total = len(batches) + (1 if uploaded else 0)
    collected: list[CaseItem] = []
    dropped: dict[str, str] = {}
    ctx.log(f"Writing test cases for {len(reqs)} requirement(s) in {len(batches)} part(s)"
            + (f", using {len(uploaded)} uploaded case(s)" if uploaded else ""))

    for i, batch in enumerate(batches, start=1):
        ctx.check_cancel()
        ctx.progress(f"Writing cases for {batch[0].req_id} to {batch[-1].req_id}", i - 1, total)
        out, reused = _ask(ctx, "s3_plan", f"{context}\n\nRequirements to cover in this part ({i} of {len(batches)}):\n\n{_req_block(batch)}")
        collected.extend(out.cases)
        dropped.update({d.id: d.reason for d in out.dropped_uploaded if d.id in uploaded_ids})
        ctx.log(f"Part {i} of {len(batches)}: {len(out.cases)} case(s) for {batch[0].req_id} to {batch[-1].req_id}"
                + (" (reused from the last run)" if reused else ""))

    # Uploaded cases no batch used: one more pass so the team's own cases aren't lost
    used = {c.from_uploaded for c in collected if c.from_uploaded}
    leftover = [c for c in uploaded if c["tc_id"] not in used and c["tc_id"] not in dropped]
    if leftover:
        ctx.check_cancel()
        ctx.progress(f"Placing {len(leftover)} uploaded case(s) the plan didn't use yet", total - 1, total)
        req_list = "\n".join(f"- {r.req_id}: {r.title}" for r in reqs)
        out, _ = _ask(ctx, "s3_uploaded", f"Requirements:\n{req_list}\n\nUploaded test cases to place:\n{_uploaded_block(leftover, full=True)}")
        collected.extend(out.cases)
        dropped.update({d.id: d.reason for d in out.dropped_uploaded if d.id in uploaded_ids})
        ctx.log(f"Uploaded cases: {len(out.cases)} added to the plan, {len(out.dropped_uploaded)} dropped as duplicates")
    for uid, why in dropped.items():
        ctx.warn(f"Uploaded case {uid} left out: {why or 'no reason given'}")

    # Code check 1: every requirement has at least one case. One fill-in call, then fail.
    uncovered = _uncovered(collected, reqs)
    if uncovered:
        ctx.check_cancel()
        ctx.warn(f"No case yet for {', '.join(uncovered)}; asking the AI to cover them")
        missing = [r for r in reqs if r.req_id in uncovered]
        out, _ = _ask(ctx, "s3_plan", f"{context}\n\nThese requirements still have no test case. Cover each one:\n\n{_req_block(missing)}")
        collected.extend(out.cases)
        uncovered = _uncovered(collected, reqs)
        if uncovered:
            raise StepError(f"The plan has no test case for {', '.join(uncovered)}. Retry, or answer the PRD gaps for them first.")

    # Build rows: keep real uploaded IDs (e.g. "TC-12"), number the rest TC-<FEAT>-001...
    rows: list[tuple[str, dict, str | None]] = []
    used_ids: list[str] = []
    unknown: set[str] = set()
    for c in collected:
        src = c.from_uploaded if c.from_uploaded in uploaded_ids else None
        if c.from_uploaded and not src:
            ctx.warn(f"“{c.title}” refers to uploaded case {c.from_uploaded}, which doesn't exist; link removed")
        fields = versions.clean_fields(c.model_dump(exclude={"from_uploaded"}))
        unknown.update(r for r in fields["requirement_ids"] if r not in known)
        fields["requirement_ids"] = [r for r in fields["requirement_ids"] if r in known]
        keep = src and re.search(r"[A-Za-z]", src) and not re.fullmatch(r"U-\d+", src) and src not in used_ids
        tc_id = src if keep else versions.next_tc_id(feat, used_ids)
        used_ids.append(tc_id)
        rows.append((tc_id, fields, src))
    if unknown:
        ctx.warn(f"Removed links to requirement IDs that don't exist: {', '.join(sorted(unknown))}")

    n_up = sum(1 for _, _, s in rows if s)
    note = f"AI plan from {len(reqs)} requirements" + (f" and {n_up} uploaded cases" if uploaded else "")
    v = versions.create_version(ctx.job_id, "ai", note, rows)
    shutil.rmtree(_cache_dir(ctx), ignore_errors=True)  # saved: the next run (Regenerate) asks the AI afresh
    (ctx.artifacts_dir() / f"plan_v{v.version_no}.json").write_text(json.dumps(
        {"version": v.version_no, "cases": [{"tc_id": t, **f, "source_tc_id": s} for t, f, s in rows],
         "dropped_uploaded": dropped}, indent=2))

    n_manual = sum(1 for _, f, _ in rows if f["type"] in versions.MANUAL_TYPES)
    by_type = {t: sum(1 for _, f, _ in rows if f["type"] == t) for t in versions.TYPES}
    ctx.log(f"Saved v{v.version_no}: {len(rows)} cases covering all {len(reqs)} requirements · "
            + ", ".join(f"{n} {t}" for t, n in by_type.items() if n), data={"version": v.version_no, "by_type": by_type})
    return StepResult("done", f"v{v.version_no}: {len(rows)} cases · {len(rows) - n_manual} automated · {n_manual} manual")


def _uncovered(cases: list[CaseItem], reqs: list[Requirement]) -> list[str]:
    covered = {r.upper() for c in cases for r in c.requirement_ids}
    return [r.req_id for r in reqs if r.req_id not in covered]
