"""Step 2: PRD (+ Figma text) -> numbered requirements and PRD gaps.

Processes the PRD one chunk of sections at a time, then merges and removes duplicates.
Answered gaps are kept across retries.
"""
from __future__ import annotations

import asyncio
import json

from sqlmodel import delete, select

from app.agents.claude import ask_json
from app.agents.schemas import RequirementsOut
from app.db import session
from app.db.models import PrdGap, Requirement, Screen
from app.engine.context import StepContext, StepError, StepResult
from app.events import bus
from app.parsers.prd import chunk_sections, split_sections


async def run(ctx: StepContext) -> StepResult:
    return await asyncio.to_thread(_run, ctx)


def _screens_context(job_id: str) -> str:
    with session() as s:
        screens = s.exec(select(Screen).where(Screen.job_id == job_id)).all()
    if not screens:
        return "Figma frames: none given."
    lines = ["Figma frames (name: some visible text):"]
    for sc in screens:
        texts = json.loads(sc.text_json or "[]")[:15]
        shown = " | ".join(t.replace("\n", " ")[:60] for t in texts)
        lines.append(f"- {sc.name}: {shown}" if shown else f"- {sc.name}")
    return "\n".join(lines)


def _answered_gaps_context(job_id: str) -> tuple[str, set[str]]:
    with session() as s:
        gaps = s.exec(select(PrdGap).where(PrdGap.job_id == job_id, PrdGap.status == "answered")).all()
    if not gaps:
        return "", set()
    text = "Answers the product manager already gave (treat as part of the PRD):\n" + "\n".join(
        f"- Q: {g.question}\n  A: {g.answer}" for g in gaps
    )
    return text, {g.question.strip().lower() for g in gaps}


def _run(ctx: StepContext) -> StepResult:
    prd_path = ctx.job_dir / "artifacts" / "prd.md"
    if not prd_path.exists():
        raise StepError("PRD text not found. Retry step 1 first.")
    sections = split_sections(prd_path.read_text())
    chunks = chunk_sections(sections)
    if not chunks:
        raise StepError("The PRD has no readable sections")

    screens = _screens_context(ctx.job_id)
    answers, answered_qs = _answered_gaps_context(ctx.job_id)
    raw_dir = ctx.artifacts_dir("ai")

    collected = RequirementsOut(requirements=[], gaps=[])
    total = len(chunks)
    ctx.log(f"Reading the PRD in {total} part(s)")
    for i, chunk in enumerate(chunks, start=1):
        ctx.check_cancel()
        ctx.progress(f"Reading PRD part {i} of {total}", i - 1, total)
        body = "\n\n".join(f"[Section reference: {sec.ref}]\n{sec.text}" for sec in chunk)
        user = f"{screens}\n\n{answers}\n\nPRD part {i} of {total}:\n\n{body}".strip()
        out = ask_json(
            job_id=ctx.job_id, step_key=ctx.step_key, model_kind="plan", prompt="s2_requirements",
            user=user, schema=RequirementsOut, raw_dir=raw_dir,
        )
        collected.requirements.extend(out.requirements)
        collected.gaps.extend(out.gaps)
        ctx.log(f"Part {i} of {total}: {len(out.requirements)} requirement(s), {len(out.gaps)} gap(s)")

    if total > 1 and (collected.requirements or collected.gaps):
        ctx.check_cancel()
        ctx.progress("Merging and removing duplicates", total, total)
        collected = ask_json(
            job_id=ctx.job_id, step_key=ctx.step_key, model_kind="plan", prompt="s2_merge",
            user=collected.model_dump_json(indent=1), schema=RequirementsOut, raw_dir=raw_dir,
        )

    if not collected.requirements:
        raise StepError("No testable requirements were found in the PRD. Check that the right file was uploaded.")

    feat = ctx.job.feature_key
    new_gaps = [g for g in collected.gaps if g.question.strip().lower() not in answered_qs]
    with session() as s:
        s.exec(delete(Requirement).where(Requirement.job_id == ctx.job_id))
        s.exec(delete(PrdGap).where(PrdGap.job_id == ctx.job_id, PrdGap.status != "answered"))
        for n, r in enumerate(collected.requirements, start=1):
            s.add(Requirement(
                job_id=ctx.job_id, req_id=f"REQ-{feat}-{n:02d}", title=r.title, text=r.text,
                acceptance_criteria_json=json.dumps(r.acceptance_criteria), source_ref=r.source_ref,
                screens_json=json.dumps(r.screens),
            ))
        for g in new_gaps:
            s.add(PrdGap(job_id=ctx.job_id, question=g.question, why=g.why, severity=g.severity, source_ref=g.source_ref))
        s.commit()

    n_req = len(collected.requirements)
    high = sum(1 for g in new_gaps if g.severity == "high")
    bus.emit(ctx.job_id, "requirements.updated", f"{n_req} requirements saved", step=ctx.step_key, data={"count": n_req})
    bus.emit(ctx.job_id, "gaps.updated", f"{len(new_gaps)} PRD gaps", step=ctx.step_key, data={"count": len(new_gaps), "high": high})
    ctx.log(f"Saved {n_req} requirements (REQ-{feat}-01 to REQ-{feat}-{n_req:02d}) and {len(new_gaps)} PRD gap(s)")
    gap_txt = f"{len(new_gaps)} PRD gap{'s' if len(new_gaps) != 1 else ''}" + (f" ({high} high)" if high else "")
    return StepResult("done", f"{n_req} requirements · {gap_txt}")
