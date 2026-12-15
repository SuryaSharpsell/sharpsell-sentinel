"""M3: step 3 plan, step 4 approve, versions, diff, export and re-upload (fake AI)."""
from __future__ import annotations

import csv
import io
import json

import openpyxl
import pytest

from tests.conftest import fake_llm, wait_for

FIGMA = "https://www.figma.com/design/KEY123/CommWiz"


def start_job(client, pdf, cases_file=None, name="CommWiz Share") -> str:
    files = {"prd": ("prd.pdf", pdf.open("rb"), "application/pdf")}
    if cases_file:
        files["testcases"] = (cases_file.name, cases_file.open("rb"), "text/csv")
    r = client.post("/api/jobs", data={"name": name, "feature_key": "cw", "app": "common", "environment": "dev",
                                       "figma_links": FIGMA, "web_url": "https://dev.example.com"}, files=files)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def use_fake(fn):
    from app.agents import claude

    claude.set_fake_responder(fn)


def by_tc(cases):
    return {c["tc_id"]: c for c in cases}


# ------------------------------------------------------------------ step 3 + 4
def test_plan_from_requirements_and_uploaded_cases(client, sample_pdf, sample_csv):
    job_id = start_job(client, sample_pdf, sample_csv)
    job = wait_for(client, job_id)
    assert job["status"] == "waiting" and job["current_step"] == "s4_review"
    steps = {s["key"]: s for s in job["steps"]}
    assert steps["s3_plan"]["status"] == "done" and steps["s3_plan"]["summary"].startswith("v1: 4 cases")
    assert steps["s4_review"]["status"] == "waiting"
    assert job["plan"] == {"version": 1, "source": "ai", "approved": False, "cases": 4}

    vs = client.get(f"/api/jobs/{job_id}/testcases/versions").json()
    assert [(v["version_no"], v["source"], v["locked"]) for v in vs] == [(1, "ai", False), (0, "uploaded", True)]
    v0 = client.get(f"/api/jobs/{job_id}/testcases", params={"version": "uploaded"}).json()
    assert [c["tc_id"] for c in v0["cases"]] == ["U-001", "U-002"]
    assert v0["cases"][1]["steps"] == ["Tap opted-out recipient"] and v0["cases"][1]["notes"] == "flaky on web"

    plan = client.get(f"/api/jobs/{job_id}/testcases").json()
    cases = plan["cases"]
    assert [c["tc_id"] for c in cases] == ["TC-CW-001", "TC-CW-002", "TC-CW-003", "TC-CW-004"]
    assert all(c["type"] and c["reason"] and c["priority"] for c in cases)
    assert {c["source_tc_id"] for c in cases} == {"U-001", "U-002", None}  # uploaded cases are linked
    assert plan["coverage"]["uncovered"] == [] and plan["coverage"]["covered"] == 2
    manual = [c for c in cases if c["type"].startswith("manual_")]
    assert manual and all(c["automation_path"] for c in manual)

    events = client.get(f"/api/jobs/{job_id}/events").json()
    assert any(e["type"] == "testcases.version_created" and e["data"]["version"] == 1 for e in events)
    llm = [e for e in events if "Waiting for you" in e["message"]]
    assert llm, "step 4 logs that it waits"


def test_prompt_includes_rubric_and_context(client, sample_pdf, sample_csv):
    seen = {}

    def spy(prompt, user):
        if prompt == "s3_plan":
            seen["user"] = user
        return fake_llm(prompt, user)

    use_fake(spy)
    from app.agents.claude import load_prompt

    text, version = load_prompt("s3_plan")
    assert "(time-boxed)" in text and "Cost check" in text and "{{" not in text
    assert version == "s3_plan@3+rubric@1"
    job_id = start_job(client, sample_pdf, sample_csv)
    wait_for(client, job_id)
    u = seen["user"]
    assert "REQ-CW-01: Search recipients" in u and "Select recipient" in u  # requirement + Figma frame
    assert "[U-002] Opted out" in u  # uploaded cases
    assert "What is the maximum search length?" in u  # open gap


