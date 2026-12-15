"""M5: element IDs (step 5), flow writing (step 6), run-and-fix (step 7), lint, and the Flows tab API.
Fake AI (app/agents/fake.py) and fake Maestro (tests/fake_maestro.py); a "flaky" case (fake.flaky) gets a FAKE_FAIL
marker: it fails its first run and the fake fixer removes the marker. An "offline" case needs an ID the app lacks."""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
from pathlib import Path

import pytest

from tests.conftest import wait_for
from tests.test_runs import make_job

GOOD = """# What it checks: opted-out recipient
appId: ${APP_ID}
name: "TC-SF-014: Opted-out recipient cannot be selected"
tags: [SF, TC-SF-014, REQ-SF-03]
---
- runFlow: ../subflows/open_share_sheet.yaml
- extendedWaitUntil:
    visible: { id: share_step_select_recipient }
    timeout: 15000
- tapOn: { id: share_recent_0 }
- assertVisible: { id: share_opted_out_notice }
- takeScreenshot: end
"""


def add_template_case(client, job_id: str, title: str = "Choose template preview opens") -> str:
    """A second automated case, flaky for the fake AI (title mentions template; "offline" also needs a new ID)."""
    req = client.get(f"/api/jobs/{job_id}/requirements").json()[0]["req_id"]
    r = client.post(f"/api/jobs/{job_id}/testcases", json={
        "title": title, "requirement_ids": [req], "priority": "P1", "type": "auto_e2e",
        "reason": "Rule 5", "platforms": ["android", "ios", "web"], "steps": ["Open share", "Pick a template"],
        "expected": "Preview opens"})
    assert r.status_code == 200, r.text
    return r.json()["tc_id"]


def rules(text: str, **kw) -> set[int]:
    from app.maestro import lint

    kw = {"tc_id": "TC-SF-014", "feature_key": "SF", "requirement_ids": ["REQ-SF-03"], **kw}
    return {i.rule for i in lint.errors(lint.lint_text(text, **kw))}


def test_lint_conventions():
    from app.maestro import lint

    assert rules(GOOD) == set()
    assert rules(GOOD.replace("${APP_ID}", "com.sharpsell.app")) == {1}
    assert rules(GOOD.replace("TC-SF-014: ", "")) == {2}
    assert rules(GOOD.replace("REQ-SF-03]", "]")) == {2}
    assert rules(GOOD.replace("- tapOn: { id: share_recent_0 }", '- tapOn: "Recent"')) == {3}
    warn = lint.lint_text(GOOD.replace("{ id: share_opted_out_notice }", '"Opted out"'), tc_id="TC-SF-014",
                          feature_key="SF", requirement_ids=["REQ-SF-03"])
    assert [i.level for i in warn] == ["warning"] and warn[0].rule == 3  # text in assertVisible: copy check
    assert rules(GOOD.replace("    timeout: 15000\n", "")) == {4}
    assert rules(GOOD.replace("- takeScreenshot: end\n", "- tapOn: { id: share_close }\n")) == {5}
    assert rules(GOOD, file_name="tc_sf_014_ios.yaml") == {6}
    assert rules(GOOD.replace("- takeScreenshot: end", "- inputText: qa@sharpsell.ai\n- assertVisible: { id: x_y }")) == {7}
    assert rules(GOOD.replace("- tapOn: { id: share_recent_0 }", "- tapOn: { id: share_send_button }")) == {8}
    assert rules(GOOD.replace("[SF,", "[sends-message, SF,").replace("share_recent_0", "share_send_button")) == set()
    assert rules("appId: ${APP_ID}\n---\n- tapOn: [unclosed") == {0}
    misplaced = lint.lint_text("appId: ${APP_ID}\n---\n- name: \"TC-SF-014: x\"\n  tags: [SF]\n- tapOn: { id: a_b }\n")
    assert len(misplaced) == 1 and "ABOVE the `---` line" in misplaced[0].message
    assert rules("appId: ${APP_ID}\n---\n- tapOn: { id: a_b }\n", subflow=True) == set()  # subflows: no name/tags/end rules


def test_lint_finds_a_runflow_file_that_does_not_exist(tmp_path):
    from app.maestro import lint

    (tmp_path / "subflows").mkdir()
    (tmp_path / "subflows" / "open_share_sheet.yaml").write_text("appId: ${APP_ID}\n---\n- tapOn: { id: a_b }\n")
    (tmp_path / "share").mkdir()
    flow = tmp_path / "share" / "tc_sf_014.yaml"
    flow.write_text(GOOD)
    kw = {"tc_id": "TC-SF-014", "feature_key": "SF", "requirement_ids": ["REQ-SF-03"], "groups": False}  # rule 10 has its own test
    assert lint.errors(lint.lint_file(flow, **kw)) == []
    flow.write_text(GOOD.replace("../subflows/", "subflows/"))
    errs = lint.errors(lint.lint_file(flow, **kw))
    assert len(errs) == 1 and errs[0].rule == 0 and "did you mean ../subflows/open_share_sheet.yaml" in errs[0].message


def test_lint_follows_subflows_it_wrote(tmp_path):
    """Two subflows calling each other, or one without a config section, fail every run that uses them."""
    from app.maestro import lint

    (tmp_path / "subflows").mkdir()
    (tmp_path / "subflows" / "open_share_sheet.yaml").write_text("appId: ${APP_ID}\n---\n- tapOn: { id: a_b }\n")
    own = tmp_path / "share" / "subflows"
    own.mkdir(parents=True)
    (own / "a.yaml").write_text("appId: ${APP_ID}\n---\n- runFlow: b.yaml\n")
    (own / "b.yaml").write_text("appId: ${APP_ID}\n---\n- runFlow: a.yaml\n")
    flow = tmp_path / "share" / "tc_sf_014.yaml"
    kw = {"tc_id": "TC-SF-014", "feature_key": "SF", "requirement_ids": ["REQ-SF-03"], "groups": False}  # rule 10 has its own test
    flow.write_text(GOOD.replace("- runFlow: ../subflows/open_share_sheet.yaml", "- runFlow: subflows/a.yaml"))
    errs = lint.errors(lint.lint_file(flow, **kw))
    assert len(errs) == 1 and "runFlow loop: subflows/a.yaml -> subflows/b.yaml -> subflows/a.yaml" in errs[0].message

    (own / "b.yaml").write_text("---\n- tapOn: { id: a_b }\n")
    errs = lint.errors(lint.lint_file(flow, **kw))
    assert len(errs) == 1 and errs[0].rule == 1 and errs[0].message.startswith("Subflow subflows/b.yaml: The config section is missing")

    (own / "b.yaml").write_text("appId: ${APP_ID}\n---\n- runFlow: ../subflows/open_share_sheet.yaml\n")
    errs = lint.errors(lint.lint_file(flow, **kw))
    assert len(errs) == 1 and "Subflow subflows/b.yaml runs ../subflows/open_share_sheet.yaml, which does not exist" in errs[0].message

    # the suite's own subflows are followed but not held to Sentinel's rules
    (own / "b.yaml").write_text("appId: ${APP_ID}\n---\n- runFlow: ../../subflows/open_share_sheet.yaml\n")
    (tmp_path / "subflows" / "open_share_sheet.yaml").write_text("appId: ${APP_ID}\n---\n- tapOn: Share\n")
    assert lint.errors(lint.lint_file(flow, **kw)) == []


def test_semantics_scan_and_patch():
    from app.config import get_settings
    from app.maestro import semantics

    repo = get_settings().app_repo_path
    files, ids = semantics.scan(repo, "lib/share")
    assert [f.class_name for f in files] == ["ShareSemanticsIds"] and files[0].prefix == "share"
    by = {i.id: i for i in ids}
    assert by["share_button"].used and by["share_button"].constant == "ShareSemanticsIds.button"
    assert not by["share_unused"].used and by["share_recent_{index}"].pattern
    assert by["share_literal_title"].used and by["share_literal_title"].constant == ""
    assert semantics.find(ids, "share_recent_3").constant == "ShareSemanticsIds.recent"
    assert semantics.find(ids, "share_offline_banner") is None
    # a function over an enum becomes one ID per enum value, so a made-up step name is missing
    assert by["share_step_recipient_details"].constant == "ShareSemanticsIds.step(ShareStep.recipientDetails)"
    assert by["share_step_select_recipient"].used and "share_step_{step}" not in by
    assert semantics.find(ids, "share_step_confirm_recipient") is None
    patch = semantics.proposed_patch(repo, files[0], [{"semantics_id": "share_offline_banner", "screen": "Main",
                                                       "element": "Offline banner", "constant": "offlineBanner"}])
    assert "+  static const String offlineBanner = '${_p}_offline_banner';" in patch
    p = repo.parent / "ids.patch"
    p.write_text(patch)
    assert subprocess.run(["git", "-C", str(repo), "apply", "--check", str(p)]).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout == ""


