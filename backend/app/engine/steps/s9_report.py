"""Step 9: summary (counts, manual list, coverage, run results with links to evidence.html) and the approved
test catalog committed to the local branch testpilot/<feature> in the app repo (its own worktree; never pushed)."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone

import yaml
from sqlmodel import select

from app import versions
from app.db import session
from app.db.models import Run
from app.engine.context import StepContext, StepError, StepResult
from app.gitops import GitError, commit_to_branch
from app.maestro.runner import PLATFORM_LABEL


async def run(ctx: StepContext) -> StepResult:
    return await asyncio.to_thread(_run, ctx)


def feature_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "feature"


def latest_runs(job_id: str) -> list[Run]:
    """Newest finished run per platform, preferring step 8's runs."""
    with session() as s:
        rows = s.exec(select(Run).where(Run.job_id == job_id, Run.status.in_(["passed", "failed"])).order_by(Run.id.desc())).all()
    best: dict[str, Run] = {}
    for r in sorted(rows, key=lambda r: (r.source != "s8_run", -r.id)):
        best.setdefault(r.platform, r)
    return list(best.values())


def catalog_yaml(job, version, cases: list[dict]) -> str:
    doc = {
        "feature": job.name,
        "feature_key": job.feature_key,
        "app": job.app,
        "plan_version": version.version_no,
        "approved_at": version.approved_at.isoformat() if version.approved_at else None,
        "generated_by": "Test Pilot",
        "cases": [{
            "id": c["tc_id"], "title": c["title"], "requirements": c["requirement_ids"], "priority": c["priority"],
            "type": c["type"], "reason": c["reason"], "platforms": c["platforms"],
            **({"preconditions": c["preconditions"]} if c["preconditions"] else {}),
            "steps": c["steps"], "expected": c["expected"],
            **({"test_data": c["test_data"]} if c["test_data"] else {}),
            **({"fixtures": c["fixtures"]} if c["fixtures"] else {}),
            **({"automation_path": c["automation_path"]} if c["automation_path"] else {}),
            "flow": None,  # set when step 6 writes the flow (M5)
        } for c in cases],
    }
    header = (f"# Test catalog for {job.name}, written by Test Pilot from approved plan v{version.version_no}.\n"
              "# Edit through Test Pilot (or re-upload the XLSX there) so versions and diffs stay in step.\n")
    return header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120)


def _run(ctx: StepContext) -> StepResult:
    job = ctx.job
    v = versions.get_version(job.id, "approved")
    if v is None:
        raise StepError("No approved test plan. Approve it in the Test cases tab, then Retry.")
    cases = [versions.case_to_dict(c) for c in versions.cases(v.id)]
    cov = versions.coverage(job.id, cases)
    runs = latest_runs(job.id)
    if not runs:
        raise StepError("No finished run with results yet. Retry step 8, or run flows from Flows and runs, then Retry.")

    by_type = {t: sum(1 for c in cases if c["type"] == t) for t in versions.TYPES}
    manual = [c for c in cases if c["type"] in versions.MANUAL_TYPES]
    summary = {
        "job": job.name, "plan_version": v.version_no, "cases": len(cases), "by_type": by_type,
        "coverage": {"requirements": cov["requirements"], "covered": cov["covered"], "uncovered": cov["uncovered"]},
        "runs": [{"run_id": r.id, "platform": r.platform, "device": r.device_name, "passed": r.passed, "failed": r.failed,
                  "evidence": f"{r.report_dir}/evidence.html" if r.report_dir else None} for r in runs],
        "manual": [{"id": c["tc_id"], "title": c["title"], "type": c["type"], "reason": c["reason"],
                    "automation_path": c["automation_path"]} for c in manual],
    }
    art = ctx.artifacts_dir()
    lines = [f"# {job.name}: Test Pilot summary", "",
             f"- Approved plan v{v.version_no}: {len(cases)} cases, {len(cases) - len(manual)} automated, {len(manual)} manual",
             f"- Requirements covered: {cov['covered']} of {cov['requirements']}"
             + (f" (not covered: {', '.join(cov['uncovered'])})" if cov["uncovered"] else ""), "", "## Runs", ""]
    lines += [f"- {PLATFORM_LABEL.get(r.platform, r.platform)} ({r.device_name}), run {r.id}: {r.passed} passed, {r.failed} failed. "
              f"Evidence: {r.report_dir}/evidence.html" for r in runs]
    lines += ["", f"## Manual cases ({len(manual)})", ""]
    lines += [f"- {c['tc_id']} {c['title']} ({c['type']}). Why: {c['reason']} Path to automation: {c['automation_path'] or '-'}" for c in manual]
    (art / "summary.json").write_text(json.dumps(summary, indent=2))
    (art / "summary.md").write_text("\n".join(lines) + "\n")
    ctx.log("Summary written", data={"artifact": "summary.md"})

    slug = feature_slug(job.name)
    branch = f"testpilot/{slug}"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        out = commit_to_branch(
            ctx.settings.app_repo_path, branch, ctx.settings.git_base_branch,
            ctx.settings.data_dir / "worktrees" / job.id,
            {f"tests/catalog/{slug}.yaml": catalog_yaml(job, v, cases)},
            f"Test Pilot: {job.name} test catalog (plan v{v.version_no}, {stamp})\n\n"
            f"{len(cases)} cases, {cov['covered']}/{cov['requirements']} requirements covered. Generated by Test Pilot.",
        )
    except GitError as e:
        raise StepError(f"Could not commit to {branch} in the app repo: {e}") from e
    if out["commit"]:
        ctx.log(f"Committed tests/catalog/{slug}.yaml to local branch {branch} ({out['commit']}). Push it and open a PR when ready.",
                data=out)
    else:
        ctx.log(f"Branch {branch} already has this catalog; nothing new to commit", data=out)
    run_txt = " · ".join(f"{PLATFORM_LABEL.get(r.platform, r.platform)} {r.passed}/{r.passed + r.failed}" for r in runs)
    return StepResult("done", f"{branch}{' @ ' + out['commit'] if out['commit'] else ''} · {run_txt}")
