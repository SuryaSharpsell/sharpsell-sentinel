"""Admin web app jobs: URL only (no builds), their own repo, starter suite, login variables and #e2e=1 switch."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from tests.conftest import wait_for
from tests.test_runs import FIGMA, make_job, wait_run

URL = "https://acme.example.com/admin/"


@pytest.fixture
def admin_login(monkeypatch):
    monkeypatch.setenv("ADMIN_LOGIN_EMAIL", "qa-admin@example.com")
    monkeypatch.setenv("ADMIN_LOGIN_OTP", "000000")
    monkeypatch.setenv("LOGIN_EMAIL", "seller@example.com")  # the app's own account: never used for the panel


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def _create(client, sample_pdf, files=None, **data):
    return client.post("/api/jobs", data={"name": "User management", "feature_key": "UM", "app": "admin", "environment": "uat",
                                          "figma_links": FIGMA, **data},
                       files={"prd": ("prd.pdf", sample_pdf.open("rb"), "application/pdf"), **(files or {})})


def test_admin_job_needs_a_url_and_takes_no_builds(client, sample_pdf, ios_app_zip):
    assert {a["key"]: a["kind"] for a in client.get("/api/meta").json()["apps"]} == {
        "common": "mobile", "standalone": "mobile", "admin": "web"}
    r = _create(client, sample_pdf)
    assert r.status_code == 400 and "web URL of the admin web app" in r.json()["detail"]
    for kind, name in (("apk", "app.apk"), ("ios_app", "Runner.app.zip")):
        r = _create(client, sample_pdf, {kind: (name, b"x", "application/zip")}, web_url=URL)
        assert r.status_code == 400 and "no APK or iOS build" in r.json()["detail"]
    assert client.get("/api/jobs").json() == []

    r = _create(client, sample_pdf, web_url=URL)
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    wait_for(client, job_id)
    r = client.post(f"/api/jobs/{job_id}/builds", files={"file": ("Runner.app.zip", ios_app_zip.open("rb"), "application/zip")})
    assert r.status_code == 400 and "no APK or iOS build" in r.json()["detail"]
    r = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "ios", "device_id": "SIM-1"})
    assert r.status_code == 400 and "web only" in r.json()["detail"]
    r = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "web"})  # the app's default suite isn't the panel's
    assert r.status_code == 400 and "this job wrote" in r.json()["detail"]


def test_dry_run_needs_no_url(client):
    r = client.post("/api/jobs", data={"name": "Dry", "app": "admin", "environment": "dev", "dry_run": "true"})
    assert r.status_code == 200, r.text
    assert wait_for(client, r.json()["id"])["app"] == "admin"


def test_for_app_gives_the_admin_panel_its_own_repo_suite_and_login(admin_login):
    from app.config import STARTER_SUITE, get_settings

    st = get_settings()
    assert all(st.for_app(a) is st for a in ("common", "standalone", "both"))
    assert st.suite_source == st.maestro_dir and st.flow_env()["LOGIN_EMAIL"] == "seller@example.com" and st.missing_login() == []
    admin = st.for_app("admin")
    assert admin.app_repo_path.name == "admin-repo" and admin.flows_code_path == "" and admin.git_base_branch == "origin/main"
    assert admin.flow_env() == {"LOGIN_EMAIL": "qa-admin@example.com", "LOGIN_OTP": "000000"}
    assert admin.suite_source == STARTER_SUITE  # until the repo has its own suite
    admin.maestro_dir.mkdir()
    (admin.maestro_dir / "config.yaml").write_text("flows: []\n")
    assert admin.suite_source == admin.maestro_dir


def test_admin_login_never_falls_back_to_the_apps_account(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("LOGIN_EMAIL", "seller@example.com")
    admin = get_settings().for_app("admin")
    assert "LOGIN_EMAIL" not in admin.flow_env() and admin.missing_login() == ["ADMIN_LOGIN_EMAIL", "ADMIN_LOGIN_OTP"]


def test_web_wrapper_opens_the_panel_with_its_switch_after_the_hash():
    from app.maestro.workspace import panel_url, web_wrapper

    assert panel_url(URL) == panel_url(URL + "#e2e=1") == panel_url(f" {URL}#/x ") == URL + "#e2e=1"
    case = {"tc_id": "TC-UM-001", "title": "Add a user", "requirement_ids": [], "priority": "P0", "feature_key": "UM"}
    rel, text = web_wrapper("users/tc_um_001.yaml", case, URL, panel=True)
    assert rel == "users/web/tc_um_001.yaml" and f"${{WEB_URL || '{URL}#e2e=1'}}" in text
    assert "?e2e=1" not in text and "/splash" not in text
    _, app = web_wrapper("users/tc_um_001.yaml", case, "https://dev.example.com")
    assert "?e2e=1" in app and "'#/splash'" in app and "#e2e=1" not in app


def test_starter_suite_passes_test_pilots_own_checks():
    from app.config import STARTER_SUITE
    from app.maestro import lint

    files = [*(STARTER_SUITE / "subflows").glob("*.yaml"), *(STARTER_SUITE / "actions").glob("*.yaml")]
    for p in files:
        assert lint.errors(lint.lint_text(p.read_text(), tc_id="", feature_key="", requirement_ids=[], subflow=True)) == [], p.name
    ids = {i for p in files for i in lint.selector_ids(p.read_text())}
    # the IDs the admin panel's branch feat/maestro-e2e-switch adds (admin_semantics_ids.dart); ${...} parts are filled per run
    fixed = {i for i in ids if "$" not in i and "(" not in i}
    assert fixed == {"admin_login_submit|admin_home", "admin_login_type_email", "admin_login_email", "admin_login_submit",
                     "admin_login_otp", "admin_home", "admin_share_config_screen", "admin_share_config_edit",
                     "admin_share_config_save", "admin_share_config_confirm_check", "admin_share_config_confirm_continue"}
    # check_saved.yaml takes the whole id as ${ID}
    assert {re.split(r"\$\{|\(", i)[0] for i in ids - fixed} - {""} == {"admin_share_config_source_", "admin_share_config_option_",
                                                       "admin_share_config_consent_", "admin_share_config_masking_"}


def test_admin_job_runs_all_steps_on_its_own_repo(client, sample_pdf, monkeypatch, admin_login):
    from app.agents import claude, fake
    from app.config import get_settings
    from tests.conftest import fake_llm

    asked: dict[str, list[str]] = {}

    def spy(prompt, user):
        asked.setdefault(prompt, []).append(user)
        return fake_llm(prompt, user)

    def spy_agent(prompt, user, call_tool):
        asked.setdefault(prompt, []).append(user)
        return fake.agent(prompt, user, call_tool)

    claude.set_fake_responder(spy)
    claude.set_fake_agent(spy_agent)
    job_id = _create(client, sample_pdf, web_url=URL).json()["id"]
    wait_for(client, job_id)
    pick = [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]
    client.put(f"/api/jobs/{job_id}/generated/selection", json={"tc_ids": pick})
    assert client.post(f"/api/jobs/{job_id}/testcases/approve").status_code == 200
    job = wait_for(client, job_id)
    assert job["status"] == "done", [(s["key"], s["error"]) for s in job["steps"] if s["error"]]
    for step in ("s2_requirements", "s3_plan", "s5_ids", "s6_write_flow"):
        assert asked[step] and all("App under test: Admin web app" in u for u in asked[step]), step

    # step 5 read the admin repo's IDs; every case is web only
    gen = client.get(f"/api/jobs/{job_id}/generated").json()
    flows = [f for f in gen["flows"] if f["state"] == "passed"]
    assert flows and all(f["platforms"] == ["web"] for f in gen["flows"])
    assert {e["semantics_id"] for e in client.get(f"/api/jobs/{job_id}/ids").json()["elements"] if e["exists_in_code"]} == {"admin_home"}

    # every run got the panel's URL with its switch and the admin account
    runs = client.get(f"/api/jobs/{job_id}/runs").json()
    assert runs
    for r in runs:
        env = json.loads(Path(r["report_dir"], "evidence", "args.json").read_text())["env"]
        assert env["WEB_URL"] == URL + "#e2e=1" and env["LOGIN_EMAIL"] == "qa-admin@example.com" and env["LOGIN_OTP"] == "000000"

    # step 9 started the suite on a branch of the admin repo; the app repo and both checkouts are untouched
    st = get_settings()
    admin = st.for_app("admin").app_repo_path
    branch = client.get(f"/api/jobs/{job_id}/delete").json()["branch"]
    files = _git(admin, "ls-tree", "-r", "--name-only", branch).split()
    assert {"Maestro/README.md", "Maestro/config.yaml", "Maestro/subflows/open_admin.yaml", "Maestro/subflows/login.yaml",
            *(f"Maestro/{f['path']}" for f in flows)} <= set(files)
    assert "qa-admin@example.com" not in _git(admin, "show", branch)
    assert _git(admin, "status", "--porcelain") == "" and _git(st.app_repo_path, "status", "--porcelain") == ""
    assert "testpilot/" not in _git(st.app_repo_path, "branch", "--list")

    # its flows stay out of the app's shared suite, and deleting it removes its worktree from the admin repo
    assert not any(f["job_id"] == job_id for g in client.get("/api/suite").json()["groups"] for f in g["flows"])
    page = client.get(f"/api/jobs/{job_id}/flows").json()
    assert page["web_only"] and page["exists"] and page["flows"] == [] and page["job_flows"]
    run = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "web", "source": "job", "flows": [flows[0]["web_path"]]})
    assert run.status_code == 200, run.text
    assert wait_run(client, run.json()["id"])["status"] == "passed"
    assert client.delete(f"/api/jobs/{job_id}").status_code == 200
    assert job_id not in _git(admin, "worktree", "list") and branch in _git(admin, "branch", "--list")


def test_step_7_says_the_admin_account_is_missing_before_any_run(client, sample_pdf):
    job_id = _create(client, sample_pdf, web_url=URL).json()["id"]
    wait_for(client, job_id)
    pick = [c["tc_id"] for c in client.get(f"/api/jobs/{job_id}/generated").json()["candidates"]]
    client.put(f"/api/jobs/{job_id}/generated/selection", json={"tc_ids": pick})
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    s7 = next(s for s in wait_for(client, job_id)["steps"] if s["key"] == "s7_verify")
    assert s7["status"] == "failed" and "ADMIN_LOGIN_EMAIL and ADMIN_LOGIN_OTP not set" in s7["error"]
    assert client.get(f"/api/jobs/{job_id}/runs").json() == []


def test_app_jobs_prompts_do_not_mention_the_panel(client, sample_pdf):
    from app.agents import claude
    from tests.conftest import fake_llm

    asked = []
    claude.set_fake_responder(lambda p, u: asked.append(u) or fake_llm(p, u))
    wait_for(client, make_job(client, sample_pdf))
    assert asked and not any("App under test" in u or "open_admin" in u for u in asked)
    assert not any(u.startswith("\n") for u in asked)
