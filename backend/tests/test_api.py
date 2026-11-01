from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import figma_transport, wait_for


@pytest.fixture
def client(monkeypatch):
    from app.engine.steps import s1_ingest
    from app.parsers.figma import FigmaClient

    monkeypatch.setattr(s1_ingest, "FigmaClient", lambda token: FigmaClient(token, transport=figma_transport()))

    class FakeResp:
        status_code = 200

    monkeypatch.setattr(s1_ingest.httpx, "get", lambda *a, **k: FakeResp())
    from app.main import app

    with TestClient(app) as c:
        yield c


def test_meta(client):
    m = client.get("/api/meta").json()
    assert {a["key"] for a in m["apps"]} == {"common", "standalone"}
    assert len(m["steps"]) == 9
    assert m["checks"]["anthropic_key"] is True


def test_dry_run_ticks_through_all_steps_and_replays(client):
    r = client.post("/api/jobs", data={"name": "Demo job", "app": "common", "environment": "dev", "dry_run": "true"})
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    job = wait_for(client, job_id)
    assert job["status"] == "done"
    assert [s["status"] for s in job["steps"]] == ["done"] * 9

    events = client.get(f"/api/jobs/{job_id}/events").json()
    running = [e["step"] for e in events if e["type"] == "step.status" and e["status"] == "running"]
    assert len(running) == 9
    later = client.get(f"/api/jobs/{job_id}/events", params={"after": events[5]["id"]}).json()
    assert later[0]["id"] == events[6]["id"]

    with client.websocket_connect(f"/ws/jobs/{job_id}?after={events[-3]['id']}") as ws:
        got = [ws.receive_json() for _ in range(2)]
    assert [g["id"] for g in got] == [events[-2]["id"], events[-1]["id"]]


def test_validation(client, sample_pdf):
    r = client.post("/api/jobs", data={"name": "X", "app": "common", "environment": "prod", "dry_run": "true"})
    assert r.status_code == 400 and "prod" in r.json()["detail"]
    r = client.post("/api/jobs", data={"name": "X", "app": "common", "environment": "dev"})
    assert r.status_code == 400 and "PRD" in r.json()["detail"]
    with sample_pdf.open("rb") as f:
        r = client.post("/api/jobs", data={"name": "X", "app": "common", "environment": "dev"},
                        files={"prd": ("prd.pdf", f, "application/pdf")})
    assert r.status_code == 400 and "Figma" in r.json()["detail"]


def test_real_job_ingest_and_requirements(client, sample_pdf, sample_csv, ios_app_zip):
    with sample_pdf.open("rb") as prd, sample_csv.open("rb") as tc, ios_app_zip.open("rb") as ios:
        r = client.post(
            "/api/jobs",
            data={"name": "CommWiz Share", "feature_key": "cw", "app": "common", "environment": "dev",
                  "figma_links": "https://www.figma.com/design/KEY123/CommWiz", "web_url": "https://dev.example.com"},
            files={"prd": ("prd.pdf", prd, "application/pdf"), "testcases": ("cases.csv", tc, "text/csv"),
                   "ios_app": ("Runner.app.zip", ios, "application/zip")},
        )
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    job = wait_for(client, job_id)
    assert job["status"] == "done", job
    statuses = {s["key"]: s["status"] for s in job["steps"]}
    assert statuses["s1_ingest"] == "done" and statuses["s2_requirements"] == "done"
    assert statuses["s3_plan"] == "skipped"
    s1 = next(s for s in job["steps"] if s["key"] == "s1_ingest")
    assert "2 Figma frames" in s1["summary"] and "2 uploaded test cases" in s1["summary"]

    reqs = client.get(f"/api/jobs/{job_id}/requirements").json()
    assert [r["req_id"] for r in reqs] == ["REQ-CW-01", "REQ-CW-02"]
    screens = client.get(f"/api/jobs/{job_id}/screens").json()
    assert screens[0]["name"] == "Select recipient" and screens[0]["has_image"]
    assert client.get(f"/api/screens/{screens[0]['id']}/image").status_code == 200

    gaps = client.get(f"/api/jobs/{job_id}/gaps").json()
    assert len(gaps) == 1 and gaps[0]["severity"] == "high"
    g = client.patch(f"/api/gaps/{gaps[0]['id']}", json={"answer": "40 characters"}).json()
    assert g["status"] == "answered"

    # Retry step 2: answered gap is kept, and the same question is not added again
    assert client.post(f"/api/jobs/{job_id}/steps/s2_requirements/retry").status_code == 200
    job = wait_for(client, job_id)
    assert job["status"] == "done"
    gaps = client.get(f"/api/jobs/{job_id}/gaps").json()
    assert len(gaps) == 1 and gaps[0]["answer"] == "40 characters"
    assert job["ai_usage"]["calls"] == 2


def test_missing_figma_token_fails_step_with_clear_message(client, sample_pdf, monkeypatch):
    from app import config

    monkeypatch.delenv("FIGMA_TOKEN")
    config.get_settings.cache_clear()
    with sample_pdf.open("rb") as prd:
        r = client.post(
            "/api/jobs",
            data={"name": "No token", "app": "common", "environment": "dev",
                  "figma_links": "https://www.figma.com/file/KEY123/x", "web_url": "https://dev.example.com"},
            files={"prd": ("prd.pdf", prd, "application/pdf")},
        )
    job = wait_for(client, r.json()["id"])
    assert job["status"] == "failed"
    s1 = job["steps"][0]
    assert s1["status"] == "failed" and "FIGMA_TOKEN" in s1["error"]


def test_cancel_and_retry(client, monkeypatch):
    from app.engine.steps import stubs

    monkeypatch.setattr(stubs, "DRY_RUN_DELAY", 0.3)
    job_id = client.post("/api/jobs", data={"name": "Cancel me", "app": "standalone", "environment": "uat", "dry_run": "true"}).json()["id"]
    import time

    time.sleep(0.5)
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    job = wait_for(client, job_id)
    assert job["status"] == "cancelled"
    failed = [s for s in job["steps"] if s["status"] == "failed"]
    assert len(failed) == 1 and failed[0]["error"] == "Cancelled by user"
    monkeypatch.setattr(stubs, "DRY_RUN_DELAY", 0.0)
    assert client.post(f"/api/jobs/{job_id}/steps/{failed[0]['key']}/retry").status_code == 200
    assert wait_for(client, job_id)["status"] == "done"