def test_uncovered_requirement_gets_one_fill_in_call_then_fails(client, sample_pdf):
    calls = []

    def skip_req2(prompt, user):
        out = fake_llm(prompt, user)
        if prompt == "s3_plan":
            calls.append(user)
            data = json.loads(out)
            data["cases"] = [c for c in data["cases"] if c["requirement_ids"] != ["REQ-CW-02"]]
            if len(calls) > 1 and "fill" in ok:
                data["cases"] = json.loads(fake_llm(prompt, user))["cases"]
            return json.dumps(data)
        return out

    ok = {"fill"}
    use_fake(skip_req2)
    job_id = start_job(client, sample_pdf)
    job = wait_for(client, job_id)
    assert job["status"] == "waiting", job
    assert len(calls) == 2 and "These requirements still have no test case" in calls[1] and "REQ-CW-02" in calls[1]
    assert client.get(f"/api/jobs/{job_id}/testcases").json()["coverage"]["uncovered"] == []

    # Without a useful fill-in reply the step fails and names the requirement
    ok.clear()
    calls.clear()
    assert client.post(f"/api/jobs/{job_id}/steps/s3_plan/retry").status_code == 200
    job = wait_for(client, job_id)
    s3 = next(s for s in job["steps"] if s["key"] == "s3_plan")
    assert job["status"] == "failed" and "REQ-CW-02" in s3["error"]
    assert len(client.get(f"/api/jobs/{job_id}/testcases/versions").json()) == 1  # no half plan saved


def test_unused_uploaded_cases_get_their_own_pass(client, sample_pdf, tmp_path):
    f = tmp_path / "extra.csv"
    f.write_text("ID,Title,Steps,Expected\nTC-77,Logout clears session,Tap logout,Login screen shown\n")
    job_id = start_job(client, sample_pdf, f)
    job = wait_for(client, job_id)
    assert job["status"] == "waiting", job
    cases = by_tc(client.get(f"/api/jobs/{job_id}/testcases").json()["cases"])
    assert "TC-77" in cases  # a real uploaded ID is kept
    assert cases["TC-77"]["source_tc_id"] == "TC-77" and cases["TC-77"]["requirement_ids"] == []


def test_invalid_ai_reply_is_retried_once(client, sample_pdf):
    attempts = []

    def bad_first(prompt, user):
        out = fake_llm(prompt, user)
        if prompt == "s3_plan":
            attempts.append(user)
            if len(attempts) == 1:
                data = json.loads(out)
                data["cases"][0].update(type="manual_assisted", automation_path="")
                return json.dumps(data)
        return out

    use_fake(bad_first)
    job = wait_for(client, start_job(client, sample_pdf))
    assert job["status"] == "waiting"
    assert len(attempts) == 2 and attempts[1].endswith("[retry]")


def test_approve_resumes_pipeline_and_locks_version(client, sample_pdf):
    job_id = start_job(client, sample_pdf)
    wait_for(client, job_id)
    r = client.post(f"/api/jobs/{job_id}/testcases/approve")
    assert r.status_code == 200 and r.json()["resumed"] is True and r.json()["uncovered"] == []
    job = wait_for(client, job_id)
    steps = {s["key"]: s for s in job["steps"]}
    assert job["status"] == "done"
    assert steps["s4_review"]["status"] == "done" and steps["s4_review"]["summary"] == "v1 approved"
    assert all(steps[k]["status"] == "done" for k in ("s5_ids", "s6_write_flows", "s7_verify"))
    v = client.get(f"/api/jobs/{job_id}/testcases/versions").json()[0]
    assert v["approved_at"] and v["locked"]


