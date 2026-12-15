"""M4: devices, flows, Maestro runs with live steps, evidence, step 8 and step 9 (fake maestro, fake devices)."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from app.maestro.devices import install_build as REAL_INSTALL  # before conftest swaps in a fake
from tests.conftest import wait_for

FIGMA = "https://www.figma.com/design/KEY123/CommWiz"


def make_job(client, sample_pdf, app="standalone", web_url="https://dev.example.com", **extra_files) -> str:
    files = {"prd": ("prd.pdf", sample_pdf.open("rb"), "application/pdf"), **extra_files}
    r = client.post("/api/jobs", data={"name": "Share flow v2", "feature_key": "SF", "app": app, "environment": "uat",
                                       "figma_links": FIGMA, "web_url": web_url}, files=files)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def wait_run(client, run_id, timeout=20) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(f"/api/runs/{run_id}").json()
        if r["status"] not in ("queued", "running") and not r["active"]:
            return r
        time.sleep(0.05)
    raise AssertionError(f"run did not finish: {r}")


def test_devices_flows_and_boot(client, sample_pdf):
    devs = client.get("/api/devices").json()
    assert {d["platform"] for d in devs} == {"ios", "android", "web"}
    assert client.post("/api/devices/boot", json={"platform": "ios", "id": "SIM-2"}).json()["message"] == "booting SIM-2"
    job_id = make_job(client, sample_pdf)
    fl = {f["file"]: f for f in client.get(f"/api/jobs/{job_id}/flows").json()["flows"]}
    assert set(fl) == {"smoke_1_open.yaml", "unit_search_fail.yaml", "unit_send.yaml", "web/web_smoke_1_open.yaml"}
    assert fl["smoke_1_open.yaml"]["default"] and fl["smoke_1_open.yaml"]["tc_ids"] == ["TC-UI-01"]
    assert not fl["unit_send.yaml"]["default"] and fl["unit_send.yaml"]["excluded_by"] == ["sends-message"]
    assert fl["web/web_smoke_1_open.yaml"]["platform"] == "web"
    assert "name: Share sheet opens" in client.get("/api/flows/smoke_1_open.yaml").json()["yaml"]
    assert client.get("/api/flows/../config.toml").status_code == 404
    meta = client.get("/api/meta").json()["checks"]
    assert meta["maestro_version"] == "2.11.0" and not meta["maestro_mismatch"]


def test_run_streams_steps_and_saves_results_and_evidence(client, sample_pdf):
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    r = client.post(f"/api/jobs/{job_id}/runs", json={"platform": "android", "device_id": "emulator-5554",
                                                      "flows": ["smoke_1_open.yaml", "unit_search_fail.yaml"]})
    assert r.status_code == 200, r.text
    run = wait_run(client, r.json()["id"])
    assert run["status"] == "failed" and (run["passed"], run["failed"]) == (1, 1) and run["exit_code"] == 1
    assert run["app_id"] == "com.sharpsell.salesdemo"  # standalone android from config
    res = {x["flow_file"]: x for x in run["results"]}
    assert res["smoke_1_open"]["status"] == "passed" and res["smoke_1_open"]["flow_name"] == "Share sheet opens"
    bad = res["unit_search_fail"]
    assert bad["status"] == "failed" and "Element not found" in bad["error"] and bad["failed_step"].startswith("Step 4")
    assert bad["has_screenshot"] and client.get(f"/api/run-results/{bad['id']}/screenshot").status_code == 200

    args = json.loads(Path(run["report_dir"], "evidence", "args.json").read_text())
    assert args["opts"]["--device"] == "emulator-5554" and args["env"]["APP_ID"] == "com.sharpsell.salesdemo"
    assert args["opts"]["--format"] == "HTML-DETAILED" and args["opts"]["--flatten-debug-output"]
    assert args["cwd"].endswith("Maestro")  # run from the suite folder, like run_report.sh

    assert run["has_evidence"]
    assert "Share sheet opens" in client.get(f"/api/runs/{run['id']}/files/evidence.html").text
    assert client.get(f"/api/runs/{run['id']}/files/report.html").status_code == 200
    assert client.get(f"/api/runs/{run['id']}/files/..%2F..%2F..%2F..%2Fconfig.toml").status_code == 404

    events = client.get(f"/api/jobs/{job_id}/events").json()
    steps = [e["data"] for e in events if e["type"] == "run.step" and e["data"].get("kind") == "step"]
    assert {"text": "Tap on id: share_button", "status": "completed"}.items() <= steps[1].items()
    assert any(s["status"] == "failed" and "Element not found" in s["error"] for s in steps)
    flows_done = [e["message"] for e in events if e["type"] == "run.flow"]
    assert flows_done == ["Flow 1 of 2 passed on Android: Share sheet opens", "Flow 2 of 2 failed on Android: Search shows no results"]
    assert any(e["type"] == "run.finished" and "1 passed, 1 failed" in e["message"] for e in events)

    fl = {f["stem"]: f for f in client.get(f"/api/jobs/{job_id}/flows").json()["flows"]}
    assert fl["unit_search_fail"]["results"]["android"]["status"] == "failed"
    assert client.get(f"/api/jobs/{job_id}/runs").json()[0]["id"] == run["id"]


def test_run_validation_install_and_web(client, sample_pdf, ios_app_zip):
    from app.maestro import devices

    job_id = make_job(client, sample_pdf, ios_app=("Runner.app.zip", ios_app_zip.open("rb"), "application/zip"))
    wait_for(client, job_id)
    assert client.post(f"/api/jobs/{job_id}/runs", json={"platform": "ios", "device_id": "SIM-2"}).status_code == 400  # off
    assert client.post(f"/api/jobs/{job_id}/runs", json={"platform": "ios", "device_id": "emulator-5554"}).status_code == 400
    assert client.post(f"/api/jobs/{job_id}/runs", json={"platform": "ios", "device_id": "SIM-1", "flows": ["../x.yaml"]}).status_code == 400

    calls = []
    devices.install_build = lambda *a: calls.append(a) or True  # restored by the autouse fixture's monkeypatch
    run = wait_run(client, client.post(f"/api/jobs/{job_id}/runs", json={"platform": "ios", "device_id": "SIM-1"}).json()["id"])
    assert run["app_id"] == "com.sharpsell.sharpsellapp.dev"  # read from the uploaded build
    assert calls and calls[0][0] == "ios" and str(calls[0][2]).endswith(".app")
    assert {x["flow_file"] for x in run["results"]} == {"smoke_1_open", "unit_search_fail"}  # default suite: no sends-message

    web = wait_run(client, client.post(f"/api/jobs/{job_id}/runs", json={"platform": "web", "flows": ["web/web_smoke_1_open.yaml"],
                                                                     "headless": True}).json()["id"])
    args = json.loads(Path(web["report_dir"], "evidence", "args.json").read_text())
    assert args["opts"]["-p"] == "web" and args["opts"].get("--headless") and "--device" not in args["opts"]
    assert args["opts"]["--screen-size"] == "1440x900"
    assert args["env"]["WEB_URL"] == "https://dev.example.com" and "APP_ID" not in args["env"]


def test_cancel_and_one_run_per_device(client, sample_pdf, monkeypatch):
    monkeypatch.setenv("FAKE_MAESTRO_SLEEP", "0.4")
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    body = {"platform": "android", "device_id": "emulator-5554", "flows": ["smoke_1_open.yaml"]}
    first = client.post(f"/api/jobs/{job_id}/runs", json=body).json()["id"]
    second = client.post(f"/api/jobs/{job_id}/runs", json=body).json()["id"]
    time.sleep(0.6)
    assert client.get(f"/api/runs/{second}").json()["status"] == "queued"
    assert client.post(f"/api/runs/{first}/cancel").status_code == 200
    a = wait_run(client, first)
    b = wait_run(client, second, timeout=30)
    assert a["status"] == "cancelled" and b["status"] == "passed"
    assert b["started_at"] >= a["ended_at"]
    assert client.post(f"/api/runs/{first}/cancel").status_code == 409


def test_steps_8_and_9_run_suite_and_commit_catalog(client, sample_pdf):
    from app.config import get_settings

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    assert client.post(f"/api/jobs/{job_id}/testcases/approve").status_code == 200
    job = wait_for(client, job_id)
    steps = {s["key"]: s for s in job["steps"]}
    assert job["status"] == "done", [(k, v["status"], v["error"]) for k, v in steps.items() if v["error"]]
    assert "s8_run" not in steps  # step 7's suite run is the report's run now
    assert steps["s7_verify"]["status"] == "done" and "100% passed in the suite run" in steps["s7_verify"]["summary"]
    assert steps["s9_report"]["summary"].endswith("web 1/1")  # only a web URL: web/ flows
    assert steps["s9_report"]["summary"].startswith("testpilot/share-flow-v2 @ ")

    repo = get_settings().app_repo_path
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True).stdout.strip()  # noqa: E731
    assert git("branch", "--show-current") == "main"  # the user's checkout is untouched
    assert not (repo / "tests" / "catalog").exists()
    catalog = git("show", "testpilot/share-flow-v2:tests/catalog/share-flow-v2.yaml")
    assert "plan_version: 1" in catalog and "id: TC-SF-001" in catalog and "requirements:" in catalog
    assert git("log", "-1", "--format=%s", "testpilot/share-flow-v2").startswith("Test Pilot: Share flow v2 test catalog")
    summary = json.loads((get_settings().job_dir(job_id) / "artifacts" / "summary.json").read_text())
    assert summary["runs"][0]["platform"] == "web" and summary["coverage"]["uncovered"] == []

    # Running step 9 again with no change adds no commit
    head = git("rev-parse", "testpilot/share-flow-v2")
    client.post(f"/api/jobs/{job_id}/steps/s9_report/retry")
    job = wait_for(client, job_id)
    assert job["status"] == "done" and git("rev-parse", "testpilot/share-flow-v2") == head

    # The Report tab: step 9's summary with the branch; a manual run on another platform before step 8 is left out
    from datetime import datetime, timezone

    from app.db import session
    from app.db.models import Run
    from app.engine.steps.s9_report import latest_runs

    with session() as s:
        s.add(Run(job_id=job_id, platform="ios", device_id="SIM-1", device_name="iPhone Test", status="failed",
                  source="manual", created_at=datetime(2020, 1, 1, tzinfo=timezone.utc)))
        s.commit()
    assert [r.platform for r in latest_runs(job_id)] == ["web"]
    report = client.get(f"/api/jobs/{job_id}/report").json()
    assert report["branch"] == {"name": "testpilot/share-flow-v2", "commit": head[:len(report["branch"]["commit"])], "flows": ["TC-SF-001"]}
    assert report["generated_at"]
    assert [r["platform"] for r in report["runs"]] == ["web"] and set(report["evidence"]) >= {str(report["runs"][0]["run_id"])}
    assert client.get("/api/jobs/nope/report").status_code == 404


def test_step_7_starts_a_device_or_says_there_is_none(client, sample_pdf, monkeypatch, ios_app_zip):
    from app.config import get_settings
    from app.maestro import devices

    sim = {"id": "SIM-2", "name": "iPhone Off", "platform": "ios", "state": "off", "os": ""}
    monkeypatch.setattr(devices, "list_devices", lambda: [dict(sim)])
    monkeypatch.setattr(devices, "boot", lambda platform, id: sim.update(state="booted") or "booting")
    job_id = make_job(client, sample_pdf, web_url="", ios_app=("Runner.app.zip", ios_app_zip.open("rb"), "application/zip"))
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    job = wait_for(client, job_id)
    s7 = next(s for s in job["steps"] if s["key"] == "s7_verify")
    events = [e["message"] for e in client.get(f"/api/jobs/{job_id}/events").json()]
    assert "No iOS device is running: starting one (about a minute)" in events and "Started iPhone Off" in events
    assert s7["status"] == "done", s7

    # device_for on its own: nothing to start, and auto_boot off
    import asyncio

    from app.engine.steps.s7_verify import device_for

    class Ctx:
        settings = get_settings()

        def __init__(self):
            self.msgs = []

        def warn(self, m):
            self.msgs.append(m)

        log = warn

    monkeypatch.setattr(devices, "start_one", lambda p: None)
    c = Ctx()
    assert asyncio.run(device_for(c, "ios", [])) is None
    assert "No iOS simulator or emulator on this Mac to start" in c.msgs[-1]
    monkeypatch.setattr(get_settings(), "auto_boot", False)
    c = Ctx()
    assert asyncio.run(device_for(c, "ios", [])) is None
    assert c.msgs == ["No iOS device is running, so iOS is skipped"]


def test_device_screen(client, monkeypatch):
    from app.maestro import devices

    monkeypatch.setattr(devices, "screen", lambda p, d: (b"\xff\xd8jpeg", "image/jpeg") if d == "emulator-5554" else
                        (_ for _ in ()).throw(devices.DeviceError("not found")))
    r = client.get("/api/devices/android/emulator-5554/screen")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.headers["cache-control"] == "no-store"
    assert client.get("/api/devices/android/emulator-9999/screen").status_code == 404


def test_screen_refuses_odd_device_ids():
    import pytest as _pytest

    from app.maestro import devices

    for bad in [("android", "x; rm -rf /"), ("web", "chromium"), ("ios", "")]:
        with _pytest.raises(devices.DeviceError):
            devices.screen(*bad)


def test_install_again_when_the_app_is_gone(tmp_path, monkeypatch):
    from app.maestro import devices

    monkeypatch.setattr(devices, "_installs_file", lambda: tmp_path / "installs.json")
    calls = []
    present = {"v": True}

    def run(cmd, timeout=30):
        calls.append(cmd)
        if "get_app_container" in cmd and not present["v"]:
            raise devices.DeviceError("No such app")
        return ""
    monkeypatch.setattr(devices, "_run", run)
    build = tmp_path / "Runner.app"
    assert REAL_INSTALL("ios", "SIM-1", build, "abc", "com.x") is True
    assert REAL_INSTALL("ios", "SIM-1", build, "abc", "com.x") is False  # same build, still on the device
    present["v"] = False
    assert REAL_INSTALL("ios", "SIM-1", build, "abc", "com.x") is True  # uninstalled since: install again
    assert sum("install" in c for c in calls) == 2


def test_summary_lines_and_maestro_log_errors(tmp_path):
    from app.maestro.output_parser import parse_summary
    from app.maestro.runner import maestro_log_error

    assert parse_summary("[Failed] Seller logs in (77ms)") == {"status": "failed", "name": "Seller logs in", "seconds": 0.1, "error": ""}
    assert parse_summary("[Passed] Share sheet opens (1m 5s)")["seconds"] == 65
    assert parse_summary('[Failed] Probe (24s) (Assertion is false: "x" is visible)')["error"] == 'Assertion is false: "x" is visible'
    assert parse_summary("2/2 Flows Failed") is None
    log = tmp_path / "maestro.log"
    log.write_text("14:49:47.857 [ERROR] maestro.cli.runner.TestSuiteInteractor.runFlow: Failed to complete flow\n"
                   "maestro.android.DeviceServerDiedException: Device server died during 'deviceInfo' on emulator-5554\n"
                   "\tat maestro.android.AndroidDeviceConnection.onGrpcDeath(AndroidDeviceConnection.kt:319)\n")
    msg = maestro_log_error(log)
    assert msg.startswith("maestro.android.DeviceServerDiedException") and "driver could not start" in msg


def test_run_retries_once_when_the_driver_dies_before_starting(client, sample_pdf, monkeypatch, tmp_path):
    from app.maestro import devices

    resets = []
    monkeypatch.setattr(devices, "reset_maestro_driver", lambda *a: resets.append(a))
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)

    monkeypatch.setenv("FAKE_MAESTRO_DRIVER_DIES", f"1:{tmp_path / 'once'}")
    run = wait_run(client, client.post(f"/api/jobs/{job_id}/runs", json={
        "platform": "android", "device_id": "emulator-5554", "flows": ["smoke_1_open.yaml"]}).json()["id"])
    assert run["status"] == "passed" and resets == [("android", "emulator-5554")]
    assert Path(run["report_dir"], "evidence.attempt1", "maestro.log").exists()
    events = client.get(f"/api/jobs/{job_id}/events").json()
    assert any("restarting it and trying again" in e["message"] for e in events)

    monkeypatch.setenv("FAKE_MAESTRO_DRIVER_DIES", f"9:{tmp_path / 'always'}")
    run = wait_run(client, client.post(f"/api/jobs/{job_id}/runs", json={
        "platform": "android", "device_id": "emulator-5554", "flows": ["smoke_1_open.yaml"]}).json()["id"])
    assert run["status"] in ("error", "failed") and len(resets) == 2
    assert "Close Maestro Studio" in run["error"]


def test_add_or_replace_a_build_on_an_existing_job(client, sample_pdf, ios_app_zip, tmp_path):
    import plistlib
    import zipfile

    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    assert client.get(f"/api/jobs/{job_id}/builds").json()["ios"]["has_build"] is False
    r = client.post(f"/api/jobs/{job_id}/builds", files={"file": ("Runner.app.zip", ios_app_zip.read_bytes(), "application/zip")})
    assert r.status_code == 200, r.text
    assert r.json()["app_id"] == "com.sharpsell.sharpsellapp.dev" and not r.json()["warning"]
    b = client.get(f"/api/jobs/{job_id}/builds").json()["ios"]
    assert b["has_build"] and b["file"] == "Runner.app.zip" and b["version"] == "5.2.0"

    newer = tmp_path / "Runner2.zip"
    with zipfile.ZipFile(newer, "w") as z:
        z.writestr("Other.app/Info.plist", plistlib.dumps({"CFBundleIdentifier": "com.example.other", "CFBundleShortVersionString": "6.0"}))
    r = client.post(f"/api/jobs/{job_id}/builds", files={"file": ("Runner2.zip", newer.read_bytes(), "application/zip")})
    assert r.json()["warning"]  # not one of this app's IDs
    b = client.get(f"/api/jobs/{job_id}/builds").json()["ios"]
    assert b["version"] == "6.0" and b["app_id"] == "com.example.other"
    from app.maestro.runner import build_for

    path, _ = build_for(job_id, "ios")
    assert path.name == "Other.app"  # the old .app was removed
    kinds = [i["kind"] for i in client.get(f"/api/jobs/{job_id}").json()["inputs"]]
    assert kinds.count("ios_app") == 1
    assert client.post(f"/api/jobs/{job_id}/builds", files={"file": ("notes.txt", b"x", "text/plain")}).status_code == 400
    bad = client.post(f"/api/jobs/{job_id}/builds", files={"file": ("broken.zip", b"not a zip", "application/zip")})
    assert bad.status_code == 400


def test_keep_awake_while_anything_works(monkeypatch):
    from app import keepawake

    started = []

    class FakeProc:
        def __init__(self, cmd, **kw):
            started.append(cmd)
            self.done = False

        def poll(self):
            return 0 if self.done else None

        def terminate(self):
            self.done = True

    monkeypatch.setattr(keepawake.shutil, "which", lambda name: "/usr/bin/caffeinate")
    monkeypatch.setattr(keepawake.subprocess, "Popen", FakeProc)
    with keepawake.held():
        with keepawake.held():  # a run inside a step: still one caffeinate
            assert keepawake.active()
        assert keepawake.active()
    assert not keepawake.active() and len(started) == 1
    assert started[0][:2] == ["/usr/bin/caffeinate", "-ims"] and started[0][2:] == ["-w", str(keepawake.os.getpid())]
