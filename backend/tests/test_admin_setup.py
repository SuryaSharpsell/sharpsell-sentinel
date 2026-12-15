"""Admin settings as a prerequisite of app test cases: Admin: lines, normal values, the setup before a run, grouping
by settings, closing the app, putting settings back, and a failed setup that blocks the run (fake maestro)."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tests.conftest import wait_for
from tests.test_runs import FIGMA, wait_run

ADMIN = "https://acme.example.com/admin/"
LMS = "set source | SOURCE=lms"


@pytest.fixture
def admin_login(monkeypatch):
    monkeypatch.setenv("ADMIN_LOGIN_EMAIL", "qa-admin@example.com")
    monkeypatch.setenv("ADMIN_LOGIN_OTP", "000000")
    monkeypatch.setenv("LOGIN_EMAIL", "seller@example.com")
    monkeypatch.setenv("LOGIN_OTP", "111111")


@pytest.fixture
def stopped(monkeypatch):
    from app.maestro import devices

    calls: list[tuple] = []
    monkeypatch.setattr(devices, "stop_app", lambda *a: calls.append(a) or True)
    return calls


def make_job(client, sample_pdf, **data) -> str:
    r = client.post("/api/jobs", data={"name": "Share flow v2", "feature_key": "SF", "app": "standalone", "environment": "uat",
                                       "figma_links": FIGMA, "web_url": "https://dev.example.com", **data},
                    files={"prd": ("prd.pdf", sample_pdf.open("rb"), "application/pdf")})
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---------------------------------------------------------------- the lines
def test_admin_lines_are_read_checked_and_copied_into_the_flow():
    from app.maestro import admin_setup as a

    actions = a.read_actions()
    assert set(actions) == {"set source", "set consent level", "set number masking"}
    assert actions["set source"].keys == ["SOURCE"] and actions["set source"].values["MODE"] == ["open", "existing_only", "locked"]
    pre = ("Logged in as a seller\n- Admin: Set Source | source=LMS | ENABLED=On | MODE=Existing - Only\n"
           "Admin: set consent level | LEVEL=L2")
    assert a.lines_in(pre) == ["Set Source | source=LMS | ENABLED=On | MODE=Existing - Only", "set consent level | LEVEL=L2"]
    needs, problems = a.parse(a.lines_in(pre), actions)
    assert needs == {LMS: {"ENABLED": "on", "MODE": "existing_only"}, "set consent level": {"LEVEL": "l2"}} and problems == []

    for line, says in [("set colour | X=1", "not an admin action"), ("set number masking | MASKING=maybe", "on or off"),
                       ("set source | MODE=open", "SOURCE is missing"), ("set source | SOURCE=manual | MODE=locked", "can't be set"),
                       ("set source | SOURCE=lms", "but not to what"), ("set consent level | COLOUR=red", "not one of its parameters")]:
        assert says in " ".join(a.parse([line], actions)[1]), line
    assert "both MODE=open and MODE=locked" in a.parse([f"{LMS} | MODE=open", f"{LMS} | MODE=locked"], actions)[1][0]

    flow = "# What it checks: x\nappId: ${APP_ID}\nname: TC-1\n---\n- runFlow: subflows/start.yaml\n"
    synced = a.sync_lines(flow, a.lines_in(pre))
    assert synced.splitlines()[:3] == ["# What it checks: x", "# Admin: Set Source | source=LMS | ENABLED=On | MODE=Existing - Only",
                                       "# Admin: set consent level | LEVEL=L2"]
    assert a.sync_lines(synced, a.lines_in(pre)) == synced and a.sync_lines(synced, []) == flow


def test_plan_sets_what_is_needed_and_puts_back_the_rest(tmp_path):
    from app.maestro import admin_setup as a

    a.save_normal(ADMIN, {LMS: {"MODE": "open", "ENABLED": "on"}, "set consent level": {"LEVEL": "l1"}})
    with pytest.raises(a.AdminSetupError):
        a.save_normal(ADMIN, {LMS: {"MODE": "sideways"}})
    need = {LMS: {"MODE": "locked"}}
    assert a.plan(ADMIN, need) == need
    a.mark(ADMIN, need, unknown=True)
    assert a.changed(a.load(ADMIN)) == {LMS: {"MODE": "open"}}  # not sure it changed: put back anyway
    a.mark(ADMIN, need)
    assert a.plan(ADMIN, need) == {}  # set already
    # a run on normal values puts it back; a needed value equal to normal is still set (the panel may differ)
    assert a.plan(ADMIN, {}) == {LMS: {"MODE": "open"}}
    assert a.plan(ADMIN, {"set consent level": {"LEVEL": "l1"}}) == {"set consent level": {"LEVEL": "l1"}, LMS: {"MODE": "open"}}
    # switching off comes last: the panel keeps one source on
    assert list(a.plan(ADMIN, {"set source | SOURCE=manual": {"ENABLED": "off"}, "set number masking": {"MASKING": "on"}})) == [
        "set number masking", LMS, "set source | SOURCE=manual"]
    with pytest.raises(a.AdminSetupError, match="changed right now"):
        a.save_normal(ADMIN, {"set consent level": {"LEVEL": "l1"}})
    assert a.left_changed()[0]["text"] == f"{LMS} | MODE=open"
    a.settled(ADMIN)
    assert a.left_changed() == [] and a.missing_normal(ADMIN, {LMS: {"ALIAS": "no"}}) == [f"{LMS} (ALIAS)"]


def test_files_are_grouped_by_the_settings_they_need(tmp_path):
    from app.maestro import admin_setup as a

    for name, lines in [("tc_1", [f"{LMS} | MODE=locked"]), ("tc_2", []), ("tc_3", [f"{LMS} | MODE=locked"]), ("tc_4", ["set number masking | MASKING=on"])]:
        (tmp_path / "share" / "web").mkdir(parents=True, exist_ok=True)
        (tmp_path / "share" / f"{name}.yaml").write_text("".join(f"# Admin: {l}\n" for l in lines) + "appId: x\n---\n- launchApp\n")
        (tmp_path / "share" / "web" / f"{name}.yaml").write_text(f"url: x\n---\n- runFlow: ../{name}.yaml\n")
    groups = a.grouped(tmp_path, ["share/tc_1.yaml", "share/tc_2.yaml", "share/tc_3.yaml", "share/tc_4.yaml"])
    assert [files for _, files in groups] == [["share/tc_2.yaml"], ["share/tc_4.yaml"], ["share/tc_1.yaml", "share/tc_3.yaml"]]
    assert a.flows_needs(tmp_path, ["share/web/tc_1.yaml"])[0] == {LMS: {"MODE": "locked"}}  # the web version: its flow's lines


# ---------------------------------------------------------------- runs
def _flows(job_id: str, cases: dict[str, list[str]]) -> list[str]:
    from app.config import get_settings
    from app.maestro.workspace import suite_root

    root = suite_root(get_settings(), job_id)
    files = []
    for name, lines in cases.items():
        p = root / "share" / f"{name}.yaml"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# What it checks: x\n" + "".join(f"# Admin: {l}\n" for l in lines)
                     + f"appId: ${{APP_ID}}\nname: \"{name.upper()}: case\"\n---\n- launchApp\n")
        files.append(f"share/{name}.yaml")
    return files


def _settled(client, job_id, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = client.get(f"/api/jobs/{job_id}/admin-setup").json()
        if not d["busy"]:
            return d
        time.sleep(0.05)
    raise AssertionError("admin settings still in use")


def test_run_sets_admin_settings_first_closes_the_app_and_puts_them_back(client, sample_pdf, admin_login, stopped):
    job_id = make_job(client, sample_pdf, admin_url=ADMIN)
    wait_for(client, job_id)
    files = _flows(job_id, {"tc_a": [f"{LMS} | MODE=locked"], "tc_b": [], "tc_c": [f"{LMS} | MODE=locked", "set consent level | LEVEL=l2"]})
    body = {"platform": "android", "device_id": "emulator-5554", "flows": files, "source": "job"}
    r = client.post(f"/api/jobs/{job_id}/runs", json=body)
    assert r.status_code == 400 and "normal value" in r.json()["detail"]  # nothing to put it back to: no run

    d = client.put(f"/api/jobs/{job_id}/admin-setup", json={"normal": {LMS: {"MODE": "open"}, "set consent level": {"LEVEL": "l1"}}}).json()
    assert d["url"] == ADMIN and {s["setting"] for s in d["settings"]} == {LMS, "set consent level"}
    r = client.post(f"/api/jobs/{job_id}/runs", json=body)
    assert r.status_code == 200, r.text
    first, also = r.json(), r.json()["also"]
    assert len(also) == 2  # normal values, then each set of settings
    runs = [wait_run(client, first["id"])] + [wait_run(client, i) for i in also]
    assert [x["flows"] for x in runs] == [["share/tc_b.yaml"], ["share/tc_a.yaml"], ["share/tc_c.yaml"]]
    assert all(x["status"] == "passed" for x in runs)
    assert runs[0]["admin"] is None and stopped[0] == ("android", "emulator-5554", "com.sharpsell.salesdemo")
    assert runs[1]["admin"]["applied"] == f"{LMS} | MODE=locked" and runs[1]["admin"]["has_evidence"]
    assert runs[2]["admin"]["applied"] == "set consent level | LEVEL=l2"  # lms is locked already
    assert len(stopped) == 3  # the app is closed before every run, so it reads the settings again

    out = Path(runs[1]["report_dir"])
    args = json.loads((out / "admin" / "evidence" / "args.json").read_text())
    assert args["opts"]["-p"] == "web" and args["opts"]["--headless"] and args["flows" if "flows" in args else "argv"][-1] == "setup.yaml"
    assert args["env"]["LOGIN_EMAIL"] == "qa-admin@example.com" and args["env"]["LOGIN_OTP"] == "000000"  # the admin, not the seller
    setup = (out / "admin" / "suite" / "setup.yaml").read_text()
    assert "file: actions/set_source.yaml" in setup and 'SOURCE: "lms"' in setup and 'MODE: "locked"' in setup and 'ENABLED: ""' in setup
    app_args = json.loads((out / "evidence" / "args.json").read_text())
    assert app_args["env"]["LOGIN_EMAIL"] == "seller@example.com"

    d = _settled(client, job_id)  # put back on its own once no run needs them
    assert d["changed"] == ""
    back = (Path(runs[2]["report_dir"]) / "admin-back" / "suite" / "setup.yaml").read_text()
    assert 'MODE: "open"' in back and 'LEVEL: "l1"' in back
    assert client.get("/api/admin-setup/changed").json() == []


def test_failed_admin_setup_runs_no_app_test(client, sample_pdf, admin_login, stopped, monkeypatch):
    job_id = make_job(client, sample_pdf, admin_url=ADMIN)
    wait_for(client, job_id)
    files = _flows(job_id, {"tc_a": ["set number masking | MASKING=on"]})
    client.put(f"/api/jobs/{job_id}/admin-setup", json={"normal": {"set number masking": {"MASKING": "off"}}})
    monkeypatch.setenv("FAKE_MAESTRO_FAIL", "Admin setup")
    run = wait_run(client, client.post(f"/api/jobs/{job_id}/runs", json={
        "platform": "android", "device_id": "emulator-5554", "flows": files, "source": "job"}).json()["id"])
    assert run["status"] == "error" and "Admin setup failed, so the app test did not run" in run["error"]
    assert run["admin"]["status"] == "failed" and "Element not found" in run["admin"]["error"]
    assert run["admin"]["shot"].startswith("admin/evidence/") and client.get(f"/api/runs/{run['id']}/files/{run['admin']['shot']}").status_code == 200
    assert not (Path(run["report_dir"]) / "evidence").exists() and stopped == []  # the app wasn't touched
    # it may have changed half of it: put back all the same
    assert _settled(client, job_id)["changed"] == ""


def test_put_back_after_a_stop_and_jobs_without_an_admin_url(client, sample_pdf, admin_login, stopped):
    from app.maestro import admin_setup

    job_id = make_job(client, sample_pdf)  # no admin URL: as before
    wait_for(client, job_id)
    plain = _flows(job_id, {"tc_b": []})
    run = wait_run(client, client.post(f"/api/jobs/{job_id}/runs", json={
        "platform": "android", "device_id": "emulator-5554", "flows": plain, "source": "job"}).json()["id"])
    assert run["status"] == "passed" and run["admin"] is None and stopped == []
    needy = _flows(job_id, {"tc_a": [f"{LMS} | MODE=locked"]})
    r = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "android", "device_id": "emulator-5554", "flows": needy, "source": "job"})
    assert r.status_code == 400 and "Admin web app URL" in r.json()["detail"]
    assert client.put(f"/api/jobs/{job_id}/admin-setup", json={"url": "ftp://x"}).status_code == 400

    # Test Pilot stopped in the middle of a setup: the value is unknown, so it is shown and can be put back
    admin_setup.save_normal(ADMIN, {LMS: {"MODE": "open"}})
    admin_setup.mark(ADMIN, {LMS: {"MODE": "locked"}}, unknown=True)
    assert client.get("/api/admin-setup/changed").json() == [{"url": ADMIN.rstrip("/"), "back": {LMS: {"MODE": "open"}},
                                                              "text": f"{LMS} | MODE=open"}]
    assert client.post("/api/admin-setup/put-back", json={"url": ADMIN}).json() == {"ok": True}
    assert client.get("/api/admin-setup/changed").json() == []
    assert client.post("/api/admin-setup/put-back", json={"url": ADMIN}).status_code == 404


def test_cases_show_admin_lines_they_cant_use(client, sample_pdf):
    job_id = make_job(client, sample_pdf, admin_url=ADMIN)
    wait_for(client, job_id)
    r = client.post(f"/api/jobs/{job_id}/testcases", json={
        "title": "Locked source", "type": "auto_e2e", "priority": "P1", "platforms": ["android"], "steps": ["Open share"],
        "expected": "Locked", "preconditions": "Admin: set source | SOURCE=lms | MODE=locked\nAdmin: set colour | X=1"})
    assert r.status_code == 200, r.text
    case = next(c for c in client.get(f"/api/jobs/{job_id}/testcases").json()["cases"] if c["title"] == "Locked source")
    assert case["admin"]["settings"] == f"{LMS} | MODE=locked" and "not an admin action" in case["admin"]["problems"][0]
    d = client.get(f"/api/jobs/{job_id}/admin-setup").json()
    assert d["problems"][0]["tc_id"] == case["tc_id"] and d["settings"][0]["params"][0]["used_by"] == [case["tc_id"]]


def test_step_7_blocks_a_case_whose_admin_setup_failed_without_an_ai_fix(client, sample_pdf, admin_login, stopped, monkeypatch):
    from app.config import get_settings

    job_id = make_job(client, sample_pdf, admin_url=ADMIN)
    wait_for(client, job_id)
    req = client.get(f"/api/jobs/{job_id}/requirements").json()[0]["req_id"]
    tc = client.post(f"/api/jobs/{job_id}/testcases", json={
        "title": "Numbers are masked", "requirement_ids": [req], "priority": "P1", "type": "auto_e2e", "platforms": ["web"],
        "preconditions": "Logged in\nAdmin: set number masking | MASKING=on", "steps": ["Open share"], "expected": "Masked"}).json()["tc_id"]
    client.put(f"/api/jobs/{job_id}/admin-setup", json={"normal": {"set number masking": {"MASKING": "off"}}})
    client.put(f"/api/jobs/{job_id}/generated/selection", json={"tc_ids": [tc]})
    monkeypatch.setenv("FAKE_MAESTRO_FAIL", "Admin setup")
    assert client.post(f"/api/jobs/{job_id}/testcases/approve").status_code == 200
    wait_for(client, job_id)

    flow = next(f for f in client.get(f"/api/jobs/{job_id}/generated").json()["flows"] if f["tc_id"] == tc)
    assert flow["state"] == "blocked" and flow["blocked_reason"] == "admin_setup" and flow["attempts"] == 0  # no AI fix
    assert "admin" in flow["last_error"].lower()
    text = (get_settings().job_dir(job_id) / "suite" / flow["path"]).read_text()
    assert "# Admin: set number masking | MASKING=on" in text  # copied from the case by code, not the AI
    runs = client.get(f"/api/jobs/{job_id}/runs").json()
    assert runs and all(r["admin"]["status"] == "failed" for r in runs if r["admin"]) and not any(
        (Path(r["report_dir"]) / "evidence").exists() for r in runs)
    s9 = next(s for s in client.get(f"/api/jobs/{job_id}").json()["steps"] if s["key"] == "s9_report")
    assert "No finished run with results" in s9["error"]  # no app test ran
    assert _settled(client, job_id)["changed"] == ""  # put back after the step


def test_a_browser_crash_in_the_admin_setup_is_retried(tmp_path):
    from app.maestro.runner import browser_lost

    log = tmp_path / "maestro.log"
    log.write_text("[ERROR] CommandFailed: invalid session id: session deleted as the browser has closed the connection\n")
    assert browser_lost(log)
    log.write_text("[ERROR] Element not found: id: admin_share_config_edit\n")
    assert not browser_lost(log) and not browser_lost(tmp_path / "missing.log")