# ------------------------------------------------------------------ versions and edits
def test_edit_in_place_then_copy_on_write_after_approval(client, sample_pdf):
    job_id = start_job(client, sample_pdf)
    wait_for(client, job_id)
    cases = client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]
    c1 = cases[0]

    # Before approval: v1 is edited in place
    r = client.patch(f"/api/testcases/{c1['id']}", json={"priority": "p3", "steps": "1. Open\n2. Tap Share", "platforms": "Android, iOS"})
    assert r.status_code == 200, r.text
    assert r.json()["priority"] == "P3" and r.json()["steps"] == ["Open", "Tap Share"] and r.json()["platforms"] == ["android", "ios"]
    assert [v["version_no"] for v in client.get(f"/api/jobs/{job_id}/testcases/versions").json()] == [1]
    events = client.get(f"/api/jobs/{job_id}/events").json()
    assert any(e["type"] == "testcases.edited" and "priority" in e["message"] for e in events)

    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)

    # First edit after approval: v2 is created from v1; v1 is unchanged
    r = client.patch(f"/api/testcases/{c1['id']}", json={"title": "Search recipients by full name"})
    assert r.status_code == 200
    new_id = r.json()["id"]
    assert new_id != c1["id"]
    vs = client.get(f"/api/jobs/{job_id}/testcases/versions").json()
    assert [(v["version_no"], v["source"], bool(v["approved_at"])) for v in vs] == [(2, "edited", False), (1, "ai", True)]
    v1 = client.get(f"/api/jobs/{job_id}/testcases", params={"version": 1}).json()["cases"]
    assert v1[0]["title"] == c1["title"]

    # Second edit updates v2 in place; old versions can't be edited
    assert client.patch(f"/api/testcases/{new_id}", json={"expected": "Only matching names stay"}).status_code == 200
    assert len(client.get(f"/api/jobs/{job_id}/testcases/versions").json()) == 2
    r = client.patch(f"/api/testcases/{v1[1]['id']}", json={"title": "Nope"})
    assert r.status_code == 409 and "latest version" in r.json()["detail"]

    # Add and delete
    r = client.post(f"/api/jobs/{job_id}/testcases", json={"title": "Back button keeps the search", "requirement_ids": ["REQ-CW-01"],
                                                          "type": "auto_e2e", "priority": "P2", "reason": "Rule 5"})
    assert r.status_code == 200 and r.json()["tc_id"] == "TC-CW-005"
    assert client.post(f"/api/jobs/{job_id}/testcases", json={"title": ""}).status_code == 409
    v2 = client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]
    assert client.delete(f"/api/testcases/{v2[1]['id']}").status_code == 200
    assert len(client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]) == 4
    assert client.patch(f"/api/testcases/{v2[0]['id']}", json={"title": ""}).status_code == 409
    assert client.patch(f"/api/testcases/{v2[0]['id']}", json={"tc_id": v2[2]["tc_id"]}).status_code == 409


def test_regenerate_creates_new_ai_version_and_waits_again(client, sample_pdf):
    job_id = start_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    assert client.post(f"/api/jobs/{job_id}/steps/s3_plan/retry").status_code == 200
    job = wait_for(client, job_id)
    assert job["status"] == "waiting" and job["plan"]["version"] == 2 and job["plan"]["source"] == "ai"


# ------------------------------------------------------------------ diff
def test_diff_groups_fields_and_coverage(client, sample_pdf, sample_csv):
    job_id = start_job(client, sample_pdf, sample_csv)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    cases = client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]
    # v2: change one, delete both REQ-CW-02 cases (coverage lost), add one
    client.patch(f"/api/testcases/{cases[0]['id']}", json={"priority": "P3", "expected": "New expected"})
    v2 = client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]
    for c in v2:
        if c["requirement_ids"] == ["REQ-CW-02"]:
            client.delete(f"/api/testcases/{c['id']}")
    client.post(f"/api/jobs/{job_id}/testcases", json={"title": "Brand new", "requirement_ids": ["REQ-CW-01"]})

    d = client.get(f"/api/jobs/{job_id}/testcases/diff", params={"from": 1, "to": "latest"}).json()
    assert d["summary"] == {"added": 1, "removed": 2, "changed": 1, "unchanged": 1}
    changed = next(r for r in d["rows"] if r["group"] == "changed")
    assert changed["tc_id"] == "TC-CW-001" and changed["changed_fields"] == ["priority", "expected"]
    assert changed["old"]["priority"] != changed["new"]["priority"]
    assert d["coverage"]["lost"] == ["REQ-CW-02"] and d["coverage"]["gained"] == []
    assert d["coverage"]["to_uncovered"] == ["REQ-CW-02"]
    # reverse direction gains it back
    assert client.get(f"/api/jobs/{job_id}/testcases/diff", params={"from": "latest", "to": 1}).json()["coverage"]["gained"] == ["REQ-CW-02"]

    # Uploaded vs AI: matched through the link step 3 saved, so nothing is "removed"
    d0 = client.get(f"/api/jobs/{job_id}/testcases/diff", params={"from": "uploaded", "to": 1}).json()
    assert d0["summary"]["removed"] == 0 and d0["summary"]["changed"] == 2 and d0["summary"]["added"] == 2
    linked = next(r for r in d0["rows"] if r["group"] == "changed")
    assert "tc_id" in linked["changed_fields"] and linked["old"]["tc_id"].startswith("U-")
    assert d0["coverage"]["gained"] == ["REQ-CW-01", "REQ-CW-02"]

    assert client.get(f"/api/jobs/{job_id}/testcases/diff", params={"from": 9}).status_code == 404