def test_steps_5_to_9_write_verify_fix_and_commit_flows(client, sample_pdf, monkeypatch):
    from app.agents import fake
    from app.config import get_settings

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    add_template_case(client, job_id, "Offline banner shows when the network drops")
    gen = client.get(f"/api/jobs/{job_id}/generated").json()
    assert gen["flows"] == [] and gen["candidates"]  # auto_e2e cases of the plan, before approval nothing yet
    pick = [c["tc_id"] for c in gen["candidates"]]
    assert client.put(f"/api/jobs/{job_id}/generated/selection", json={"tc_ids": pick, "write": True}).status_code == 400
    client.put(f"/api/jobs/{job_id}/generated/selection", json={"tc_ids": pick + ["TC-NOPE-1"]})
    assert client.post(f"/api/jobs/{job_id}/testcases/approve").status_code == 200
    job = wait_for(client, job_id)
    steps = {s["key"]: s for s in job["steps"]}
    assert job["status"] == "done", [(k, v["error"]) for k, v in steps.items() if v["error"]]

    # Step 5: contract, missing ID for the "offline" case, patch
    ids = client.get(f"/api/jobs/{job_id}/ids").json()
    sids = {e["semantics_id"]: e for e in ids["elements"]}
    assert sids["share_button"]["exists_in_code"] and sids["share_button"]["code_path"].endswith("share_semantics_ids.dart:4")
    assert not sids["sf_offline_banner"]["exists_in_code"] and sids["sf_offline_banner"]["proposed_constant"] == "sfOfflineBanner"
    assert ids["missing"] == 1 and ids["has_patch"]
    assert "sfOfflineBanner" in client.get(f"/api/jobs/{job_id}/ids/patch").text

    # Steps 6-7: one flow per picked case, lint-clean, web wrapper, verified; the template one needed a fix.
    # The offline case needs an ID the app doesn't have: no flow, blocked as missing_id
    gen = client.get(f"/api/jobs/{job_id}/generated").json()
    flows = {f["tc_id"]: f for f in gen["flows"]}
    assert set(flows) == set(pick)
    offline = next(f for f in flows.values() if fake.needs_new_id(f["title"]))
    assert offline["state"] == "blocked" and offline["blocked_reason"] == "missing_id" and "Offline banner" in offline["last_error"]
    assert offline["ids"]["missing"] == [{"screen": "Main", "element": "Offline banner", "suggested": "sf_offline_banner"}]
    assert not (get_settings().job_dir(job_id) / "suite" / offline["path"]).exists()
    written = {t: f for t, f in flows.items() if t != offline["tc_id"]}
    assert all(f["state"] == "passed" for f in written.values()), [(f["tc_id"], f["state"], f["last_error"]) for f in written.values()]
    assert all(f["ids"]["ok"] and not f["ids"]["missing"] for f in written.values())
    tpl = next(f for f in written.values() if fake.flaky(f["title"]))
    plain = next(f for f in written.values() if not fake.flaky(f["title"]))
    assert tpl["attempts"] == 1 and plain["attempts"] == 0
    assert tpl["platform_results"]["web"] == {**tpl["platform_results"]["web"], "status": "passed", "passes": 2, "tries": 1}
    detail = client.get(f"/api/generated-flows/{tpl['id']}").json()
    assert detail["yaml"].startswith("# What it checks") and "FAKE_FAIL" not in detail["yaml"]
    assert "runFlow: ../" in detail["web_yaml"] and "e2e=1" in detail["web_yaml"]
    # Step 7: one suite run per feature group (the report's run); the template flow failed there, failed again on
    # its own, was fixed, and then had to pass twice on its own
    assert [r["status"] for r in reversed(detail["runs"])][:4] == ["failed", "failed", "passed", "passed"]
    assert gen["metrics"]["fix_attempts"] == 1 and gen["metrics"]["first_run_pass_rate_pct"] == round(
        100 * (len(written) - 1) / len(written))
    assert "passed in the suite run" in steps["s7_verify"]["summary"]
    runs7 = sorted((r for r in client.get(f"/api/jobs/{job_id}/runs").json() if r["source"] in ("s7_suite", "s7_verify")),
                   key=lambda r: r["id"])
    groups = {f["path"].split("/")[0] for f in written.values()}
    suite = [r for r in runs7 if r["source"] == "s7_suite"]
    assert len(suite) == len(groups) and sorted(f for r in suite for f in r["flows"]) == sorted(f["web_path"] for f in written.values())
    assert [r["flows"] for r in runs7 if r["source"] == "s7_verify"] == [[tpl["web_path"]]] * 3  # only the failure re-ran

    # Step 9 reports the suite run (before the fix) and commits the flows with the catalog
    assert steps["s9_report"]["summary"].endswith(f"web {len(written) - 1}/{len(written)}")
    repo = get_settings().app_repo_path
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True).stdout.strip()  # noqa: E731
    tree = git("ls-tree", "-r", "--name-only", "testpilot/share-flow-v2")
    assert f"Maestro/{plain['path']}" in tree and f"Maestro/{plain['web_path']}" in tree
    catalog = git("show", "testpilot/share-flow-v2:tests/catalog/share-flow-v2.yaml")
    assert f"flow: Maestro/{plain['path']}" in catalog
    assert git("branch", "--show-current") == "main" and not (repo / "Maestro" / "share-flow-v2").exists()
    summary = (get_settings().job_dir(job_id) / "artifacts" / "summary.md").read_text()
    assert "Flows written by Sentinel" in summary and "proposed_ids.patch" in summary

    # The Run panel: this job's flows with their priority, run from the draft suite; the home page counts results
    from tests.test_runs import wait_run

    fl = client.get(f"/api/jobs/{job_id}/flows").json()
    jf = {f["tc_id"]: f for f in fl["job_flows"]}
    assert set(jf) == set(written) and all(f["priority"] and f["title"] and f["web_file"] for f in jf.values())
    assert jf[plain["tc_id"]]["tags"][:1] == ["SF"]
    r = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "web", "device_id": "chromium", "source": "job",
                                                       "flows": [jf[plain["tc_id"]]["web_file"]]})
    assert r.status_code == 200, r.text
    run = wait_run(client, r.json()["id"])
    assert run["status"] == "passed" and run["suite_dir"].endswith("/suite")
    assert client.post(f"/api/jobs/{job_id}/runs", json={"platform": "web", "device_id": "chromium", "source": "job",
                                                          "flows": ["share-flow-v2/nope.yaml"]}).status_code == 400
    home = next(j for j in client.get("/api/jobs").json() if j["id"] == job_id)
    assert home["results"] == {"cases": home["results"]["cases"], "passed": len(written), "failed": 0} and home["results"]["cases"] > 0

    # Retrying step 7 re-verifies nothing that passed; picking fewer cases and writing starts at step 6
    client.post(f"/api/jobs/{job_id}/steps/s7_verify/retry")
    job = wait_for(client, job_id)
    assert job["status"] == "done"
    from app.db import session
    from app.db.models import JobStep
    from sqlmodel import select

    with session() as ss:  # like a job from before M5: step 5 was skipped
        st = ss.exec(select(JobStep).where(JobStep.job_id == job_id, JobStep.step_key == "s5_ids")).one()
        st.status = "skipped"
        ss.add(st)
        ss.commit()
    r = client.put(f"/api/jobs/{job_id}/generated/selection", json={"tc_ids": pick[:1], "write": True})
    assert r.json() == {"tc_ids": pick[:1], "started": True}
    job = wait_for(client, job_id)
    assert job["status"] == "done" and len(client.get(f"/api/jobs/{job_id}/generated").json()["flows"]) == 1
    assert next(s for s in job["steps"] if s["key"] == "s5_ids")["status"] == "done"


def test_step_7_blocks_missing_ids_and_labels_flows_that_keep_failing(client, sample_pdf, monkeypatch):
    from app.agents import fake
    from app.config import get_settings
    from app.engine.steps import s7_verify

    monkeypatch.setattr(get_settings(), "flows_tries", 2)
    calls = []

    def stubborn(prompt, user, call_tool):  # the fixer changes nothing, so the flow keeps failing
        if prompt == "s7_fix_flow":
            calls.append(prompt)
            return "No change"
        return fake.agent(prompt, user, call_tool)

    from app.agents import claude

    claude.set_fake_agent(stubborn)
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    add_template_case(client, job_id, "Offline banner shows")  # needs an ID the app lacks: no flow
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    job = wait_for(client, job_id)
    assert job["status"] == "done"
    flows = client.get(f"/api/jobs/{job_id}/generated").json()["flows"]
    bad = next(f for f in flows if fake.flaky(f["title"]) and not fake.needs_new_id(f["title"]))
    assert bad["state"] == "blocked" and bad["blocked_reason"] == "environment"  # fake label
    assert bad["platform_results"]["web"]["tries"] == 2 and len(calls) == 2
    assert "blocked: 1 environment" in next(s for s in job["steps"] if s["key"] == "s7_verify")["summary"]

    # An error naming an ID step 5 found missing blocks at once, without a fix
    assert s7_verify._missing_id_in("Element not found: Id matching regex: sf_offline_banner", job_id) == "sf_offline_banner"
    assert s7_verify._missing_id_in("Element not found: Id matching regex: share_button", job_id) is None


