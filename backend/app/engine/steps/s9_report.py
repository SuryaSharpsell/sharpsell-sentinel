"""Step 9: summary (counts, manual list, coverage, flows, run results with links to evidence.html), then the
approved test catalog and the flows step 7 passed (with the subflows they added) committed to the local branch
testpilot/<feature> in the app repo: catalog in tests/catalog/, flows in <suite>/<feature>/. The branch has
its own worktree, so the user's checkout is untouched; Test Pilot never pushes."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml
from sqlmodel import select

from app import versions
from app.config import get_settings
from app.db import session
from app.db.models import Flow, JobStep, Run, RunResult
from app.engine.context import StepContext, StepError, StepResult
from app.gitops import GitError, commit_to_branch
from app.maestro.runner import PLATFORM_LABEL
from app.maestro.workspace import feature_slug, selected_tc_ids, suite_root


async def run(ctx: StepContext) -> StepResult:
    return await asyncio.to_thread(_run, ctx)


SUITE = ("s7_suite", "s8_run")  # suite runs: step 7's (one per feature group and platform), or the old step 8's


def latest_runs(job_id: str) -> list[Run]:
    """The suite runs of the latest step 7: one per feature group and platform, before any fix. Older runs (a
    manual run, an earlier step 7, single-flow re-runs) are left out; without a suite run, the newest finished run
    of any kind per platform."""
    with session() as s:
        rows = s.exec(select(Run).where(Run.job_id == job_id, Run.status.in_(["passed", "failed"])).order_by(Run.id.desc())).all()
        s7 = s.exec(select(JobStep).where(JobStep.job_id == job_id, JobStep.step_key == "s7_verify")).first()
    since = s7.started_at if s7 else None
    sess = get_settings().job_dir(job_id) / "artifacts" / "s7_session.json"
    if sess.exists():  # a step 7 paused and continued is one session: its runs since the first start
        since = datetime.fromisoformat(json.loads(sess.read_text())["started"])
    naive = lambda t: t.replace(tzinfo=None)  # noqa: E731  (SQLite gives some back without a timezone)
    current = [r for r in rows if r.source in SUITE and since and naive(r.created_at) >= naive(since)]
    if current:
        return sorted(current, key=lambda r: r.id)
    best: dict[str, Run] = {}
    for r in rows:
        best.setdefault(r.platform, r)
    return list(best.values())


def suite_counts(runs: list[Run]) -> dict[str, tuple[int, int]]:
    """Platform -> (passed, flows) over the suite runs, each flow counted once (its first result): a paused and
    continued step 7 runs a group again for the flows it hadn't finished."""
    with session() as s:
        res = s.exec(select(RunResult).where(RunResult.run_id.in_([r.id for r in runs])).order_by(RunResult.run_id)).all() if runs else []
    plat = {r.id: r.platform for r in runs}
    first: dict[tuple[str, str], str] = {}
    for x in res:
        first.setdefault((plat[x.run_id], x.flow_file), x.status)
    out: dict[str, tuple[int, int]] = {}
    for (p, _), status in first.items():
        a, b = out.get(p, (0, 0))
        out[p] = (a + (status == "passed"), b + 1)
    if not out:  # runs without per-flow results: their own counts
        for r in runs:
            a, b = out.get(r.platform, (0, 0))
            out[r.platform] = (a + r.passed, b + r.passed + r.failed)
    return out