# ------------------------------------------------------------------ export and re-upload
def test_export_xlsx_four_sheets_and_csv_bom(client, sample_pdf):
    job_id = start_job(client, sample_pdf)
    wait_for(client, job_id)
    r = client.get(f"/api/jobs/{job_id}/testcases/export", params={"format": "xlsx"})
    assert r.status_code == 200 and 'filename="CW-testcases-v1.xlsx"' in r.headers["content-disposition"]
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Test cases", "Requirements", "Manual list", "Changes"]
    head = [c.value for c in wb["Test cases"][1]]
    assert head[:12] == ["ID", "Title", "Feature", "Requirement", "Priority", "Type", "Reason", "Platforms", "Preconditions", "Steps", "Expected", "Test data"]
    assert wb["Test cases"].max_row == 5 and wb["Test cases"]["J2"].value.startswith("1. ")
    reqs = list(wb["Requirements"].iter_rows(min_row=2, values_only=True))
    assert reqs[0][0] == "REQ-CW-01" and "TC-CW-001" in reqs[0][5]
    manual = list(wb["Manual list"].iter_rows(min_row=2, values_only=True))
    assert manual and all(m[2].startswith("manual_") and m[8] for m in manual)
    assert "Export from Compare" in wb["Changes"]["A1"].value

    r = client.get(f"/api/jobs/{job_id}/testcases/export", params={"format": "csv"})
    assert r.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][:4] == ["ID", "Title", "Feature", "Requirement"] and len(rows) == 5
    assert client.get(f"/api/jobs/{job_id}/testcases/export", params={"format": "pdf"}).status_code == 400