def test_step_7_puts_back_a_fix_that_drops_the_end_state_check(client, sample_pdf, monkeypatch):
    from app.agents import claude, fake
    from app.config import get_settings
    from app.engine.steps import s7_verify

    monkeypatch.setattr(get_settings(), "flows_tries", 2)
    monkeypatch.setattr(s7_verify, "_ids_in_code", lambda job_id: _AllIds())
    gutted = []

    def gutting(prompt, user, call_tool):  # "fixes" the flow by checking something else at the end, so it passes
        if prompt == "s7_fix_flow":
            rel = re.search(r"^Flow file: (\S+)", user, re.M).group(1)
            text = call_tool("read_file", {"path": rel}).replace("# FAKE_FAIL\n", "")
            for sid in s7_verify.end_checks(text):
                text = text.replace(f"id: {sid}\n", "id: share_literal_title\n")  # a real ID, not the end state
            gutted.append(rel)
            call_tool("write_file", {"path": rel, "content": text})
            return "Checked another field"
        return fake.agent(prompt, user, call_tool)

    claude.set_fake_agent(gutting)
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    job = wait_for(client, job_id)
    bad = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if fake.flaky(f["title"]))
    assert len(gutted) == 2 and bad["state"] == "blocked"  # never passed on the gutted flow
    text = (get_settings().job_dir(job_id) / "suite" / bad["path"]).read_text()
    assert "# FAKE_FAIL" in text and "share_literal_title" not in text  # put back
    events = [e["message"] for e in client.get(f"/api/jobs/{job_id}/events").json()]
    assert any("the fix stopped checking" in m and "so it was put back" in m for m in events)


class _AllIds(dict):
    """Every ID is in the app code."""

    def __missing__(self, key):
        return "lib/ids.dart:1"

    def __contains__(self, key):
        return True


def test_a_missing_id_block_naming_an_id_the_app_has_is_test_data(monkeypatch):
    from app.engine.steps import s7_verify

    monkeypatch.setattr(s7_verify, "_ids_in_code", lambda job_id: {"share_opted_out_banner": "lib/ids.dart:12"})
    said = {"status": "blocked", "cause": "missing_id", "reason": "share_opted_out_banner does not exist in the app"}
    out = s7_verify.checked_block(said, "j")
    assert out["cause"] == "test_data" and "share_opted_out_banner is in the app code (lib/ids.dart:12)" in out["reason"]
    assert s7_verify.checked_block({**said, "reason": "share_new_thing has no ID"}, "j")["cause"] == "missing_id"
    assert s7_verify.checked_block({**said, "cause": "app_bug"}, "j")["cause"] == "app_bug"
    flow = "appId: x\n---\n- tapOn:\n    id: a_b\n- extendedWaitUntil:\n    visible:\n      id: c_d\n    timeout: 1\n" \
           "- assertNotVisible:\n    id: e_f\n- takeScreenshot: end\n"
    assert s7_verify.end_checks(flow) == {"c_d", "e_f"}


def test_code_path_setting_and_selection_validation(client, sample_pdf):
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    assert client.get(f"/api/jobs/{job_id}/ids").json()["code_path_from"] == "config"
    assert client.patch(f"/api/jobs/{job_id}/code-path", json={"code_path": "../etc"}).status_code == 400
    assert client.patch(f"/api/jobs/{job_id}/code-path", json={"code_path": "lib/nope"}).status_code == 400
    assert client.patch(f"/api/jobs/{job_id}/code-path", json={"code_path": "lib/share/"}).json()["code_path"] == "lib/share"
    ids = client.get(f"/api/jobs/{job_id}/ids").json()
    assert ids["code_path"] == "lib/share" and ids["code_path_from"] == "job"
    assert client.put(f"/api/jobs/{job_id}/generated/selection", json={"tc_ids": [], "write": True}).status_code == 400


def test_old_database_gets_new_columns(tmp_path, monkeypatch):
    """A data folder from before the rename to Sentinel: TESTPILOT_DATA_DIR and its testpilot.db still work."""
    from app import config, db

    data = tmp_path / "olddata"
    data.mkdir()
    con = sqlite3.connect(data / "testpilot.db")
    con.execute("CREATE TABLE run (id INTEGER PRIMARY KEY, job_id VARCHAR NOT NULL, platform VARCHAR NOT NULL)")
    con.execute("INSERT INTO run (id, job_id, platform) VALUES (1, 'j_1', 'ios')")
    con.commit()
    con.close()
    monkeypatch.delenv("SENTINEL_DATA_DIR", raising=False)
    monkeypatch.setenv("TESTPILOT_DATA_DIR", str(data))
    config.get_settings.cache_clear()
    assert config.get_settings().db_path == data / "testpilot.db"
    db.reset_engine()
    db.get_engine()
    cols = [r[1] for r in sqlite3.connect(data / "testpilot.db").execute("PRAGMA table_info(run)")]
    assert "suite_dir" in cols and "headless" in cols
    row = sqlite3.connect(data / "testpilot.db").execute("SELECT platform, headless, suite_dir FROM run").fetchone()
    assert row == ("ios", 0, None)
    assert not (data / "sentinel.db").exists()
    db.reset_engine()


def test_new_names_win_over_the_old_ones(tmp_path, monkeypatch):
    """SENTINEL_* is read first, then TESTPILOT_*; a new data folder gets sentinel.db."""
    from app import config

    monkeypatch.setenv("TESTPILOT_MAESTRO", "/old/maestro")
    monkeypatch.delenv("SENTINEL_MAESTRO", raising=False)
    assert config.env("MAESTRO") == "/old/maestro"
    monkeypatch.setenv("SENTINEL_MAESTRO", "/new/maestro")
    assert config.env("MAESTRO") == "/new/maestro"
    monkeypatch.delenv("SENTINEL_MAESTRO")
    monkeypatch.delenv("TESTPILOT_MAESTRO")
    assert config.env("MAESTRO") is None
    monkeypatch.setenv("SENTINEL_DATA_DIR", str(tmp_path / "fresh"))
    config.get_settings.cache_clear()
    assert config.get_settings().db_path == tmp_path / "fresh" / "sentinel.db"
    config.get_settings.cache_clear()


def test_step_7_skips_runs_when_a_subflow_is_broken(client, sample_pdf):
    """A subflow another case's fix broke fails every run the same way: blocked as lint, before any device run."""
    from app.config import get_settings
    from app.db import session
    from app.db.models import Flow

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    flow = client.get(f"/api/jobs/{job_id}/generated").json()["flows"][0]
    with session() as s:  # not checked yet, so step 7 takes it
        row = s.get(Flow, flow["id"])
        row.state = "ready"
        s.add(row)
        s.commit()
    suite = get_settings().job_dir(job_id) / "suite"
    path = suite / flow["path"]
    (path.parent / "subflows" / "broken.yaml").write_text("---\n- tapOn: { id: a_b }\n")
    path.write_text(path.read_text().replace("---\n", "---\n- runFlow: subflows/broken.yaml\n", 1))
    runs_before = len(client.get(f"/api/jobs/{job_id}/runs").json())

    client.post(f"/api/jobs/{job_id}/steps/s7_verify/retry")
    wait_for(client, job_id)
    after = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["tc_id"] == flow["tc_id"])
    assert after["state"] == "blocked" and after["blocked_reason"] == "lint"
    assert "Fails lint before any run: Subflow subflows/broken.yaml: The config section is missing" in after["last_error"]
    runs = client.get(f"/api/jobs/{job_id}/runs").json()  # newest first
    assert not any(flow["path"] in r["flows"] for r in runs[: len(runs) - runs_before])


def test_lint_rejects_ids_the_app_does_not_have():
    from app.maestro import lint, semantics

    known = semantics.IdSet(semantics.parse_id_list(
        "semantics_id\nshare_step_select_recipient\nshare_recent_{index}\nshare_opted_out_notice\n", "ids.csv"))
    kw = {"tc_id": "TC-SF-014", "feature_key": "SF", "requirement_ids": ["REQ-SF-03"], "known_ids": known}
    assert lint.errors(lint.lint_text(GOOD, **kw)) == []  # share_recent_0 fills the pattern
    assert lint.errors(lint.lint_text(GOOD.replace("share_recent_0", '"share_recent_${RECENT_INDEX || 0}"'), **kw)) == []
    errs = lint.errors(lint.lint_text(GOOD.replace("share_opted_out_notice", "share_opted_out_banner"), **kw))
    assert [e.rule for e in errs] == [9] and "id share_opted_out_banner is not one of the app's semantics IDs" in errs[0].message
    assert "closest: share_opted_out_notice" in errs[0].message
    assert lint.errors(lint.lint_text(GOOD.replace("share_opted_out_notice", "made_up"), **{**kw, "known_ids": None})) == []


def test_id_list_formats():
    from app.maestro import semantics

    csv = semantics.parse_id_list(semantics.ID_LIST_TEMPLATE, "ids.csv")
    assert [i.id for i in csv] == ["commwiz_share_recipient_continue", "commwiz_share_recent_recipient_{index}"]
    assert csv[1].pattern and csv[0].doc == "Confirm Recipient · Continue button" and csv[0].file == semantics.UPLOADED
    js = semantics.parse_id_list('{"ids": ["a_b", {"semantics_id": "c_d", "screen": "S"}]}', "ids.json")
    assert [(i.id, i.doc) for i in js] == [("a_b", ""), ("c_d", "S")]
    assert [i.id for i in semantics.parse_id_list("a_b\n# note\nc_d  # trailing\na_b\n", "ids.txt")] == ["a_b", "c_d"]
    for text, name, msg in [("name,screen\nx,y\n", "ids.csv", "semantics_id column"), ("not json", "ids.json", "not valid JSON"),
                            ("has space\n", "ids.txt", "don't look like semantics IDs"), ("# only\n", "ids.txt", "No IDs")]:
        with pytest.raises(semantics.IdListError, match=msg):
            semantics.parse_id_list(text, name)


