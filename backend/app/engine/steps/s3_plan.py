"""Step 3: requirements + screens + gap answers + uploaded cases -> test plan, saved as a new AI version.

Requirements go to the AI a few at a time (prompt s3_plan, which includes rubric.md). Uploaded cases the
batches didn't use go through one more call (s3_uploaded) so none are lost. Code check: every requirement
has at least one case (one fill-in call for any that don't), and every case has a type and reason (schema).

With a local model, a review pass (prompt s3_classify) follows: small models copy one type and reason onto every
case, so the model only answers yes/no questions per case and code applies the rubric order to them, adds the
once-per-release manual check for each outside system (rule 2) and exploratory sessions for open questions (rule 6).
Platforms are cut to the ones that have a build.

A job started from test cases (job.source "testcases") keeps the team's cases as the plan instead: s3_cases
prepares each one (type, reason, group, platforms) without changing what it tests, then s3_missing compares
the plan with the Figma screens (and the PRD's requirements, when there is a PRD) and suggests the cases it
misses, marked "suggested" for the reviewer.

Every case gets a feature group (its folder in the shared Maestro suite); names already used in any job are
offered so the same feature keeps one spelling.

Each AI reply is cached until the plan is saved, so retrying after a failure (e.g. out of API credits) only pays
for the parts that didn't finish. The cache is cleared on success, so Regenerate writes a fresh plan.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil

from sqlmodel import select

from app.agents.claude import ask_json, cache_file, route
from app.agents.schemas import CaseItem, ClassifyOut, PlanOut
from app.db import session
from app.db.models import PrdGap, Requirement
from app import versions
from app.engine.context import StepContext, StepError, StepResult
from app.engine.steps.s2_requirements import _screens_context
from app.maestro import admin_setup

BATCH = 8  # requirements per AI call; keeps each reply well under max_tokens
MAX_TOKENS = 32000
REVIEW_BATCH = 8  # cases per review call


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


def _built(ctx: StepContext) -> list[str]:
    p = ctx.job_dir / "artifacts" / "builds.json"
    builds = json.loads(p.read_text()) if p.exists() else []
    return sorted({b["platform"] for b in builds})


def _platforms(ctx: StepContext) -> str:
    have = _built(ctx)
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
        if c.get("group"):
            line += f"\n  Feature: {c['group']}"
        if full and c.get("priority"):
            line += f"\n  Priority: {c['priority']}"
        if c["preconditions"]:
            line += f"\n  Preconditions: {c['preconditions'][:600 if full else 200]}"
        line += f"\n  Steps: {steps}\n  Expected: {c['expected'][:300]}"
        if full and c["notes"]:
            line += f"\n  Notes: {c['notes'][:300]}"
        lines.append(line)
    return "\n".join(lines)


def _cache_dir(ctx: StepContext):
    return ctx.job_dir / "artifacts" / "ai" / "s3_cache"


def _ask(ctx: StepContext, prompt: str, user: str, schema=PlanOut):
    """Returns (reply, reused from cache)."""
    cache = cache_file(_cache_dir(ctx), prompt, "plan", user, ctx.job_id)
    reused = cache.exists()
    out = ask_json(
        job_id=ctx.job_id, step_key=ctx.step_key, model_kind="plan", prompt=prompt, user=user,
        schema=schema, max_tokens=MAX_TOKENS, raw_dir=ctx.artifacts_dir("ai"), cache=cache,
    )
    return out, reused


def _groups_block() -> str:
    names = versions.known_groups()
    return ("Feature groups already in use: " + ", ".join(names)) if names else ""


def _admin_block(ctx: StepContext) -> str:
    """The admin settings a case may ask for, when the app job has an admin web app URL."""
    return admin_setup.prompt_note(ctx.settings) if admin_setup.job_url(ctx.job_id) else ""


def _run(ctx: StepContext) -> StepResult:
    if ctx.job.source == "testcases":
        return _from_cases(ctx)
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
        ctx.app_note(),
        f"Feature key: {feat}. App: {job.app}. {_platforms(ctx)}",
        _groups_block(),
        _admin_block(ctx),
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
        admin = f"{_admin_block(ctx)}\n\n".lstrip()
        req_list = "\n".join(f"- {r.req_id}: {r.title}" for r in reqs)
        out, _ = _ask(ctx, "s3_uploaded", f"{admin}Requirements:\n{req_list}\n\nUploaded test cases to place:\n{_uploaded_block(leftover, full=True)}")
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

    if route(ctx.job_id, "plan")[0] == "local":
        collected = _review(ctx, collected, reqs)

    # Build rows: keep real uploaded IDs (e.g. "TC-12"), number the rest TC-<FEAT>-001...
    built = _built(ctx)
    rows: list[tuple[str, dict, str | None]] = []
    used_ids: list[str] = []
    unknown: set[str] = set()
    for c in collected:
        src = c.from_uploaded if c.from_uploaded in uploaded_ids else None
        if c.from_uploaded and not src:
            ctx.warn(f"“{c.title}” refers to uploaded case {c.from_uploaded}, which doesn't exist; link removed")
        fields = versions.clean_fields(c.model_dump(exclude={"from_uploaded"}))
        fields["group"] = fields.get("group") or versions.norm_group(job.name)
        if built:
            fields["platforms"] = [p for p in fields["platforms"] if p in built] or built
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


CASES_BATCH = 10  # uploaded cases per s3_cases call
RETRY_BATCH = 3  # cases per call when asking again for the ones a reply left out
UNSORTED = ("Test Pilot couldn't sort this case: the AI left it out of its replies twice. "
            "Set its type (and platforms) here before approving the plan.")


def _from_cases(ctx: StepContext) -> StepResult:
    """The team's uploaded cases are the plan: prepare them for automation, then suggest what they miss."""
    job = ctx.job
    up = versions.get_version(ctx.job_id, "uploaded")
    uploaded = [versions.case_to_dict(c) for c in versions.cases(up.id)] if up else []
    if not uploaded:
        raise StepError("This job starts from test cases, but none were read. Check the uploaded file, then Retry step 1.")
    reqs = _requirements(ctx.job_id)
    by_id = {c["tc_id"]: c for c in uploaded}
    context = "\n\n".join(x for x in [
        ctx.app_note(),
        f"Feature key: {job.feature_key}. App: {job.app}. {_platforms(ctx)}",
        _groups_block(),
        _admin_block(ctx),
        _screens_context(ctx.job_id),
        ("Requirements from the PRD:\n" + "\n".join(f"- {r.req_id}: {r.title}" for r in reqs)) if reqs else "",
    ] if x)
    batches = [uploaded[i : i + CASES_BATCH] for i in range(0, len(uploaded), CASES_BATCH)]
    total = len(batches) + 1
    ctx.log(f"Preparing {len(uploaded)} uploaded case(s) in {len(batches)} part(s)" + (f", against {len(reqs)} requirements" if reqs else ""))
    prepared: dict[str, CaseItem] = {}
    for i, batch in enumerate(batches, start=1):
        ctx.check_cancel()
        ctx.progress(f"Preparing {batch[0]['tc_id']} to {batch[-1]['tc_id']}", i - 1, total)
        out, reused = _ask(ctx, "s3_cases", f"{context}\n\nTest cases to prepare ({i} of {len(batches)}):\n{_uploaded_block(batch, full=True)}")
        for c in out.cases:
            if c.from_uploaded in by_id and c.from_uploaded not in prepared:
                prepared[c.from_uploaded] = c
        missing = [c["tc_id"] for c in batch if c["tc_id"] not in prepared]
        ctx.log(f"Part {i} of {len(batches)}: {len(batch) - len(missing)} case(s) prepared" + (" (reused from the last run)" if reused else "")
                + (f"; {len(missing)} left out, asked again below" if missing else ""))
    # A model (local ones especially) may answer for only some of a batch: ask again, a few cases at a time.
    left = [c for c in uploaded if c["tc_id"] not in prepared]
    for k in range(0, len(left), RETRY_BATCH):
        ctx.check_cancel()
        part = left[k : k + RETRY_BATCH]
        ctx.progress(f"Preparing left-out cases {part[0]['tc_id']} to {part[-1]['tc_id']}", len(batches) - 1, total)
        out, _ = _ask(ctx, "s3_cases", f"{context}\n\nTest cases to prepare:\n{_uploaded_block(part, full=True)}")
        for c in out.cases:
            if c.from_uploaded in by_id and c.from_uploaded not in prepared:
                prepared[c.from_uploaded] = c
    unsorted = [c["tc_id"] for c in uploaded if c["tc_id"] not in prepared]
    if left:
        ctx.log(f"Asked again for {len(left)} left-out case(s): {len(left) - len(unsorted)} prepared")
    if unsorted:
        ctx.warn(f"{len(unsorted)} case(s) still unsorted, saved as manual until you set their type: {', '.join(unsorted[:12])}"
                 + (" and more" if len(unsorted) > 12 else ""))

    # What the plan misses: Figma screens, and requirements with no case when there is a PRD
    ctx.check_cancel()
    ctx.progress("Looking for cases the plan misses", total - 1, total)
    plan_list = "\n".join(f"- {t}: [{(prepared[t].group if t in prepared else c['group']) or '-'}] {c['title']}" for t, c in by_id.items())
    uncovered = _uncovered(list(prepared.values()), reqs) if reqs else []
    gap_user = (f"{context}\n\nCases already in the plan:\n{plan_list}"
                + (f"\n\nRequirements with no case yet: {', '.join(uncovered)}" if uncovered else ""))
    suggested, _ = _ask(ctx, "s3_missing", gap_user)

    built = _built(ctx)
    known = {r.req_id for r in reqs}
    rows: list[tuple[str, dict, str | None]] = []
    used_ids: list[str] = []

    def fields_of(raw: dict, origin: str) -> dict:
        f = versions.clean_fields(raw)
        f["group"] = f.get("group") or versions.norm_group(job.name)
        f["requirement_ids"] = [r for r in f.get("requirement_ids", []) if r in known]
        if built:
            f["platforms"] = [p for p in f.get("platforms", []) if p in built] or built
        f["origin"] = origin
        return f

    for tc_id, c in by_id.items():
        raw = prepared[tc_id].model_dump(exclude={"from_uploaded"}) if tc_id in prepared else c
        if tc_id not in prepared and not raw.get("type"):  # never a case with no type: steps 5-7 would skip it unseen
            raw = {**raw, "type": "manual_assisted", "reason": UNSORTED}
        keep = re.search(r"[A-Za-z]", tc_id) and not re.fullmatch(r"U-\d+", tc_id) and tc_id not in used_ids
        new_id = tc_id if keep else versions.next_tc_id(job.feature_key, used_ids + list(by_id))
        used_ids.append(new_id)
        rows.append((new_id, fields_of(raw, "uploaded"), tc_id))
    titles = {c["title"].strip().lower() for c in uploaded}
    n_sug = 0
    for c in suggested.cases:
        if c.title.strip().lower() in titles:
            continue
        new_id = versions.next_tc_id(job.feature_key, used_ids + list(by_id))
        used_ids.append(new_id)
        f = fields_of(c.model_dump(exclude={"from_uploaded"}), "suggested")
        f["notes"] = ("Suggested by Test Pilot. " + f.get("notes", "")).strip()
        rows.append((new_id, f, None))
        n_sug += 1

    groups = sorted({f["group"] for _, f, _ in rows})
    v = versions.create_version(ctx.job_id, "ai", f"From {len(uploaded)} uploaded cases" + (f", {n_sug} suggested" if n_sug else ""), rows)
    shutil.rmtree(_cache_dir(ctx), ignore_errors=True)
    (ctx.artifacts_dir() / f"plan_v{v.version_no}.json").write_text(json.dumps(
        {"version": v.version_no, "cases": [{"tc_id": t, **f, "source_tc_id": s} for t, f, s in rows]}, indent=2))
    n_manual = sum(1 for _, f, _ in rows if f.get("type") in versions.MANUAL_TYPES)
    ctx.log(f"Saved v{v.version_no}: {len(uploaded)} uploaded case(s), {n_sug} suggested, in {len(groups)} feature group(s): {', '.join(groups)}",
            data={"version": v.version_no, "groups": groups})
    covered = {r for _, f, _ in rows for r in f.get("requirement_ids", [])}
    left = [r.req_id for r in reqs if r.req_id not in covered]
    if left:
        ctx.warn(f"Still no case for {', '.join(left)}: add one while reviewing")
    return StepResult("done", f"v{v.version_no}: {len(rows)} cases ({n_sug} suggested) · {len(rows) - n_manual} automated · "
                      f"{n_manual} manual · {len(groups)} group(s)")