def test_xlsx_round_trip_becomes_new_version_with_exact_diff(client, sample_pdf):
    job_id = start_job(client, sample_pdf)
    wait_for(client, job_id)
    client.post(f"/api/jobs/{job_id}/testcases/approve")
    wait_for(client, job_id)
    before = by_tc(client.get(f"/api/jobs/{job_id}/testcases").json()["cases"])
    xlsx = client.get(f"/api/jobs/{job_id}/testcases/export", params={"format": "xlsx"}).content

    # Edit in "Excel": change a priority, delete a row, add a row without an ID
    wb = openpyxl.load_workbook(io.BytesIO(xlsx))
    ws = wb["Test cases"]
    ws["E2"] = "P3"  # Priority
    ws.delete_rows(3)
    ws.append(["", "Recent recipients first", "", "REQ-CW-01", "P2", "auto_e2e", "Rule 5", "android, ios", "", "1. Open share\n2. Look at list", "Recent first", ""])
    buf = io.BytesIO()
    wb.save(buf)
    r = client.post(f"/api/jobs/{job_id}/testcases/upload",
                    files={"file": ("edited.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["version"]["version_no"] == 2 and out["version"]["source"] == "edited" and out["base"] == 1
    assert out["summary"] == {"added": 1, "removed": 1, "changed": 1, "unchanged": 2}

    d = client.get(f"/api/jobs/{job_id}/testcases/diff", params={"from": 1, "to": 2}).json()
    changed = next(x for x in d["rows"] if x["group"] == "changed")
    assert changed["tc_id"] == "TC-CW-001" and changed["changed_fields"] == ["priority"]
    added = next(x for x in d["rows"] if x["group"] == "added")
    assert added["tc_id"] == "TC-CW-005" and added["new"]["steps"] == ["Open share", "Look at list"]
    after = by_tc(client.get(f"/api/jobs/{job_id}/testcases").json()["cases"])
    for tc_id in ("TC-CW-003", "TC-CW-004"):  # fields not in the sheet are kept
        assert after[tc_id]["fixtures"] == before[tc_id]["fixtures"]
        assert after[tc_id]["automation_path"] == before[tc_id]["automation_path"]

    # Comparison export fills the Changes sheet
    r = client.get(f"/api/jobs/{job_id}/testcases/export", params={"format": "xlsx", "version": 2, "compare": 1})
    ch = openpyxl.load_workbook(io.BytesIO(r.content))["Changes"]
    assert ch["A1"].value.startswith("v1 → v2: 1 added · 1 removed · 1 changed")
    rows = list(ch.iter_rows(min_row=3, values_only=True))
    assert ("changed", "TC-CW-001", "Priority") == rows[0][:3] and rows[0][4] == "P3"
    assert {r[0] for r in rows} == {"added", "removed", "changed"}

    # Bad uploads
    r = client.post(f"/api/jobs/{job_id}/testcases/upload", files={"file": ("x.txt", b"hi", "text/plain")})
    assert r.status_code == 400
    r = client.post(f"/api/jobs/{job_id}/testcases/upload", files={"file": ("x.csv", b"Title,Steps\nA,B\n", "text/csv")})
    assert r.status_code == 400 and "ID column" in r.json()["detail"]


# ------------------------------------------------------------------ normalising (unit)
def test_normalising_values():
    from app import versions as v

    assert [v.norm_priority(x) for x in ("p1", "High", "critical", "2", "meh")] == ["P1", "P1", "P0", "P2", ""]
    assert v.norm_type("Manual-Assisted") == "manual_assisted" and v.norm_type("Manual") == ""
    assert v.norm_platforms("iPhone, Chrome; android, fax") == ["android", "ios", "web"]
    assert v.split_steps("1. Open\nStep 2) Tap\n\n3- Check") == ["Open", "Tap", "Check"]
    assert v.next_tc_id("CW", ["TC-CW-001", "TC-CW-007", "X"]) == "TC-CW-008"
    rows, warnings = v.rows_from_sheet(
        [{"id": "1", "title": "A", "priority": "urgent", "steps": "Do"}, {"id": "1", "title": "B"}, {"id": "", "steps": "Only steps"}],
        "CW",
    )
    assert [r[0] for r in rows] == ["U-001", "U-002", "U-003"] and rows[2][1]["title"] == "Only steps"
    assert any("appears twice" in w for w in warnings)


@pytest.mark.parametrize("ref,expected", [("latest", 2), (None, 2), ("v1", 1), ("ai", 1), ("uploaded", None), ("approved", None)])
def test_version_refs(client, ref, expected):
    from app import versions as v
    from app.db import session
    from app.db.models import Job

    with session() as s:
        s.add(Job(id="j_x", name="x", feature_key="X", app="common", environment="dev"))
        s.commit()
    v.create_version("j_x", "ai", "", [("TC-X-001", {"title": "t"}, None)])
    v.create_version("j_x", "edited", "", [("TC-X-001", {"title": "u"}, None)])
    got = v.get_version("j_x", ref)
    assert (got.version_no if got else None) == expected


def test_retry_after_credit_error_reuses_finished_parts_and_regenerate_starts_fresh(client, sample_pdf, monkeypatch):
    from app.engine.context import StepError
    from app.engine.steps import s3_plan

    monkeypatch.setattr(s3_plan, "BATCH", 1)  # one requirement per part -> 2 parts
    calls, broke = [], {"on": True}

    def flaky(prompt, user):
        if prompt == "s3_plan":
            calls.append(user)
            if broke["on"] and "REQ-CW-02" in user:
                raise StepError("Your Anthropic credit balance is too low.")
        return fake_llm(prompt, user)

    use_fake(flaky)
    job_id = start_job(client, sample_pdf)
    job = wait_for(client, job_id)
    s3 = next(s for s in job["steps"] if s["key"] == "s3_plan")
    assert job["status"] == "failed" and "credit balance" in s3["error"]
    assert len(calls) == 2

    broke["on"] = False
    calls.clear()
    client.post(f"/api/jobs/{job_id}/steps/s3_plan/retry")
    assert wait_for(client, job_id)["status"] == "waiting"
    assert len(calls) == 1 and "REQ-CW-02" in calls[0]  # part 1 came from the cache
    events = client.get(f"/api/jobs/{job_id}/events").json()
    assert any("REQ-CW-01" in e["message"] and "reused from the last run" in e["message"] for e in events)

    calls.clear()  # Regenerate after success asks the AI for every part again
    client.post(f"/api/jobs/{job_id}/steps/s3_plan/retry")
    wait_for(client, job_id)
    assert len(calls) == 2


def test_api_errors_become_clear_step_errors(monkeypatch):
    import anthropic
    import httpx

    from app.agents import claude
    from app.engine.context import StepError

    def raising(exc):
        class Stream:
            def __enter__(self):
                raise exc

            def __exit__(self, *a):
                return False

        class Client:
            def __init__(self, **kw):
                self.messages = type("M", (), {"stream": lambda self, **kw: Stream()})()

        return Client

    resp = lambda code: httpx.Response(code, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))  # noqa: E731
    cases = [
        (anthropic.BadRequestError("Your credit balance is too low to access the Anthropic API.", response=resp(400), body=None), "Add credits"),
        (anthropic.RateLimitError("slow down", response=resp(429), body=None), "rate limiting"),
        (anthropic.InternalServerError("overloaded", response=resp(529), body=None), "unavailable"),
        (anthropic.PermissionDeniedError("no", response=resp(403), body=None), "HTTP 403"),
    ]
    for exc, text in cases:
        monkeypatch.setattr(anthropic, "Anthropic", raising(exc))
        with pytest.raises(StepError, match=text):
            claude._call("claude-opus-5-5", "sys", [{"role": "user", "content": "hi"}], 100)


def test_local_review_pass_applies_the_rubric(client, monkeypatch):
    """(client sets up the fake AI.) Local models get a review pass: yes/no facts per case -> rubric type in code, rule 2 companions, rule 6 sessions."""
    from types import SimpleNamespace

    from app.agents.schemas import CaseItem
    from app.db.models import PrdGap, Requirement
    from app.engine.steps import s3_plan

    def req(rid, ref):
        return Requirement(job_id="j", req_id=rid, title=f"Title {rid}", text="Some text", acceptance_criteria_json="[]", source_ref=ref)

    def case(title, rid, typ="auto_e2e"):
        return CaseItem(title=title, requirement_ids=[rid], priority="P1", type=typ, reason="Rule 5: copied",
                        steps=["Do it"], expected="It works", automation_path="x" if typ.startswith("manual") else "")

    reqs = [req("REQ-A-01", "prd.pdf · p.1 § Send"), req("REQ-A-02", "prd.pdf · p.2 § Consent")]
    cases = [case("Message is delivered on WhatsApp", "REQ-A-01"), case("Reply webhook updates the thread", "REQ-A-01"),
             case("Consent level goes to 1", "REQ-A-02"), case("Consent level drops to -1 on block", "REQ-A-02"),
             case("Session one", "REQ-A-02", "manual_exploratory")]
    monkeypatch.setattr(s3_plan, "_open_gaps", lambda _id: [PrdGap(job_id="j", question="When does consent reset?", source_ref="prd.pdf · p.2 § Consent")])
    import tempfile
    from pathlib import Path
    d = Path(tempfile.mkdtemp())
    ctx = SimpleNamespace(job_id=None, step_key="s3_plan", job_dir=d, log=lambda *a, **k: None, progress=lambda *a: None,
                          check_cancel=lambda: None, app_note=lambda: "", artifacts_dir=lambda sub=None: d / "artifacts" / (sub or ""))
    out = s3_plan._review(ctx, cases, reqs)
    by = {c.title: c for c in out}
    assert by["Message is delivered on WhatsApp"].type == "auto_stubbed"
    assert by["Message is delivered on WhatsApp"].reason == "Rule 2: placeholder reason 1"  # model's "Rule 5:" replaced
    assert by["Message is delivered on WhatsApp"].priority == "P0" and by["Consent level drops to -1 on block"].priority == "P1"
    companions = [c for c in out if c.title.startswith("Once per release")]
    assert len(companions) == 1 and companions[0].type == "manual_assisted" and "Meta webhooks" in companions[0].title
    assert by["Consent level goes to 1"].type == "auto_e2e" and by["Consent level goes to 1"].reason.startswith("Rule 4: the one end-to-end")
    assert by["Consent level drops to -1 on block"].type == "auto_lower"
    assert by["Session one"].type == "manual_exploratory" and by["Session one"].reason == "Rule 5: copied"  # left alone
    explore = [c for c in out if c.title.startswith("Explore:")]
    assert len(explore) == 1 and explore[0].type == "manual_exploratory" and explore[0].requirement_ids[0].startswith("REQ-A-")
    assert "When does consent reset?" in explore[0].notes


def test_job_from_test_cases_keeps_them_groups_them_and_suggests_missing(client, tmp_path):
    from tests.test_runs import FIGMA

    sheet = tmp_path / "cases.csv"
    sheet.write_text("ID,Title,Module,Steps,Expected,Priority\n"
                     "CW-12,Share a poster to a recent recipient,share flow,Open share > Pick recent,Confirm Recipient opens,P0\n"
                     "CW-13,Open a conversation,Conversation screen,Open chats > Tap a chat,Messages show,\n"
                     "14,Search recipients,,Open share > Type a name,Matches show,P2\n")
    data = {"name": "Commwiz QA cases", "feature_key": "CW", "app": "standalone", "environment": "uat",
            "figma_links": FIGMA, "web_url": "https://dev.example.com", "source": "testcases"}
    r = client.post("/api/jobs", data=data)
    assert r.status_code == 400 and "test case sheet" in r.json()["detail"]
    r = client.post("/api/jobs", data=data, files={"testcases": ("cases.csv", sheet.open("rb"), "text/csv")})
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    job = wait_for(client, job_id)
    steps = {s["key"]: s for s in job["steps"]}
    assert job["status"] != "failed", [(k, v["error"]) for k, v in steps.items() if v["error"]]
    assert job["source"] == "testcases" and steps["s2_requirements"]["summary"] == "No PRD: the test cases are the plan"
    assert job["status"] == "waiting" and steps["s4_review"]["status"] == "waiting"
    plan = client.get(f"/api/jobs/{job_id}/testcases").json()["cases"]
    by = {c["tc_id"]: c for c in plan}
    # the team's IDs, titles and Feature column are kept; "share flow" gets one spelling
    assert by["CW-12"]["title"] == "Share a poster to a recent recipient" and by["CW-12"]["group"] == "Share flow"
    assert by["CW-13"]["group"] == "Conversation screen" and by["CW-12"]["origin"] == "uploaded"
    row14 = next(c for c in plan if c["source_tc_id"] == "U-014")
    assert row14["tc_id"].startswith("TC-CW-") and row14["group"] == "Share flow"  # no Feature: grouped by the AI
    sug = [c for c in plan if c["origin"] == "suggested"]
    assert len(sug) == 1 and sug[0]["notes"].startswith("Suggested by Test Pilot. Missing:") and sug[0]["group"] == "Share flow"
    # the group can be edited before approving
    r = client.patch(f"/api/testcases/{by['CW-13']['id']}", json={"group": "conversation  screens"})
    assert r.status_code == 200 and r.json()["group"] == "Conversation screens"


def test_cases_a_reply_leaves_out_are_asked_again_and_never_saved_without_a_type(client, tmp_path, monkeypatch):
    from app.agents import fake
    from app.engine.steps.s3_plan import UNSORTED
    from tests.test_runs import FIGMA

    real = fake._cases_as_plan

    def forgetful(user: str) -> dict:  # like a small local model: the batch reply skips cases
        out = real(user)
        first_pass = "Test cases to prepare (" in user
        out["cases"] = [c for c in out["cases"] if c["from_uploaded"] != "CW-13" and not (first_pass and c["from_uploaded"] == "CW-12")]
        return out

    monkeypatch.setattr(fake, "_cases_as_plan", forgetful)
    sheet = tmp_path / "cases.csv"
    sheet.write_text("ID,Title,Module,Steps,Expected,Priority\n"
                     "CW-11,Open the share sheet,share flow,Open share,Sheet shows,P0\n"
                     "CW-12,Share a poster to a recent recipient,share flow,Open share > Pick recent,Confirm Recipient opens,P0\n"
                     "CW-13,Open a conversation,Conversation screen,Open chats > Tap a chat,Messages show,P1\n")
    data = {"name": "Forgetful model", "feature_key": "CW", "app": "standalone", "environment": "uat",
            "figma_links": FIGMA, "web_url": "https://dev.example.com", "source": "testcases"}
    r = client.post("/api/jobs", data=data, files={"testcases": ("cases.csv", sheet.open("rb"), "text/csv")})
    job = wait_for(client, r.json()["id"])
    plan = {c["tc_id"]: c for c in client.get(f"/api/jobs/{job['id']}/testcases").json()["cases"]}
    assert plan["CW-12"]["type"] and plan["CW-12"]["reason"] != UNSORTED  # asked again: prepared
    assert plan["CW-13"]["type"] == "manual_assisted" and plan["CW-13"]["reason"] == UNSORTED  # still left out: flagged
    assert all(c["type"] for c in plan.values())
    msgs = [e["message"] for e in client.get(f"/api/jobs/{job["id"]}/events?after=0").json()]
    assert any("1 case(s) still unsorted" in m and "CW-13" in m for m in msgs)