def test_upload_id_list(client, sample_pdf):
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    assert client.get("/api/semantics-ids/template").text.startswith("semantics_id,screen,element\n")
    r = client.post(f"/api/jobs/{job_id}/semantics-ids", files={"file": ("ids.txt", b"has space\n", "text/plain")})
    assert r.status_code == 400 and "don't look like" in r.json()["detail"]
    r = client.post(f"/api/jobs/{job_id}/semantics-ids", files={"file": ("ids.csv", b"semantics_id\nsf_extra_banner\nshare_button\n", "text/csv")})
    assert r.status_code == 200 and r.json()["uploaded"] == 2 and r.json()["uploaded_file"] == "ids.csv"
    src = client.get(f"/api/jobs/{job_id}/ids").json()["sources"]
    assert src["repo_found"] and src["total"] == src["code"] + 1  # share_button is in the code already
    r = client.post(f"/api/jobs/{job_id}/semantics-ids", files={"file": ("ids.json", b'["sf_other"]', "application/json")})
    assert r.json()["uploaded"] == 1 and r.json()["uploaded_file"] == "ids.json"  # replaces the earlier list
    from app.engine.steps.s5_ids import id_set

    known = id_set(job_id)
    assert "sf_other" in known and "share_button" in known and "sf_extra_banner" not in known


def test_step_7_waits_for_flow_approval(client, sample_pdf, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "flows_review", True)
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    job = wait_for(client, job_id)
    steps = {s["key"]: s for s in job["steps"]}
    assert job["status"] == "waiting" and steps["s7_verify"]["status"] == "waiting"
    gen = client.get(f"/api/jobs/{job_id}/generated").json()
    assert gen["review"] == {"required": True, "waiting": True}
    assert all(f["state"] == "ready" and f["approved_at"] is None for f in gen["flows"])
    assert all(f["unknown_ids"] == [] for f in gen["flows"])
    keep, drop = gen["flows"][0]["tc_id"], [f["tc_id"] for f in gen["flows"][1:]]
    assert client.post(f"/api/jobs/{job_id}/generated/approve", json={"tc_ids": []}).status_code == 400

    # a flow whose YAML uses an ID the app doesn't have is shown as such and can't be approved
    other = gen["flows"][1]
    path = get_settings().job_dir(job_id) / "suite" / other["path"]
    original = path.read_text()
    path.write_text(original.replace("id: share_button", "id: share_made_up", 1))
    shown = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["tc_id"] == other["tc_id"])
    assert shown["unknown_ids"] == ["share_made_up"]
    r = client.post(f"/api/jobs/{job_id}/generated/approve", json={"tc_ids": [keep, other["tc_id"]]})
    assert r.status_code == 400 and other["tc_id"] in r.json()["detail"]
    path.write_text(original)
    r = client.post(f"/api/jobs/{job_id}/generated/approve", json={"tc_ids": [keep]}).json()
    assert r == {"approved": [keep], "dropped": sorted(drop), "resumed": True}
    job = wait_for(client, job_id)
    assert job["status"] == "done", [(s["key"], s["error"]) for s in job["steps"] if s["error"]]
    gen = client.get(f"/api/jobs/{job_id}/generated").json()
    assert [f["tc_id"] for f in gen["flows"]] == [keep] and gen["flows"][0]["approved_at"]
    assert gen["flows"][0]["state"] == "passed" and not any(c["selected"] for c in gen["candidates"] if c["tc_id"] in drop)


def test_lint_keeps_the_app_running_between_cases(tmp_path):
    """Rule 10: a flow starts with its group's start subflow and restarts the app only when tagged fresh-app."""
    from app.maestro import lint

    (tmp_path / "subflows").mkdir()
    (tmp_path / "subflows" / "open_share_sheet.yaml").write_text("appId: ${APP_ID}\n---\n- launchApp:\n    stopApp: true\n")
    group = tmp_path / "share-flow"
    (group / "subflows").mkdir(parents=True)
    start = group / "subflows" / "start.yaml"
    start.write_text("appId: ${APP_ID}\n---\n- launchApp:\n    stopApp: false\n- runFlow:\n    when:\n      notVisible:\n"
                     "        id: share_step_select_recipient\n    commands:\n      - runFlow: ../../subflows/open_share_sheet.yaml\n")
    flow = group / "tc_sf_014.yaml"
    kw = {"tc_id": "TC-SF-014", "feature_key": "SF", "requirement_ids": ["REQ-SF-03"]}
    good = GOOD.replace("- runFlow: ../subflows/open_share_sheet.yaml", "- runFlow: subflows/start.yaml")
    flow.write_text(good)
    assert lint.errors(lint.lint_file(flow, **kw)) == []
    assert lint.errors(lint.lint_file(start, subflow=True)) == []

    flow.write_text(GOOD)  # starts with the suite's subflow, which relaunches the app
    assert [e.rule for e in lint.errors(lint.lint_file(flow, **kw))] == [10]
    flow.write_text(good.replace("- tapOn: { id: share_recent_0 }", "- runFlow: ../subflows/open_share_sheet.yaml\n- tapOn: { id: share_recent_0 }"))
    errs = lint.errors(lint.lint_file(flow, **kw))
    assert [e.rule for e in errs] == [10] and "launchApp in ../subflows/open_share_sheet.yaml" in errs[0].message
    flow.write_text(good.replace("- tapOn: { id: share_recent_0 }", "- stopApp\n- tapOn: { id: share_recent_0 }"))
    assert [e.rule for e in lint.errors(lint.lint_file(flow, **kw))] == [10]
    flow.write_text(GOOD.replace("REQ-SF-03]", "REQ-SF-03, fresh-app]"))  # needs a fresh start: allowed
    assert lint.errors(lint.lint_file(flow, **kw)) == []

    start.write_text("appId: ${APP_ID}\n---\n- launchApp\n")  # a start subflow that always relaunches
    flow.write_text(good)
    errs = lint.errors(lint.lint_file(flow, **kw))
    assert [e.rule for e in errs] == [10] and errs[0].message.startswith("Subflow subflows/start.yaml: A start subflow begins")


def test_shared_suite_groups_runs_and_commits(client, sample_pdf):
    """Passed flows from every job join the suite in their feature group's folder, with suite files."""
    import yaml as _yaml

    from app.config import get_settings
    from tests.test_runs import wait_run

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    plan = client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]
    tpl = next(c for c in plan if "template" in c["title"].lower())
    client.patch(f"/api/testcases/{tpl['id']}", json={"group": "Templates"})
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    job = wait_for(client, job_id)
    assert job["status"] == "done", [(s["key"], s["error"]) for s in job["steps"] if s["error"]]
    flows = {f["tc_id"]: f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"]}
    assert flows[tpl["tc_id"]]["path"].startswith("templates/") and all(f["state"] == "passed" for f in flows.values())

    suite = client.get("/api/suite").json()
    groups = {g["slug"]: g for g in suite["groups"]}
    assert "templates" in groups and [f["tc_id"] for f in groups["templates"]["flows"]] == [tpl["tc_id"]]
    root = Path(suite["root"])
    assert (root / "templates" / "subflows" / "start.yaml").exists() and (root / "subflows").is_dir()
    cfg = _yaml.safe_load((root / "templates" / "_suite.yaml").read_text())
    assert cfg["flows"] == ["tc_*.yaml"] and cfg["executionOrder"]["continueOnFailure"] and "sends-message" in cfg["excludeTags"]
    top = _yaml.safe_load((root / "testpilot_suite.yaml").read_text())
    assert sorted(top["flows"]) == sorted(f"{s}/tc_*.yaml" for s in groups)

    r = client.post("/api/suite/runs", json={"platform": "web", "device_id": "chromium", "groups": ["templates"]})
    assert r.status_code == 200, r.text
    run = wait_run(client, r.json()["id"])
    assert run["status"] == "passed" and run["flows"] == [groups["templates"]["flows"][0]["web_file"]]
    assert [x["id"] for x in client.get("/api/suite/runs").json()] == [run["id"]]
    assert client.post("/api/suite/runs", json={"platform": "web", "device_id": "chromium", "groups": ["nope"]}).status_code == 400
    assert "suite" not in [j["id"] for j in client.get("/api/jobs").json()]

    out = client.post("/api/suite/commit").json()
    repo = get_settings().app_repo_path
    tree = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "--name-only", "testpilot/suite"],
                          capture_output=True, text=True).stdout
    assert out["branch"] == "testpilot/suite" and "Maestro/testpilot_suite.yaml" in tree
    assert f"Maestro/{flows[tpl['tc_id']]['path']}" in tree and "Maestro/templates/_suite.yaml" in tree


