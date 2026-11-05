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

    # the suite's own subflows are followed but not held to Test Pilot's rules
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
    assert tpl["platform_results"]["web"] == {**tpl["platform_results"]["web"], "status": "passed", "passes": 3, "tries": 1}
    detail = client.get(f"/api/generated-flows/{tpl['id']}").json()
    assert detail["yaml"].startswith("# What it checks") and "FAKE_FAIL" not in detail["yaml"]
    assert "runFlow: ../" in detail["web_yaml"] and "e2e=1" in detail["web_yaml"]
    assert [r["status"] for r in reversed(detail["runs"])][:4] == ["failed", "passed", "passed", "passed"]
    assert gen["metrics"]["fix_attempts"] == 1 and gen["metrics"]["first_run_pass_rate_pct"] == round(
        100 * (len(written) - 1) / len(written))
    assert "first-run pass" in steps["s7_verify"]["summary"]

    # Step 8 runs the passed flows from the draft suite; step 9 commits them with the catalog
    assert steps["s8_run"]["summary"] == f"web {len(written)}/{len(written)} passed"
    repo = get_settings().app_repo_path
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True).stdout.strip()  # noqa: E731
    tree = git("ls-tree", "-r", "--name-only", "testpilot/share-flow-v2")
    assert f"Maestro/{plain['path']}" in tree and f"Maestro/{plain['web_path']}" in tree
    catalog = git("show", "testpilot/share-flow-v2:tests/catalog/share-flow-v2.yaml")
    assert f"flow: Maestro/{plain['path']}" in catalog
    assert git("branch", "--show-current") == "main" and not (repo / "Maestro" / "share-flow-v2").exists()
    summary = (get_settings().job_dir(job_id) / "artifacts" / "summary.md").read_text()
    assert "Flows written by Test Pilot" in summary and "proposed_ids.patch" in summary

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
    from app import config, db

    data = tmp_path / "olddata"
    data.mkdir()
    con = sqlite3.connect(data / "testpilot.db")
    con.execute("CREATE TABLE run (id INTEGER PRIMARY KEY, job_id VARCHAR NOT NULL, platform VARCHAR NOT NULL)")
    con.execute("INSERT INTO run (id, job_id, platform) VALUES (1, 'j_1', 'ios')")
    con.commit()
    con.close()
    monkeypatch.setenv("TESTPILOT_DATA_DIR", str(data))
    config.get_settings.cache_clear()
    db.reset_engine()
    db.get_engine()
    cols = [r[1] for r in sqlite3.connect(data / "testpilot.db").execute("PRAGMA table_info(run)")]
    assert "suite_dir" in cols and "headless" in cols
    row = sqlite3.connect(data / "testpilot.db").execute("SELECT platform, headless, suite_dir FROM run").fetchone()
    assert row == ("ios", 0, None)
    db.reset_engine()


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