def _uncovered(cases: list[CaseItem], reqs: list[Requirement]) -> list[str]:
    covered = {r.upper() for c in cases for r in c.requirement_ids}
    return [r.req_id for r in reqs if r.req_id not in covered]


# ---------------------------------------------------------------- review pass (local models)

RULE_TEXT = re.compile(r"^\s*rule\s*\d\s*[:.-]\s*", re.I)


def _open_gaps(job_id: str) -> list[PrdGap]:
    with session() as s:
        return list(s.exec(select(PrdGap).where(PrdGap.job_id == job_id, PrdGap.status == "open")).all())


def _system_key(name: str) -> str:
    """'Meta WhatsApp API', 'Meta webhooks' and 'Meta' are one system: one once-per-release check, not three."""
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower()).split()
    words = [w for w in words if w not in ("the", "a", "an", "real", "external", "outside")]
    return words[0] if words else ""


def _review(ctx: StepContext, cases: list[CaseItem], reqs: list[Requirement]) -> list[CaseItem]:
    by_id = {r.req_id: r for r in reqs}
    gaps = _open_gaps(ctx.job_id)
    batches = [cases[i : i + REVIEW_BATCH] for i in range(0, len(cases), REVIEW_BATCH)]
    ctx.log(f"Checking the type and priority of {len(cases)} case(s) in {len(batches)} part(s)")
    out_cases: list[CaseItem] = []
    explore: list[CaseItem] = []
    asked: set[str] = set()  # open questions an exploratory session already covers
    systems: dict[str, tuple[str, CaseItem]] = {}  # outside system -> (name, first stubbed case)
    for i, batch in enumerate(batches, start=1):
        ctx.check_cancel()
        ctx.progress(f"Checking case types, part {i} of {len(batches)}", i - 1, len(batches))
        refs = [by_id[r].source_ref for c in batch for r in c.requirement_ids if r in by_id]
        open_qs = [g.question for g in gaps if g.source_ref and any(g.source_ref in ref for ref in refs)]
        blocks = []
        for n, c in enumerate(batch, start=1):
            req_text = "\n".join(f"  {r}: {by_id[r].title}. {by_id[r].text[:300]}" for r in c.requirement_ids if r in by_id)
            blocks.append(f"Case {n}: {c.title}\n  Steps: {' > '.join(c.steps)[:500]}\n  Expected: {c.expected[:300]}"
                          f"\n  Requirement:\n{req_text}")
        user = "\n\n".join([*filter(None, [ctx.app_note()]), *blocks]) + ("\n\nOpen questions about these requirements:\n" + "\n".join(f"- {q}" for q in open_qs)
                                        if open_qs else "\n\nOpen questions about these requirements: none.")
        user += f"\n\nThere are {len(batch)} cases: reply with all {len(batch)} in the `cases` list, numbered 1 to {len(batch)}."
        out, _ = _ask(ctx, "s3_classify", user, ClassifyOut)
        checks = {k.case: k for k in out.cases}
        if len(checks) < len(batch):
            ctx.warn(f"Part {i}: the model checked {len(checks)} of {len(batch)} cases; the rest keep their first type")
        reviewed = []
        for n, c in enumerate(batch, start=1):
            k = checks.get(n)
            if k is None or c.type == "manual_exploratory":
                reviewed.append(c)
                continue
            why = RULE_TEXT.sub("", k.reason).strip()
            upd = {"priority": min(c.priority, k.priority)}  # the more urgent of the two: a review alone tends to flatten P0s
            if k.needs_human_judgement:
                upd.update(type="manual_assisted", reason=f"Rule 1: {why}", automation_path=c.automation_path or
                           "AI compares the screenshot with the Figma frame; a person checks only the screens it flags")
            elif k.outside_system.strip():
                upd.update(type="auto_stubbed", reason=f"Rule 2: {why}")
                systems.setdefault(_system_key(k.outside_system), (k.outside_system.strip(), c))
            elif k.needs_real_hardware:
                upd.update(type="auto_stubbed", reason=f"Rule 3: {why}")
            elif k.backend_or_logic_only:
                upd.update(type="auto_lower", reason=f"Rule 4: {why}")
            else:
                upd.update(type="auto_e2e", reason=f"Rule 5: {why}")
            if not upd["type"].startswith("manual_"):
                upd["automation_path"] = ""
            reviewed.append(c.model_copy(update=upd))
        # Rule 4 keeps one representative end-to-end case per requirement
        for r in {r for c in reviewed for r in c.requirement_ids}:
            mine = [j for j, c in enumerate(reviewed) if r in c.requirement_ids]
            lower = [j for j in mine if reviewed[j].type == "auto_lower"]
            if lower and not any(reviewed[j].type in ("auto_e2e", "auto_stubbed") for j in mine):
                j = min(lower, key=lambda j: reviewed[j].priority)
                reviewed[j] = reviewed[j].model_copy(update={
                    "type": "auto_e2e", "reason": "Rule 4: the one end-to-end case for this rule; unit or API tests cover "
                    "the other combinations."})
        out_cases.extend(reviewed)
        for e in out.exploratory:
            qs = [q for q in e.open_questions if q in open_qs]
            if not qs or set(qs) <= asked:
                continue
            asked.update(qs)
            rids = [r for r in e.requirement_ids if r in by_id] or batch[0].requirement_ids
            explore.append(CaseItem(
                title=e.title, requirement_ids=rids, priority="P2", type="manual_exploratory",
                reason=f"Rule 6: the spec is still open on {qs[0].rstrip('?')[:150]}", platforms=batch[0].platforms,
                preconditions="Logged-in QA user on a real device; time-box the session to 45 minutes",
                steps=e.focus, expected="Findings are logged as new test cases or PRD gaps",
                automation_path="Each finding becomes a scripted case once the product manager answers the open questions",
                notes="Open questions: " + " | ".join(qs)))
    companions = [CaseItem(
        title=f"Once per release: {c.title} with the real {name}"[:200], requirement_ids=c.requirement_ids,
        priority=c.priority, type="manual_assisted",
        reason=f"Rule 2: one real check per release candidate of {name}, which the stubbed case can't see",
        platforms=c.platforms, preconditions=c.preconditions, steps=c.steps, expected=c.expected, test_data=c.test_data,
        automation_path="Stays manual by design: the stubbed case covers every build",
        notes="Evidence: screen recording on a real device, plus the result in the outside system") for name, c in systems.values()]
    ctx.log(f"Case types checked: {len(companions)} once-per-release manual check(s) for outside systems, "
            f"{len(explore)} exploratory session(s) for open questions")
    return out_cases + companions + explore