def test_delete_job_removes_rows_files_worktree_and_suite_flows_but_keeps_its_branch(client, sample_pdf):
    """A finished job is deleted with everything it made except its local branch; a running one can't be."""
    from app.config import get_settings

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    job = wait_for(client, job_id)
    assert job["status"] == "done", [(s["key"], s["error"]) for s in job["steps"] if s["error"]]
    st = get_settings()
    assert any(f["job_id"] == job_id for g in client.get("/api/suite").json()["groups"] for f in g["flows"])

    pre = client.get(f"/api/jobs/{job_id}/delete").json()
    assert pre["blocked"] is None and pre["flows"] > 0 and pre["suite_flows"] > 0 and pre["runs"] > 0
    branch = pre["branch"]
    assert branch and branch.startswith("testpilot/") and pre["worktree"]

    out = client.delete(f"/api/jobs/{job_id}")
    assert out.status_code == 200, out.text
    assert client.get(f"/api/jobs/{job_id}").status_code == 404
    assert job_id not in [j["id"] for j in client.get("/api/jobs").json()]
    assert not (st.data_dir / "jobs" / job_id).exists() and not (st.data_dir / "worktrees" / job_id).exists()
    assert not any(f["job_id"] == job_id for g in client.get("/api/suite").json()["groups"] for f in g["flows"])
    repo = st.app_repo_path
    assert subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"]).returncode == 0
    assert str(st.data_dir / "worktrees" / job_id) not in subprocess.run(
        ["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True).stdout
    with sqlite3.connect(st.db_path) as db:
        for table in ("jobstep", "event", "flow", "run", "testcaseversion", "input", "llmcall"):
            assert db.execute(f"select count(*) from {table} where job_id = ?", (job_id,)).fetchone()[0] == 0, table

    assert client.delete(f"/api/jobs/{job_id}").status_code == 404
    assert client.delete("/api/jobs/suite").status_code == 400


def test_delete_job_refuses_while_a_step_is_working(client, monkeypatch):
    from app.engine.steps import stubs

    monkeypatch.setattr(stubs, "DRY_RUN_DELAY", 0.5)
    job_id = client.post("/api/jobs", data={"name": "Busy", "app": "common", "environment": "dev", "dry_run": "true"}).json()["id"]
    r = client.delete(f"/api/jobs/{job_id}")
    assert r.status_code == 409 and "Cancel the job first" in r.json()["detail"]
    assert client.get(f"/api/jobs/{job_id}/delete").json()["blocked"]
    client.post(f"/api/jobs/{job_id}/cancel")
    wait_for(client, job_id)
    assert client.delete(f"/api/jobs/{job_id}").status_code == 200


def test_readable_flow_steps_nest_bodies_keep_comments_and_mark_ids():
    from app.maestro import readable

    text = """# What it checks: the name stays editable
appId: ${APP_ID}
name: "TC-1: name"
tags:
  - sends-message
---
- runFlow: subflows/start.yaml   # reach the entry screen
- extendedWaitUntil:
    visible:
      id: form
    timeout: 15000
# Maestro can't type here, so skip
- assertNotVisible:
    id: change_recipient
- runFlow:
    when:
      true: ${maestro.platform != 'web'}
    commands:
      # phone only
      - tapOn: "Share"
      - inputText: "9"
- takeScreenshot: tc_1
"""
    r = readable.read(text)
    assert r["error"] is None
    assert r["header"]["tags"] == ["sends-message"] and r["header"]["about"] == "What it checks: the name stays editable"
    s = r["steps"]
    assert [x["kind"] for x in s] == ["flow", "wait", "note", "check", "flow", "evidence"]
    assert s[0]["file"] == "subflows/start.yaml" and s[0]["note"] == "reach the entry screen" and s[0]["line"] == 7
    assert s[1]["text"] == "Wait up to 15s for [[form]] to appear"
    assert s[2]["text"] == "Maestro can't type here, so skip"
    assert s[3]["text"] == "Check [[change_recipient]] is NOT shown"
    assert s[4]["text"] == "If not on web, do these steps"
    assert [c["text"] for c in s[4]["children"]] == ["phone only", 'Tap text "Share"', 'Type "9"']
    assert readable.ids_in(s) == ["form", "change_recipient"]
    assert readable.resolve("grp/subflows/start.yaml", "../../subflows/open.yaml") == "subflows/open.yaml"
    assert readable.read("---\n- tapOn: [\n")["error"]


def test_flows_tab_shows_the_suite_tree_a_flow_beside_its_case_and_approves_one_at_a_time(client, sample_pdf, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "flows_review", True)
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    assert wait_for(client, job_id)["status"] == "waiting"

    tree = client.get(f"/api/jobs/{job_id}/suite").json()
    assert tree["exists"] and tree["summary"]["flows"] >= 2 and tree["summary"]["to_review"] == tree["summary"]["flows"]
    mine = [n for n in tree["tree"] if n["mine"]]
    assert mine and tree["tree"][: len(mine)] == mine  # the job's folders first
    flows = [c for n in mine for c in n["children"] if c.get("role") == "flow"]
    assert flows and all(f["tc_id"] and f["state"] == "ready" and not f["approved"] and f["picked"] for f in flows)

    f = client.get(f"/api/jobs/{job_id}/suite/file", params={"path": flows[0]["path"]}).json()
    assert f["role"] == "flow" and f["case"]["tc_id"] == flows[0]["tc_id"] and f["case"]["steps"]
    assert f["steps"] and f["flow"]["tc_id"] == flows[0]["tc_id"] and f["flow"]["problem"] is None
    assert f["ids"] and all(v["known"] for v in f["ids"].values())
    sub = next(s["file"] for s in f["steps"] if s["file"])
    used = client.get(f"/api/jobs/{job_id}/suite/file", params={"path": sub}).json()
    assert used["role"] == "subflow" and flows[0]["path"] in used["used_by"]
    assert client.get(f"/api/jobs/{job_id}/suite/file", params={"path": "../../sentinel.db"}).status_code == 404

    # approve one, undo, approve again; a flow using an ID the app doesn't have can't be approved
    t0 = flows[0]["tc_id"]
    assert client.post(f"/api/jobs/{job_id}/generated/review", json={"tc_id": t0}).json()["approved_at"]
    assert client.post(f"/api/jobs/{job_id}/generated/review", json={"tc_id": t0, "approved": False}).json()["approved_at"] is None
    client.post(f"/api/jobs/{job_id}/generated/review", json={"tc_id": t0})
    other = flows[1]
    path = get_settings().job_dir(job_id) / "suite" / other["path"]
    original = path.read_text()
    path.write_text(original.replace("id: share_button", "id: share_made_up", 1))
    r = client.post(f"/api/jobs/{job_id}/generated/review", json={"tc_id": other["tc_id"]})
    assert r.status_code == 400 and "doesn't have" in r.json()["detail"]
    bad = client.get(f"/api/jobs/{job_id}/suite/file", params={"path": other["path"]}).json()
    assert bad["ids"]["share_made_up"]["known"] is False and bad["flow"]["problem"]
    path.write_text(original)
    s = client.get(f"/api/jobs/{job_id}/suite").json()["summary"]
    assert s["approved"] == 1 and s["to_review"] == s["flows"] - 1
    assert wait_for(client, job_id)["status"] == "waiting"  # approving one at a time doesn't start step 7


def test_case_steps_map_to_flow_commands_by_comments_or_by_ids_and_words():
    from app.maestro import casemap, readable

    guessed = readable.read("""appId: x
---
- runFlow: subflows/start.yaml
- tapOn:
    id: shop_add_recipient_button
- tapOn:
    id: shop_recipient_phone_field
- extendedWaitUntil:
    notVisible:
      id: shop_live_lookup_loader
    timeout: 15000
- assertNotVisible:
    id: shop_confirm_recipient_form
- takeScreenshot: x
""")
    case = ["RUN [open_share_sheet]", "TAP id: shop_add_recipient_button", "TAP id: shop_recipient_phone_field",
            'TYPE "${R_PHONE}"', "WAIT until id: shop_live_lookup_loader is gone", "NOT_SEE id: shop_confirm_recipient_form"]
    m = casemap.link(case, guessed["steps"])
    assert m["by"] == "guess"
    assert [c["lines"] for c in m["cases"]] == [[3], [4], [6], [], [8], [12]]  # step 4 (typing) isn't in the flow
    assert m["helps"] == {14: 6}  # the screenshot after the last check

    marked = readable.read("""appId: x
---
# Step 1: Open the share sheet
- runFlow: subflows/start.yaml
# Step 2: Type 9
- tapOn:
    id: a_field
- inputText: "9"
# Step 3: not automated: needs a second phone
""")
    m = casemap.link(["Open the share sheet", "Type 9", "Recipient replies"], marked["steps"])
    assert m["by"] == "comments"
    assert [c["lines"] for c in m["cases"]] == [[4], [6, 8], []]
    assert m["cases"][2]["note"] == "needs a second phone"


def test_scan_sees_uncommitted_ids_files_but_not_ignored_ones_and_reads_label_prefixes(tmp_path):
    from app.maestro import semantics

    repo = tmp_path / "app"
    (repo / "lib" / "chat").mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    (repo / ".gitignore").write_text("build/\n")
    (repo / "lib" / "chat" / "chat_semantics_ids.dart").write_text(
        "class ChatSemanticsIds {\n  static const String _p = 'chat';\n"
        "  static const String send = '${_p}_send';\n"
        "  /// Prefix for each filter chip: `chat_filter_all`, `chat_filter_opted_out`.\n"
        "  static const String filterChipPrefix = '${_p}_filter';\n}\n")  # never committed
    (repo / "build").mkdir()
    (repo / "build" / "old_semantics_ids.dart").write_text("class OldSemanticsIds {\n  static const String gone = 'old_gone';\n}\n")
    files, ids = semantics.scan(repo, "")
    assert [f.class_name for f in files] == ["ChatSemanticsIds"]  # the untracked file is read, the ignored one isn't
    s = semantics.IdSet(ids)
    assert "chat_send" in s and "chat_filter_opted_out" in s and "chat_filter_all" in s
    assert "chat_filter" not in s and "old_gone" not in s


def test_step5_asks_again_for_cases_the_batch_reply_skipped(client, sample_pdf, monkeypatch):
    from app.agents import fake

    real = fake._ids
    skipped = []

    def forgetful(user: str) -> dict:  # like a small local model: the batch reply drops its last case
        out = real(user)
        if "Test cases (" in user and len(out["cases"]) > 1:
            skipped.append(out["cases"].pop()["tc_id"])
        return out

    monkeypatch.setattr(fake, "_ids", forgetful)
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    job = wait_for(client, job_id)
    steps = {s["key"]: s for s in job["steps"]}
    assert skipped and steps["s5_ids"]["status"] == "done", steps["s5_ids"]["error"]
    msgs = [e["message"] for e in client.get(f"/api/jobs/{job_id}/events?after=0").json()]
    assert any("asking again" in m and skipped[0] in m for m in msgs)


def test_lint_rejects_another_cases_id_in_tags_and_screenshot_names():
    from app.maestro import lint

    flow = ("appId: ${APP_ID}\nname: \"Commwiz_Sanity_16: New number\"\ntags:\n  - CSTTCO\n  - Commwiz_Sanity_16\n  - TC-CSF-016\n---\n"
            "- assertVisible:\n    id: a\n- takeScreenshot: tc_csf_016\n")
    msgs = [i.message for i in lint.lint_text(flow, tc_id="Commwiz_Sanity_16", feature_key="CSTTCO")]
    assert any("tags hold TC-CSF-016" in m for m in msgs)
    assert any("takeScreenshot tc_csf_016 names another case: use commwiz_sanity_16" in m for m in msgs)
    ok = flow.replace("  - TC-CSF-016\n", "").replace("tc_csf_016", "commwiz_sanity_16")
    assert not [i for i in lint.lint_text(ok, tc_id="Commwiz_Sanity_16", feature_key="CSTTCO") if i.rule == 2]


def test_a_flow_that_fails_in_the_suite_but_passes_alone_is_passed_with_a_note_not_fixed(client, sample_pdf, monkeypatch):
    """A flow before it can leave the app in the wrong state: the failure is re-run on its own before any AI fix."""
    from app.agents import claude, fake
    from app.engine.steps import s7_verify

    fixes = []

    def no_fix(prompt, user, call_tool):
        if prompt == "s7_fix_flow":
            fixes.append(prompt)
        return fake.agent(prompt, user, call_tool)

    claude.set_fake_agent(no_fix)
    real = s7_verify.suite_run

    async def suite_fails_it(ctx, root, dev, files, source="s7_verify"):  # every flow fails in the suite run only
        run, results = await real(ctx, root, dev, files, source)
        if source == s7_verify.SUITE_SOURCE:
            for r in results.values():
                r.status, r.error = "failed", "Element not found: left on the wrong screen"
        return run, results

    monkeypatch.setattr(s7_verify, "suite_run", suite_fails_it)
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    job = wait_for(client, job_id)
    flows = client.get(f"/api/jobs/{job_id}/generated").json()["flows"]
    plain = [f for f in flows if f["state"] == "passed"]
    assert plain and not fixes and all(f["attempts"] == 0 for f in plain)
    assert all("passed on its own" in f["platform_results"]["web"]["note"] for f in plain)
    events = [e["message"] for e in client.get(f"/api/jobs/{job_id}/events").json()]
    assert any("failed in the suite run but passed on its own" in m for m in events)
    assert "0% passed in the suite run" in next(s for s in job["steps"] if s["key"] == "s7_verify")["summary"]


def _failed_manual_run(client, job_id: str, flow: dict) -> tuple[dict, dict]:
    """Breaks a passed flow (the fake Maestro fails a file holding FAKE_FAIL), runs it from the Runs tab, and
    returns the run and its failed result."""
    from app.config import get_settings
    from tests.test_runs import wait_run

    p = get_settings().job_dir(job_id) / "suite" / flow["path"]
    p.write_text(p.read_text().replace("---\n", "---\n# FAKE_FAIL\n", 1))
    r = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "web", "device_id": "chromium", "source": "job",
                                                       "flows": [flow["web_path"]]})
    run = wait_run(client, r.json()["id"])
    assert run["status"] == "failed"
    res = next(x for x in client.get(f"/api/runs/{run['id']}").json()["results"] if x["status"] == "failed")
    return run, res


