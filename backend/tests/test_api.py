from __future__ import annotations

from tests.conftest import wait_for


def test_meta(client):
    m = client.get("/api/meta").json()
    assert {a["key"] for a in m["apps"]} == {"common", "standalone", "admin"}
    assert len(m["steps"]) == 8
    assert m["checks"]["anthropic_key"] is True


def test_dry_run_ticks_through_all_steps_and_replays(client):
    r = client.post("/api/jobs", data={"name": "Demo job", "app": "common", "environment": "dev", "dry_run": "true"})
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    job = wait_for(client, job_id)
    assert job["status"] == "done"
    assert [s["status"] for s in job["steps"]] == ["done"] * 8

    events = client.get(f"/api/jobs/{job_id}/events").json()
    running = [e["step"] for e in events if e["type"] == "step.status" and e["status"] == "running"]
    assert len(running) == 8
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
    assert job["status"] == "waiting", job
    statuses = {s["key"]: s["status"] for s in job["steps"]}
    assert statuses["s1_ingest"] == "done" and statuses["s2_requirements"] == "done"
    assert statuses["s3_plan"] == "done" and statuses["s4_review"] == "waiting"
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
    assert job["status"] == "waiting"
    gaps = client.get(f"/api/jobs/{job_id}/gaps").json()
    assert len(gaps) == 1 and gaps[0]["answer"] == "40 characters"
    assert job["ai_usage"]["calls"] == 4  # step 2 and step 3, twice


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


def test_several_prd_files_and_a_notion_page(client, sample_pdf, sample_docx):
    from tests.conftest import NOTION_PAGE

    with sample_pdf.open("rb") as a, sample_docx.open("rb") as b:
        r = client.post(
            "/api/jobs",
            data={"name": "Share v2", "feature_key": "SV", "app": "common", "environment": "dev",
                  "prd_links": f"https://www.notion.so/sharpsell/Share-v2-PRD-{NOTION_PAGE}",
                  "figma_links": "https://www.figma.com/design/KEY123/CommWiz", "web_url": "https://dev.example.com"},
            files=[("prd", ("prd.pdf", a, "application/pdf")),
                   ("prd", ("rules.docx", b, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
        )
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    assert [i["kind"] for i in r.json()["inputs"]].count("prd") == 2
    job = wait_for(client, job_id)
    s1 = job["steps"][0]
    assert s1["status"] == "done", s1
    assert s1["summary"].startswith("PRD 3 docs")
    md = client.get(f"/api/jobs/{job_id}/prd.md").text
    assert "<!-- doc 1: prd.pdf -->" in md and "<!-- doc 2: rules.docx -->" in md and "<!-- doc 3: Notion: Share v2 PRD -->" in md
    reqs = client.get(f"/api/jobs/{job_id}/requirements").json()
    assert reqs[0]["source_ref"].startswith("p.1")  # fake AI echoes its own refs; real refs come from the prompt
    events = client.get(f"/api/jobs/{job_id}/events").json()
    assert any("Read Notion page “Share v2 PRD”" in e["message"] for e in events)


def test_notion_link_without_token_fails_clearly(client, monkeypatch):
    from app import config
    from tests.conftest import NOTION_PAGE

    monkeypatch.delenv("NOTION_TOKEN")
    config.get_settings.cache_clear()
    r = client.post("/api/jobs", data={"name": "N", "app": "common", "environment": "dev",
                                       "prd_links": f"https://www.notion.so/{NOTION_PAGE}",
                                       "figma_links": "https://www.figma.com/file/KEY123/x", "web_url": "https://dev.example.com"})
    assert r.status_code == 200, r.text
    s1 = wait_for(client, r.json()["id"])["steps"][0]
    assert s1["status"] == "failed" and "NOTION_TOKEN" in s1["error"]
    bad = client.post("/api/jobs", data={"name": "N", "app": "common", "environment": "dev",
                                         "prd_links": "https://example.com/page", "web_url": "https://x.example",
                                         "figma_links": "https://www.figma.com/file/KEY123/x"})
    assert bad.status_code == 400 and "Notion" in bad.json()["detail"]


def test_merge_plan_combines_duplicates_in_code():
    from app.agents.schemas import GapItem, MergePlan, ReqItem, RequirementsOut
    from app.engine.steps.s2_requirements import apply_merge, merge_input

    r = lambda t, ref, ac: ReqItem(title=t, text=f"{t} text", acceptance_criteria=ac, source_ref=ref)  # noqa: E731
    g = lambda q, sev="medium": GapItem(question=q, severity=sev)  # noqa: E731
    c = RequirementsOut(
        requirements=[r("Search", "p.1", ["a", "b"]), r("Opt out", "p.2", ["c"]), r("Search by name", "p.9", ["b", "d"]),
                      r("Template", "p.3", ["e"])],
        gaps=[g("Max length?"), g("Offline?"), g("Maximum search length?", "high"), g("Sort order?")],
    )
    text = merge_input(c)
    assert "R3 [p.9] Search by name" in text and "G4 Sort order?" in text
    # AI lists the clearest first (R3), plus junk: a repeated index and an out-of-range number
    out = apply_merge(c, MergePlan(requirement_groups=[[3, 1], [1, 2], [7, 8]], gap_groups=[[1, 3]], drop_gaps=[2, 99]))
    assert [x.title for x in out.requirements] == ["Search by name", "Opt out", "Template"]
    assert out.requirements[0].acceptance_criteria == ["b", "d", "a"] and out.requirements[0].source_ref == "p.9, p.1"
    assert [x.question for x in out.gaps] == ["Max length?", "Sort order?"] and out.gaps[0].severity == "high"


def test_retry_reuses_prd_parts_that_did_not_change(client, sample_pdf, monkeypatch):
    from app.agents import claude
    from app.engine.steps import s2_requirements
    from tests.conftest import fake_llm

    monkeypatch.setattr(s2_requirements, "chunk_sections", lambda secs, max_chars=14000: [[s] for s in secs])  # 1 part per section
    calls = []
    claude.set_fake_responder(lambda p, u: (calls.append(p), fake_llm(p, u))[1])
    with sample_pdf.open("rb") as f:
        r = client.post("/api/jobs", data={"name": "Cache", "feature_key": "CA", "app": "common", "environment": "dev",
                                           "figma_links": "https://www.figma.com/design/KEY123/x", "web_url": "https://dev.example.com"},
                        files={"prd": ("prd.pdf", f, "application/pdf")})
    job_id = r.json()["id"]
    wait_for(client, job_id)
    first = calls.count("s2_requirements")
    assert first >= 2 and calls.count("s2_merge") == 1
    calls.clear()
    client.post(f"/api/jobs/{job_id}/steps/s2_requirements/retry")
    wait_for(client, job_id)
    assert calls.count("s2_requirements") == 0 and calls.count("s2_merge") == 1
    events = client.get(f"/api/jobs/{job_id}/events").json()
    assert any("reused from the last run" in e["message"] for e in events)