def catalog_yaml(job, version, cases: list[dict], flow_paths: dict[str, str] | None = None) -> str:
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
            "flow": (flow_paths or {}).get(c["tc_id"]),  # a flow step 7 passed, path in the app repo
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
    slug = feature_slug(job.name)
    root = suite_root(ctx.settings, job.id)
    chosen = set(selected_tc_ids(ctx.settings, job.id))
    with session() as s:
        flows = [f for f in s.exec(select(Flow).where(Flow.job_id == job.id).order_by(Flow.id)).all() if f.tc_id in chosen]
    suite_dir = ctx.settings.maestro_suite.strip("/")
    files: dict[str, str] = {}
    flow_paths: dict[str, str] = {}
    for f in flows:
        if f.state != "passed":
            continue
        for rel in [f.path, f.web_path]:
            if rel and (root / rel).exists():
                files[f"{suite_dir}/{rel}"] = (root / rel).read_text()
        flow_paths[f.tc_id] = f"{suite_dir}/{f.path}"
    for group in sorted({Path(p).parts[1] for p in flow_paths.values()}):  # each group folder's own subflows
        for sub in sorted((root / group / "subflows").glob("*.yaml")):
            files[f"{suite_dir}/{group}/subflows/{sub.name}"] = sub.read_text()
    if flow_paths and ctx.settings.suite_source != ctx.settings.maestro_dir:  # the repo has no suite yet: start it
        for p in sorted(ctx.settings.suite_source.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                files.setdefault(f"{suite_dir}/{p.relative_to(ctx.settings.suite_source).as_posix()}", p.read_text())
    runs = latest_runs(job.id)
    if not runs:
        raise StepError("No finished run with results yet. Retry step 7, or run flows from the Runs tab, then Retry.")

    by_type = {t: sum(1 for c in cases if c["type"] == t) for t in versions.TYPES}
    manual = [c for c in cases if c["type"] in versions.MANUAL_TYPES]
    summary = {
        "job": job.name, "plan_version": v.version_no, "cases": len(cases), "by_type": by_type,
        "coverage": {"requirements": cov["requirements"], "covered": cov["covered"], "uncovered": cov["uncovered"]},
        "runs": [{"run_id": r.id, "platform": r.platform, "device": r.device_name, "passed": r.passed, "failed": r.failed,
                  "evidence": f"{r.report_dir}/evidence.html" if r.report_dir else None} for r in runs],
        "flows": [{"tc_id": f.tc_id, "title": next((c["title"] for c in cases if c["tc_id"] == f.tc_id), ""),
                   "state": f.state, "path": f.path, "blocked_reason": f.blocked_reason, "fixes": f.attempts,
                   "last_error": f.last_error,
                   "platforms": {p: {k: r.get(k) for k in ("status", "cause", "reason", "run_id")}
                                 for p, r in json.loads(f.platform_results_json or "{}").items()}} for f in flows],
        "manual": [{"id": c["tc_id"], "title": c["title"], "type": c["type"], "reason": c["reason"],
                    "automation_path": c["automation_path"]} for c in manual],
    }
    art = ctx.artifacts_dir()
    lines = [f"# {job.name}: Test Pilot summary", "",
             f"- Approved plan v{v.version_no}: {len(cases)} cases, {len(cases) - len(manual)} automated, {len(manual)} manual",
             f"- Requirements covered: {cov['covered']} of {cov['requirements']}"
             + (f" (not covered: {', '.join(cov['uncovered'])})" if cov["uncovered"] else ""), ""]
    if flows:
        n_pass = sum(f.state == "passed" for f in flows)
        lines += [f"## Flows written by Test Pilot ({n_pass} of {len(flows)} passed)", ""]
        lines += [f"- {f.tc_id} {f.state}" + (f" ({f.blocked_reason}): {(f.last_error or '').splitlines()[0][:200]}" if f.state == "blocked" else "")
                  + (f", {f.attempts} fix(es)" if f.attempts else "") for f in flows]
        metrics = ctx.job_dir / "artifacts" / "pilot_metrics.json"
        if metrics.exists():
            m = json.loads(metrics.read_text())
            lines += ["", f"First-run pass rate: {m.get('first_run_pass_rate_pct', '-')}% · fixes: {m.get('fix_attempts', 0)}"]
        if (ctx.job_dir / "artifacts" / "ids" / "proposed_ids.patch").exists():
            lines += ["", "Missing semantics IDs: see artifacts/ids/proposed_ids.patch (apply in the app repo, then Retry step 7)."]
        lines.append("")
    lines += ["## Runs", ""]
    lines += [f"- {PLATFORM_LABEL.get(r.platform, r.platform)} ({r.device_name}), run {r.id}: {r.passed} passed, {r.failed} failed. "
              f"Evidence: {r.report_dir}/evidence.html" for r in runs]
    lines += ["", f"## Manual cases ({len(manual)})", ""]
    lines += [f"- {c['tc_id']} {c['title']} ({c['type']}). Why: {c['reason']} Path to automation: {c['automation_path'] or '-'}" for c in manual]
    (art / "summary.md").write_text("\n".join(lines) + "\n")
    summary["generated_at"] = datetime.now(timezone.utc).isoformat()
    (art / "summary.json").write_text(json.dumps(summary, indent=2))  # again below with the commit

    branch = f"testpilot/{slug}"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        out = commit_to_branch(
            ctx.settings.app_repo_path, branch, ctx.settings.git_base_branch,
            ctx.settings.data_dir / "worktrees" / job.id,
            {f"tests/catalog/{slug}.yaml": catalog_yaml(job, v, cases, flow_paths), **files},
            f"Test Pilot: {job.name} test catalog{f' and {len(flow_paths)} flows' if flow_paths else ''} "
            f"(plan v{v.version_no}, {stamp})\n\n"
            f"{len(cases)} cases, {cov['covered']}/{cov['requirements']} requirements covered."
            + (" Flows passed the suite run on each platform (a fixed flow passed its re-runs too)." if flow_paths else "")
            + " Generated by Test Pilot.",
        )
    except GitError as e:
        raise StepError(f"Could not commit to {branch} in the app repo: {e}") from e
    summary["branch"] = {"name": branch, "commit": out.get("head") or out["commit"], "flows": sorted(flow_paths)}
    (art / "summary.json").write_text(json.dumps(summary, indent=2))
    ctx.log("Summary written (Report tab)", data={"artifact": "summary.md"})
    if out["commit"]:
        ctx.log(f"Committed tests/catalog/{slug}.yaml" + (f" and {len(flow_paths)} flow(s) in " + ", ".join(sorted({f"{suite_dir}/{Path(p).parts[1]}/" for p in flow_paths.values()})) if flow_paths else "")
                + f" to local branch {branch} ({out['commit']}). Push it and open a PR when ready.", data=out)
    else:
        ctx.log(f"Branch {branch} already has this catalog; nothing new to commit", data=out)
    if flow_paths and not (Path(out["worktree"]) / suite_dir / "subflows").is_dir():
        ctx.warn(f"The branch has the new flows but not the suite's shared {suite_dir}/subflows/ (they aren't committed in "
                 f"the app repo yet), so the flows run only next to a checkout that has them. Commit {suite_dir}/ first.")
    run_txt = " · ".join(f"{PLATFORM_LABEL.get(p, p)} {a}/{b}" for p, (a, b) in suite_counts(runs).items())
    return StepResult("done", f"{branch}{' @ ' + out['commit'] if out['commit'] else ''} · {run_txt}")