def _wait_fix(client, item_id: int, timeout: float = 30) -> dict:
    import time

    t0 = time.time()
    while time.time() - t0 < timeout:
        item = next(i for i in client.get("/api/fixes").json() if i["id"] == item_id)
        if item["status"] not in ("queued", "running"):
            return item
        time.sleep(0.2)
    raise AssertionError(f"fix {item_id} still {item['status']}")


def test_fix_with_ai_on_a_failed_run_result_fixes_it_or_leaves_it_alone(client, sample_pdf):
    from app.agents import claude, fake
    from app.config import get_settings

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    flow = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["state"] == "passed")
    path = get_settings().job_dir(job_id) / "suite" / flow["path"]

    # 1. It still fails on its own: the AI fixes it (the fake fixer removes the marker), then it passes twice alone
    run, res = _failed_manual_run(client, job_id, flow)
    r = client.post(f"/api/run-results/{res['id']}/fix")
    assert r.status_code == 200, r.text
    assert client.post(f"/api/run-results/{res['id']}/fix").status_code in (200, 409)  # no second open item for it
    item = _wait_fix(client, r.json()["id"])
    assert item["status"] == "fixed" and item["tries"] == 1 and len(item["run_ids"]) == 3, item
    assert "FAKE_FAIL" not in path.read_text()
    assert client.get(f"/api/fixes?run_id={run['id']}").json()[0]["id"] == item["id"]

    # 2. It passes on its own (the failure came from the run, not the flow): nothing is changed, no AI fix
    run, res = _failed_manual_run(client, job_id, flow)
    path.write_text(path.read_text().replace("# FAKE_FAIL\n", ""))
    before = path.read_text()
    item = _wait_fix(client, client.post(f"/api/run-results/{res['id']}/fix").json()["id"])
    assert item["status"] == "not_reproduced" and item["tries"] == 0 and path.read_text() == before

    # 3. The AI can't fix it: blocked with a cause, and the flow is put back exactly as it was
    monkey = lambda prompt, user, call_tool: "No change" if prompt == "s7_fix_flow" else fake.agent(prompt, user, call_tool)  # noqa: E731
    claude.set_fake_agent(monkey)
    try:
        run, res = _failed_manual_run(client, job_id, flow)
        broken = path.read_text()
        item = _wait_fix(client, client.post(f"/api/run-results/{res['id']}/fix").json()["id"], timeout=60)
    finally:
        claude.set_fake_agent(fake.agent)
    assert item["status"] == "blocked" and item["cause"] and "The flow is as it was" in item["reason"]
    assert path.read_text() == broken
    assert next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["id"] == flow["id"])["state"] == "passed"

    # A passed result, or a flow from the app repo's own suite, can't be queued
    ok = next((x for x in client.get(f"/api/runs/{run['id']}").json()["results"] if x["status"] == "passed"), None)
    if ok:
        assert client.post(f"/api/run-results/{ok['id']}/fix").status_code == 400
    assert client.post("/api/run-results/999999/fix").status_code == 404


def test_a_suite_page_result_maps_back_to_the_job_flow_that_wrote_it(client, sample_pdf):
    from app.api.fixes import flow_for_result
    from app.db import session
    from app.db.models import Run, RunResult
    from tests.test_runs import wait_run

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    passed = {f["id"]: f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["state"] == "passed"}
    r = client.post("/api/suite/runs", json={"platform": "web", "device_id": "chromium"})
    assert r.status_code == 200, r.text
    wait_run(client, r.json()["id"])
    with session() as s:
        run = s.get(Run, r.json()["id"])
        results = s.exec(__import__("sqlmodel").select(RunResult).where(RunResult.run_id == run.id)).all()
    assert results and all(flow_for_result(run, x).id in passed for x in results)


