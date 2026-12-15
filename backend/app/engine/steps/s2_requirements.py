"""Step 2: PRD (+ Figma text) -> numbered requirements and PRD gaps.

Processes the PRD one chunk of sections at a time, then merges and removes duplicates: the AI only
returns which items are duplicates (MergePlan), and code merges them, so the reply stays small for long PRDs.
Each part's reply is cached by its exact input, so a retry doesn't pay for parts that didn't change.
Answered gaps are kept across retries.
"""
from __future__ import annotations

import asyncio
import json

from sqlmodel import delete, select

from app.agents.claude import ask_json, cache_file
from app.agents.schemas import GapItem, MergePlan, ReqItem, RequirementsOut
from app.db import session
from app.db.models import PrdGap, Requirement, Screen
from app.engine.context import StepContext, StepError, StepResult
from app.events import bus
from app.parsers.prd import chunk_sections, split_sections


PART_MAX_TOKENS = 32000  # a dense PRD part can list 60+ requirements


def merge_input(c: RequirementsOut) -> str:
    reqs = "\n".join(f"R{i} [{r.source_ref}] {r.title}: {r.text[:300]}" for i, r in enumerate(c.requirements, 1))
    gaps = "\n".join(f"G{i} {g.question}" for i, g in enumerate(c.gaps, 1))
    return f"Requirements:\n{reqs}\n\nGaps:\n{gaps or '(none)'}"


def _groups(groups: list[list[int]], n: int) -> list[list[int]]:
    """0-based groups of 2+, each index used once, out-of-range numbers ignored."""
    seen: set[int] = set()
    out = []
    for g in groups:
        idx = [i - 1 for i in dict.fromkeys(g) if 1 <= i <= n and (i - 1) not in seen]
        if len(idx) >= 2:
            seen.update(idx)
            out.append(idx)
    return out


def apply_merge(c: RequirementsOut, plan: MergePlan) -> RequirementsOut:
    """Merges duplicate groups in PRD order: the first item's text is kept, criteria, sources and screens are combined."""
    def merged_req(items: list[ReqItem]) -> ReqItem:
        first = items[0]
        uniq = lambda xs: list(dict.fromkeys(x for x in xs if x))  # noqa: E731
        return ReqItem(
            title=first.title, text=first.text,
            acceptance_criteria=uniq(a for r in items for a in r.acceptance_criteria),
            source_ref=", ".join(uniq(r.source_ref for r in items)),
            screens=uniq(s for r in items for s in r.screens),
        )

    def merged_gap(items: list[GapItem]) -> GapItem:
        order = {"high": 0, "medium": 1, "low": 2}
        sev = min((g.severity for g in items), key=lambda x: order[x])
        return items[0].model_copy(update={"severity": sev})

    def apply(items, groups, merge, drop=frozenset()):
        member = {i: g for g in groups for i in g}
        out = []
        for i, item in enumerate(items):
            if i in drop:
                continue
            g = member.get(i)
            if g is None:
                out.append(item)
            elif i == min(g):  # place the merged item where the group first appears
                out.append(merge([items[j] for j in g]))
        return out

    drop = {i - 1 for i in plan.drop_gaps if 1 <= i <= len(c.gaps)}
    return RequirementsOut(
        requirements=apply(c.requirements, _groups(plan.requirement_groups, len(c.requirements)), merged_req),
        gaps=apply(c.gaps, _groups(plan.gap_groups, len(c.gaps)), merged_gap, drop),
    )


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
    if not prd_path.exists() and ctx.job.source == "testcases":
        with session() as s:
            s.exec(delete(Requirement).where(Requirement.job_id == ctx.job_id))
            s.exec(delete(PrdGap).where(PrdGap.job_id == ctx.job_id))
            s.commit()
        ctx.log("No PRD: the uploaded test cases are the plan, so there are no requirements to extract")
        return StepResult("done", "No PRD: the test cases are the plan")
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
        user = f"{ctx.app_note()}\n\n{screens}\n\n{answers}\n\nPRD part {i} of {total}:\n\n{body}".strip()
        cache = cache_file(raw_dir, "s2_requirements", "plan", user, ctx.job_id)
        reused = " (reused from the last run: this part of the PRD didn't change)" if cache.exists() else ""
        out = ask_json(
            job_id=ctx.job_id, step_key=ctx.step_key, model_kind="plan", prompt="s2_requirements",
            user=user, schema=RequirementsOut, raw_dir=raw_dir, max_tokens=PART_MAX_TOKENS, cache=cache,
        )
        collected.requirements.extend(out.requirements)
        collected.gaps.extend(out.gaps)
        ctx.log(f"Part {i} of {total}: {len(out.requirements)} requirement(s), {len(out.gaps)} gap(s){reused}")

    if total > 1 and (len(collected.requirements) > 1 or len(collected.gaps) > 1):
        ctx.check_cancel()
        ctx.progress("Merging and removing duplicates", total, total)
        plan = ask_json(
            job_id=ctx.job_id, step_key=ctx.step_key, model_kind="plan", prompt="s2_merge",
            user=merge_input(collected), schema=MergePlan, raw_dir=raw_dir, max_tokens=8000,
        )
        before = (len(collected.requirements), len(collected.gaps))
        collected = apply_merge(collected, plan)
        ctx.log(f"Merged duplicates: {before[0]} → {len(collected.requirements)} requirements, "
                f"{before[1]} → {len(collected.gaps)} gaps")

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