def test_pause_keeps_what_passed_and_continue_runs_only_the_rest(client, sample_pdf, monkeypatch):
    from app.agents import fake
    from app.engine.steps import s7_verify

    real = s7_verify.suite_run
    paused_once, armed = [], []

    async def pause_after_first_suite_run(ctx, root, dev, files, source="s7_verify"):
        out = await real(ctx, root, dev, files, source)
        if armed and source == s7_verify.SUITE_SOURCE and not paused_once:  # the user clicks Pause during the first suite run
            paused_once.append(files)
            ctx.pause_flag.set()
        return out

    monkeypatch.setattr(s7_verify, "suite_run", pause_after_first_suite_run)
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)  # flaky: fails until the AI fixes it
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    armed.append(True)
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    job = wait_for(client, job_id)
    s7 = next(s for s in job["steps"] if s["key"] == "s7_verify")
    assert job["status"] == "waiting" and s7["status"] == "waiting" and s7["summary"].startswith("Paused: 1 of 2"), s7
    flows = {f["tc_id"]: f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"]}
    tpl = next(f for f in flows.values() if fake.flaky(f["title"]))
    plain = next(f for f in flows.values() if not fake.flaky(f["title"]))
    assert plain["state"] == "passed" and tpl["state"] == "ready" and tpl["attempts"] == 0  # stopped before its fix
    assert client.post(f"/api/jobs/{job_id}/pause").status_code == 409  # not running
    runs_before = {r["id"] for r in client.get(f"/api/jobs/{job_id}/runs").json()}

    # Continue: the passed flow isn't run again; the failed one runs, gets fixed, passes twice on its own
    assert client.post(f"/api/jobs/{job_id}/steps/s7_verify/retry?mode=nope").status_code == 400
    assert client.post(f"/api/jobs/{job_id}/steps/s7_verify/retry?mode=resume").status_code == 200
    job = wait_for(client, job_id)
    assert job["status"] == "done", [(s["key"], s["error"]) for s in job["steps"] if s["error"]]
    new = [r for r in client.get(f"/api/jobs/{job_id}/runs").json() if r["id"] not in runs_before]
    assert new and all(plain["web_path"] not in r["flows"] for r in new)
    flows = {f["tc_id"]: f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"]}
    assert flows[tpl["tc_id"]]["state"] == "passed" and flows[tpl["tc_id"]]["attempts"] == 1
    # one report for the whole session: each flow counted once, by its first suite result
    report = next(s for s in job["steps"] if s["key"] == "s9_report")["summary"]
    assert report.endswith("web 1/2"), report


def test_test_data_goes_into_each_flow_of_a_run_and_a_list_hands_out_each_value_once(client, sample_pdf):
    from app.config import get_settings
    from app.maestro import testdata
    from tests.test_runs import wait_run

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    flow = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["state"] == "passed")
    root = get_settings().job_dir(job_id) / "suite"
    p = root / flow["path"]
    p.write_text(p.read_text().replace("---\n", "---\n- inputText: ${R_PHONE}\n- inputText: ${SELLER_A}\n- inputText: ${MSG || 'hi'}\n", 1))

    td = client.get(f"/api/jobs/{job_id}/testdata").json()
    names = {v["name"]: v for v in td["vars"]}
    assert set(td["missing"]) == {"R_PHONE", "SELLER_A"} and "MSG" not in names  # MSG has a default
    assert flow["tc_id"] in names["R_PHONE"]["used_by"]
    assert client.put(f"/api/jobs/{job_id}/testdata", json={"values": {"R_PHONE": "1"}, "lists": {"R_PHONE": ["2"]}}).status_code == 400
    assert client.put(f"/api/jobs/{job_id}/testdata", json={"values": {"r_phone": "1"}, "lists": {}}).status_code == 400
    td = client.put(f"/api/jobs/{job_id}/testdata",
                    json={"values": {"SELLER_A": "seller.a@test"}, "lists": {"R_PHONE": ["9000000101", "9000000102"]}}).json()
    assert td["missing"] == []

    # Two runs: each gets the next unused number, written into the flow's env in that run's own copy of the suite
    got = []
    for _ in range(2):
        r = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "web", "device_id": "chromium", "source": "job",
                                                           "flows": [flow["web_path"]]})
        run = wait_run(client, r.json()["id"])
        copy = Path(run["report_dir"]) / "suite"
        text = (copy / flow["path"]).read_text()
        assert 'SELLER_A: "seller.a@test"' in text and f'TC_ID: "{flow["tc_id"]}"' in text
        got.append(re.search(r'R_PHONE: "(\d+)"', text).group(1))
        assert "R_PHONE" not in p.read_text().split("---")[0]  # the job's own flow is untouched
    assert got == ["9000000101", "9000000102"]
    td = client.get(f"/api/jobs/{job_id}/testdata").json()
    r_phone = next(v for v in td["vars"] if v["name"] == "R_PHONE")
    assert r_phone["list"] == [] and r_phone["used"] == 2 and td["missing"] == ["R_PHONE"]  # used up
    assert oct(testdata.path("uat").stat().st_mode)[-3:] == "600"


def test_a_case_s_own_value_wins_over_the_list_and_others_still_take_fresh_ones(client, sample_pdf):
    from app.config import get_settings
    from tests.test_runs import wait_run

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    wait_for(client, job_id)
    flows = [f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["web_path"]]
    assert len(flows) >= 2
    a, b = flows[:2]
    root = get_settings().job_dir(job_id) / "suite"
    for f in (a, b):
        p = root / f["path"]
        p.write_text(p.read_text().replace("# FAKE_FAIL\n", "").replace("---\n", "---\n- inputText: ${R_PHONE}\n", 1))

    td = client.get(f"/api/jobs/{job_id}/testdata").json()
    r_phone = next(v for v in td["vars"] if v["name"] == "R_PHONE")
    assert set(r_phone["unset"]) == {a["tc_id"], b["tc_id"]} and a["tc_id"] in td["case_info"]
    assert client.put(f"/api/jobs/{job_id}/testdata", json={"values": {}, "lists": {}, "cases": {a["tc_id"]: "x"}}).status_code == 400
    td = client.put(f"/api/jobs/{job_id}/testdata", json={"values": {}, "lists": {"R_PHONE": ["9000000201"]},
                                                          "cases": {a["tc_id"]: {"R_PHONE": "9000000050"}}}).json()
    r_phone = next(v for v in td["vars"] if v["name"] == "R_PHONE")
    assert r_phone["cases"][a["tc_id"]] == "9000000050" and r_phone["unset"] == [] and td["missing"] == []

    # One suite run of both: a gets its own number (and doesn't use up the list), b takes the fresh one
    r = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "web", "device_id": "chromium", "source": "job",
                                                       "flows": [a["web_path"], b["web_path"]]})
    run = wait_run(client, r.json()["id"])
    copy = Path(run["report_dir"]) / "suite"
    assert re.search(r"R_PHONE: ['\"]9000000050", (copy / a["web_path"]).read_text())
    assert re.search(r"R_PHONE: ['\"]9000000201", (copy / b["web_path"]).read_text())
    r_phone = next(v for v in client.get(f"/api/jobs/{job_id}/testdata").json()["vars"] if v["name"] == "R_PHONE")
    assert r_phone["list"] == [] and r_phone["used"] == 1 and r_phone["unset"] == [b["tc_id"]]  # list used up: b needs more


def test_random_phone_makes_a_new_number_for_each_flow_on_every_run(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.maestro import testdata

    root = tmp_path / "suite"
    (root / "g").mkdir(parents=True)
    (root / "g" / "a.yaml").write_text('appId: x\nname: "TC-1: a"\n---\n- inputText: ${R_PHONE}\n')
    (root / "g" / "b.yaml").write_text('appId: x\nname: "TC-2: b"\n---\n- inputText: ${R_PHONE}\n')
    testdata.save("uat", {}, {}, cases={"TC-1": {"R_PHONE": "@random_phone"}})
    seen = []
    for run in (1, 2):
        per, missing = testdata.take("uat", root, ["g/a.yaml", "g/b.yaml"], run)
        assert missing == {"g/a.yaml": [], "g/b.yaml": ["R_PHONE"]}  # TC-2 has no value: blocked, never random
        phone = per["g/a.yaml"]["R_PHONE"]
        assert re.fullmatch(r"9\d{9}", phone)
        seen.append(phone)
    assert seen[0] != seen[1]
    used = testdata.load("uat")["used"]["R_PHONE"]
    assert [u["value"] for u in used] == seen and all(u["generated"] for u in used)
    assert testdata.path("uat").parent == get_settings().data_dir / "testdata"


def test_editing_a_flow_s_yaml_by_hand_saves_it_keeps_the_old_one_and_lints_it(client, sample_pdf):
    from app.config import get_settings

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    flow = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["state"] == "passed")
    p = get_settings().job_dir(job_id) / "suite" / flow["path"]
    old = p.read_text()
    url = f"/api/jobs/{job_id}/suite/file"

    assert client.put(url, json={"path": "../../etc/passwd", "text": "x: 1"}).status_code == 404
    assert client.put(url, json={"path": flow["path"], "text": "a: [1,\n"}).status_code == 400  # doesn't parse
    assert p.read_text() == old

    edited = old.replace("---\n", "---\n# checked by hand\n", 1)
    r = client.put(url, json={"path": flow["path"], "text": edited}).json()
    assert "saved" in r, r
    assert r["saved"] and not [i for i in r["issues"] if i["level"] == "error"] and p.read_text() == edited
    backups = list((get_settings().job_dir(job_id) / "artifacts" / "edits").iterdir())
    assert len(backups) == 1 and backups[0].read_text() == old

    # breaking a rule saves the file but stops step 7 running it until it's fixed
    broken = re.sub(r"^name: .*$", 'name: "Not the case ID"', edited, count=1, flags=re.M)
    r = client.put(url, json={"path": flow["path"], "text": broken}).json()
    assert any(i["level"] == "error" for i in r["issues"])
    f = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["id"] == flow["id"])
    assert f["state"] == "blocked" and f["blocked_reason"] == "lint"
    client.put(url, json={"path": flow["path"], "text": edited})
    f = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["id"] == flow["id"])
    assert f["state"] == "ready"


def test_lint_catches_inputtext_with_an_id_and_a_fixed_number_in_a_flow_that_sends():
    from app.maestro import lint

    head = 'appId: ${APP_ID}\nname: "TC-SF-014: x"\ntags:\n  - SF\n  - TC-SF-014\n  - REQ-SF-03\n'
    tail = "- assertVisible:\n    id: a\n"
    by_id = head + "---\n- inputText:\n    id: phone_field\n    text: \"${R_PHONE}\"\n" + tail
    assert any("inputText has no id" in i.message for i in lint.errors(lint.lint_text(by_id, tc_id="TC-SF-014", feature_key="SF", requirement_ids=["REQ-SF-03"])))
    ok = head + "---\n- tapOn:\n    id: phone_field\n- inputText: \"${R_PHONE}\"\n" + tail
    assert not [i for i in lint.errors(lint.lint_text(ok, tc_id="TC-SF-014", feature_key="SF", requirement_ids=["REQ-SF-03"])) if i.rule in (3, 8)]
    sends = head + "  - sends-message\n---\n- tapOn:\n    id: phone_field\n- inputText: \"9876543210\"\n" + tail
    assert any("must not type a fixed number" in i.message for i in lint.errors(lint.lint_text(sends, tc_id="TC-SF-014", feature_key="SF", requirement_ids=["REQ-SF-03"])))


def test_a_number_any_earlier_run_used_is_never_handed_out_from_a_list(tmp_path):
    from app.maestro import testdata

    root = tmp_path / "suite"
    (root / "g").mkdir(parents=True)
    (root / "g" / "a.yaml").write_text('appId: x\nname: "TC-1: a"\n---\n- inputText: ${R_PHONE}\n')
    (root / "g" / "b.yaml").write_text('appId: x\nname: "TC-2: b"\n---\n- inputText: ${R_NEW_PHONE}\n')
    testdata.save("uat", {}, {}, cases={"TC-1": {"R_PHONE": "8800000001"}})
    per, _ = testdata.take("uat", root, ["g/a.yaml"], 1)  # the case's own number is used (and noted)
    assert per["g/a.yaml"]["R_PHONE"] == "8800000001"
    # the same number later put at the top of a list for new numbers: skipped, it isn't new any more
    data = testdata.save("uat", {}, {"R_NEW_PHONE": ["8800000001", "8800000002"]}, cases={"TC-1": {"R_PHONE": "8800000001"}})
    assert data["lists"]["R_NEW_PHONE"] == ["8800000002"]
    per, _ = testdata.take("uat", root, ["g/b.yaml"], 2)
    assert per["g/b.yaml"]["R_NEW_PHONE"] == "8800000002"
    per, missing = testdata.take("uat", root, ["g/b.yaml", "g/a.yaml"], 3)
    assert missing["g/b.yaml"] == ["R_NEW_PHONE"] and per["g/a.yaml"]["R_PHONE"] == "8800000001"  # list used up; fixed reused


# ---------------------------------------------------------------- rule 11: every case step is in the flow
COVER_HEAD = "appId: ${APP_ID}\nname: \"TC-X-1: t\"\n---\n"
COVER_STEPS = ["Open the share sheet", "SEE id: share_checkbox", "SEE id: share_continue", "Delete data for ${R_PHONE}"]


def _cover(body: str) -> list:
    from app.maestro import lint

    return lint.coverage_issues(COVER_HEAD + body, COVER_STEPS)


def test_coverage_passes_when_every_step_has_commands_or_a_reason():
    body = ("# Step 1: Open the share sheet\n- runFlow: subflows/start.yaml\n"
            "# Step 2: SEE id: share_checkbox\n# Step 3: SEE id: share_continue\n"
            "- assertVisible:\n    id: share_checkbox\n- assertVisible:\n    id: share_continue\n"
            "# Step 4: not automated: the data purge is a backend call before the run\n")
    issues = _cover(body)
    assert [i.level for i in issues] == ["warning"]  # step 4: not automated, shown to the reviewer
    assert "Case step 4 is not automated" in issues[0].message


def test_coverage_flags_a_step_with_no_commands():
    body = ("# Step 1: Open the share sheet\n- runFlow: subflows/start.yaml\n"
            "# Step 2: SEE id: share_checkbox\n- assertVisible:\n    id: share_checkbox\n"
            "# Step 4: not automated: backend\n")
    errs = [i for i in _cover(body) if i.level == "error"]
    assert len(errs) == 1 and errs[0].rule == 11 and errs[0].message.startswith("Case step 3")


def test_coverage_an_empty_step_cant_borrow_the_next_steps_commands():
    body = ("# Step 1: Open the share sheet\n- runFlow: subflows/start.yaml\n"
            "# Step 2: SEE id: share_checkbox\n# Step 3: SEE id: share_continue\n"
            "- assertVisible:\n    id: share_continue\n# Step 4: not automated: backend\n")
    errs = [i.message for i in _cover(body) if i.level == "error"]
    assert len(errs) == 1 and errs[0].startswith("Case step 2")


def test_coverage_needs_step_comments():
    errs = _cover("- runFlow: subflows/start.yaml\n- assertVisible:\n    id: share_checkbox\n")
    assert len(errs) == 1 and "Mark each of the case's 4 steps" in errs[0].message


def test_priority_tag_is_set_once_in_the_config_section():
    from app.maestro.priority_tags import set_tag, tag_of

    block = "appId: ${APP_ID}\nname: x\ntags:\n  - cw\n  - P2\n  - TC-CW-001\n---\n- tapOn: P1\n"
    out = set_tag(block, "P0")
    assert tag_of(out) == "P0" and out.count("P0") == 1 and "- P2" not in out and "- tapOn: P1" in out
    assert set_tag(out, "P0") == out  # already right: unchanged
    assert tag_of(set_tag("appId: x\ntags: [cw, 'P3']\n---\n- back\n", "P1")) == "P1"
    added = set_tag("appId: x\nname: y\n\n---\n- back\n", "P1")
    assert tag_of(added) == "P1" and added.endswith("---\n- back\n")
    assert set_tag("- back\n", "P1") == "- back\n" and set_tag(block, "high") == block


def test_changing_a_cases_priority_keeps_the_plan_approved_and_follows_into_the_yaml(client, sample_pdf, monkeypatch):
    from app.config import get_settings
    from app.maestro.priority_tags import tag_of

    monkeypatch.setattr(get_settings(), "flows_review", True)
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    add_template_case(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    client.put(f"/api/jobs/{job_id}/generated/selection",
               json={"tc_ids": [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]})
    client.post(f"/api/jobs/{job_id}/steps/s6_write_flows/retry")
    assert wait_for(client, job_id)["status"] == "waiting"
    flows = client.get(f"/api/jobs/{job_id}/generated").json()["flows"]
    f = next(x for x in flows if x["state"] == "ready")
    suite = get_settings().job_dir(job_id) / "suite"
    cases = {c["tc_id"]: c for c in client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]}
    assert tag_of((suite / f["path"]).read_text()) == cases[f["tc_id"]]["priority"]  # step 6 tags each flow

    # the table's dropdown: v2 is made and stays approved, and the flow's tag follows
    new = "P3" if cases[f["tc_id"]]["priority"] != "P3" else "P1"
    r = client.patch(f"/api/testcases/{cases[f['tc_id']]['id']}", json={"priority": new})
    assert r.status_code == 200 and r.json()["priority"] == new
    vs = client.get(f"/api/jobs/{job_id}/testcases/versions").json()
    assert vs[0]["version_no"] == 2 and vs[0]["approved_at"] and "kept approved" in vs[0]["note"]
    assert tag_of((suite / f["path"]).read_text()) == new
    assert client.patch(f"/api/testcases/{r.json()['id']}", json={"priority": "urgent"}).status_code == 400

    # the tag edited by hand in the YAML: the case follows
    text = (suite / f["path"]).read_text().replace(f"- {new}", "- P0")
    r = client.put(f"/api/jobs/{job_id}/suite/file", json={"path": f["path"], "text": text})
    assert r.status_code == 200 and "P0" in r.json()["priority_note"]
    now = {c["tc_id"]: c for c in client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]}
    assert now[f["tc_id"]]["priority"] == "P0"
    vs = client.get(f"/api/jobs/{job_id}/testcases/versions").json()
    assert vs[0]["version_no"] == 3 and vs[0]["approved_at"]  # v2 was approved: v3, kept approved
