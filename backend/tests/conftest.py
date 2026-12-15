from __future__ import annotations

import io
import json
import plistlib
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient


FAKE_DEVICES = [
    {"id": "SIM-1", "name": "iPhone Test", "platform": "ios", "state": "booted", "os": "iOS 18.3"},
    {"id": "SIM-2", "name": "iPhone Off", "platform": "ios", "state": "off", "os": "iOS 18.3"},
    {"id": "emulator-5554", "name": "Pixel Test", "platform": "android", "state": "booted", "os": ""},
    {"id": "chromium", "name": "Chrome (Maestro)", "platform": "web", "state": "booted", "os": ""},
]


def make_app_repo(root: Path) -> Path:
    """A throwaway app repo with a small Maestro suite, so tests never touch the real sharp-sell."""
    import subprocess

    suite = root / "Maestro"
    (suite / "web").mkdir(parents=True)
    (suite / "config.yaml").write_text("flows:\n  - smoke_*\n  - unit_*\nexcludeTags:\n  - sends-message\n")
    (suite / "smoke_1_open.yaml").write_text("# TC-UI-01\nappId: ${APP_ID}\nname: Share sheet opens\ntags:\n  - smoke\n---\n- launchApp\n")
    (suite / "unit_search_fail.yaml").write_text("appId: ${APP_ID}\nname: Search shows no results\ntags:\n  - unit\n---\n- launchApp\n")
    (suite / "unit_send.yaml").write_text("appId: ${APP_ID}\nname: Sends a message\ntags:\n  - sends-message\n---\n- launchApp\n")
    (suite / "web" / "web_smoke_1_open.yaml").write_text("url: x\nname: Share sheet opens (Web)\n---\n- runFlow: ../smoke_1_open.yaml\n")
    (suite / "subflows").mkdir()
    (suite / "subflows" / "open_share_sheet.yaml").write_text("appId: ${APP_ID}\n---\n- launchApp\n")
    (suite / "README.md").write_text("# Test suite\nFlows select by id.\n")
    code = root / "lib" / "share"
    (code / "utils").mkdir(parents=True)
    (code / "utils" / "share_semantics_ids.dart").write_text(
        "abstract final class ShareSemanticsIds {\n  static const String _p = 'share';\n"
        "  /// Share button on the poster.\n  static const String button = '${_p}_button';\n"
        "  static const String unused = '${_p}_unused';\n"
        "  static String recent(int index) => '${_p}_recent_$index';\n"
        "  static String step(ShareStep step) => '${_p}_step_${_snake(step.name)}';\n}\n")
    (code / "share_step.dart").write_text("/// Steps.\nenum ShareStep {\n  selectRecipient,\n\n  /// Confirm or add.\n  recipientDetails,\n  templates,\n}\n")
    (code / "share_widget.dart").write_text(
        "Widget build() => Semantics(identifier: ShareSemanticsIds.button, child: x);\n"
        "Widget row(int i) => Semantics(identifier: ShareSemanticsIds.recent(i), child: y);\n"
        "Widget other() => Semantics(identifier: 'share_literal_title', child: z);\n"
        "Widget body(ShareStep s) => Semantics(identifier: ShareSemanticsIds.step(s), child: w);\n")
    (suite / "make_evidence_report.py").write_text(
        "import sys, pathlib\nrun = pathlib.Path(sys.argv[1])\n"
        "names = [p.parent.name for p in (run / 'evidence').rglob('commands.json')]\n"
        "(run / 'evidence.html').write_text('<html>' + ', '.join(names) + '</html>')\n")
    for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"],
                ["add", "."], ["commit", "-q", "-m", "init"]):
        subprocess.run(["git", "-C", str(root), *cmd], check=True)
    return root


def make_admin_repo(root: Path) -> Path:
    """A throwaway admin panel repo: IDs in code, no Maestro suite yet, and an origin/main to branch from."""
    import subprocess

    code = root / "lib" / "core" / "utils"
    code.mkdir(parents=True)
    (code / "admin_semantics_ids.dart").write_text(
        "abstract final class AdminSemanticsIds {\n  static const String home = 'admin_home';\n}\n")
    (root / "lib" / "home.dart").write_text("Widget build() => Semantics(identifier: AdminSemanticsIds.home, child: x);\n")
    for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"],
                ["add", "."], ["commit", "-q", "-m", "init"], ["update-ref", "refs/remotes/origin/main", "HEAD"]):
        subprocess.run(["git", "-C", str(root), *cmd], check=True)
    return root


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    import sys

    from app.maestro import devices as dev_mod

    repo = make_app_repo(tmp_path / "app-repo")
    example = (Path(__file__).resolve().parents[2] / "config.example.toml").read_text()
    import re as _re

    cfg = tmp_path / "config.toml"
    example = _re.sub(r'^review = true', 'review = false', example, flags=_re.M)  # the review gate has its own test
    example = _re.sub(r'^live_screen = true', 'live_screen = false', example, flags=_re.M)  # no maestro mcp in tests
    admin = make_admin_repo(tmp_path / "admin-repo")
    example, n = _re.subn(r'^repo_path = "[^"]*"', f'repo_path = "{admin}"', example, flags=_re.M)
    assert n == 1  # tests never touch the real admin panel repo
    cfg.write_text(_re.sub(r'^app_repo_path = .*$', f'app_repo_path = "{repo}"', example, flags=_re.M))
    monkeypatch.setenv("TESTPILOT_CONFIG", str(cfg))
    wrapper = tmp_path / "maestro"
    wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {Path(__file__).with_name('fake_maestro.py')} \"$@\"\n")
    wrapper.chmod(0o755)
    monkeypatch.setenv("TESTPILOT_MAESTRO", str(wrapper))
    monkeypatch.setattr(dev_mod, "list_devices", lambda: [dict(d) for d in FAKE_DEVICES])
    installs = []
    monkeypatch.setattr(dev_mod, "install_build", lambda *a: installs.append(a) or True)
    monkeypatch.setattr(dev_mod, "grant_notifications", lambda *a: True)
    monkeypatch.setattr(dev_mod, "boot", lambda platform, id: f"booting {id}")
    for k in ("LOGIN_EMAIL", "LOGIN_OTP", "ADMIN_LOGIN_EMAIL", "ADMIN_LOGIN_OTP"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TESTPILOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("FIGMA_TOKEN", "figma-test")
    monkeypatch.setenv("NOTION_TOKEN", "notion-test")
    from app import config, db
    from app.agents import claude
    from app.engine.steps import stubs

    config.get_settings.cache_clear()
    db.reset_engine()
    monkeypatch.setattr(stubs, "DRY_RUN_DELAY", 0.01)
    from app.agents import fake

    claude.set_fake_responder(fake_llm)
    claude.set_fake_agent(fake.agent)
    yield
    claude.set_fake_responder(None)
    claude.set_fake_agent(None)
    db.reset_engine()
    config.get_settings.cache_clear()


def fake_llm(prompt: str, user: str) -> str:
    if prompt == "s2_requirements":
        if "Recipient" in user:
            return "```json\n" + json.dumps({
                "requirements": [
                    {"title": "Search recipients", "text": "User can search recipients by name.",
                     "acceptance_criteria": ["Typing a name filters the list", "No match shows the empty state"],
                     "source_ref": "p.1 § Recipient selection", "screens": ["Select recipient"]},
                    {"title": "Opted-out recipients", "text": "Opted-out recipients cannot be selected.",
                     "acceptance_criteria": ["Opted-out recipient shows a notice"], "source_ref": "p.1 § Recipient selection"},
                ],
                "gaps": [{"question": "What is the maximum search length?", "why": "Needed for boundary tests",
                          "severity": "high", "source_ref": "p.1"}],
            }) + "\n```"
        return json.dumps({"requirements": [
            {"title": "Choose template", "text": "User picks a template.", "acceptance_criteria": ["Template preview opens"],
             "source_ref": "p.2 § Templates"}], "gaps": []})
    if prompt == "s2_merge":
        return json.dumps({"requirement_groups": [], "gap_groups": [], "drop_gaps": []})
    if prompt in ("s3_plan", "s3_classify", "s3_uploaded", "s3_cases", "s3_missing", "s5_ids", "s7_label"):
        from app.agents import fake

        return fake.respond(prompt, user)
    if prompt == "testcase_columns":
        return json.dumps({"mapping": {}})
    raise AssertionError(f"unexpected prompt {prompt}")


# ------------------------------------------------------------------ sample files
@pytest.fixture
def sample_pdf(tmp_path) -> Path:
    import pymupdf as fitz

    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "CommWiz Share PRD", fontsize=22)
    p1.insert_text((72, 120), "Recipient selection", fontsize=16)
    y = 150
    for line in [
        "Users open the share sheet from Poster of the Day and pick a recipient.",
        "Users can search recipients by name. Recent recipients are listed first.",
        "Opted-out recipients cannot be selected and show a notice explaining why.",
        "The list shows up to 50 recipients and loads more on scroll.",
    ]:
        p1.insert_text((72, y), line, fontsize=11)
        y += 18
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Templates", fontsize=16)
    y = 100
    for line in [
        "After choosing a recipient the user picks a message template.",
        "The template preview shows the poster and the message text before sending.",
    ]:
        p2.insert_text((72, y), line, fontsize=11)
        y += 18
    path = tmp_path / "prd.pdf"
    doc.save(path)
    return path


@pytest.fixture
def sample_docx(tmp_path) -> Path:
    import docx

    d = docx.Document()
    d.add_heading("Recipient selection", level=1)
    d.add_paragraph("Users can search recipients by name. " * 5)
    d.add_paragraph("Recent recipients first", style="List Bullet")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Field", "Rule"
    t.cell(1, 0).text, t.cell(1, 1).text = "Name", "Max 40 characters"
    path = tmp_path / "prd.docx"
    d.save(path)
    return path


@pytest.fixture
def sample_csv(tmp_path) -> Path:
    path = tmp_path / "cases.csv"
    path.write_text(
        "TC No,Test Scenario,Pre-condition,Test Steps,Expected Result,Remarks\n"
        "1,Search recipient,Logged in,Type a name,List filters,\n"
        "2,Opted out,Logged in,Tap opted-out recipient,Notice shown,flaky on web\n"
    )
    return path


@pytest.fixture
def ios_app_zip(tmp_path) -> Path:
    path = tmp_path / "Runner.app.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Runner.app/Info.plist", plistlib.dumps({
            "CFBundleIdentifier": "com.sharpsell.sharpsellapp.dev",
            "CFBundleShortVersionString": "5.2.0",
            "CFBundleSupportedPlatforms": ["iPhoneSimulator"],
        }))
        z.writestr("Runner.app/Runner", b"\x00")
    return path


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


def figma_transport() -> httpx.MockTransport:
    def text(chars):
        return {"id": f"t{abs(hash(chars)) % 999}", "type": "TEXT", "characters": chars}

    frame1 = {"id": "1:2", "name": "Select recipient", "type": "FRAME",
              "children": [text("Select recipient"), text("Search"), {"id": "g", "type": "GROUP", "children": [text("Recent")]}]}
    frame2 = {"id": "1:3", "name": "Choose template", "type": "FRAME", "children": [text("Choose template")]}

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if req.url.host == "img.example":
            assert "X-Figma-Token" not in req.headers
            return httpx.Response(200, content=PNG)
        assert req.headers.get("X-Figma-Token") == "figma-test"
        if req.url.path == "/v1/files/KEY123":
            return httpx.Response(200, json={"name": "CommWiz", "document": {"type": "DOCUMENT", "children": [
                {"id": "0:1", "name": "Share flow", "type": "CANVAS", "children": [
                    {"id": "1:2", "name": "Select recipient", "type": "FRAME"},
                    {"id": "1:3", "name": "Choose template", "type": "FRAME"}]}]}})
        if req.url.path == "/v1/files/KEY123/nodes":
            ids = req.url.params["ids"].split(",")
            nodes = {"1:2": frame1, "1:3": frame2}
            return httpx.Response(200, json={"name": "CommWiz", "nodes": {i: {"document": nodes[i]} for i in ids}})
        if req.url.path == "/v1/images/KEY123":
            ids = req.url.params["ids"].split(",")
            return httpx.Response(200, json={"images": {i: f"https://img.example/{i}.png" for i in ids}})
        return httpx.Response(404, json={"err": url})

    return httpx.MockTransport(handler)


def wait_for(client, job_id: str, statuses=("done", "failed", "cancelled", "waiting"), timeout=20) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in statuses and not job["running"]:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {job}")


@pytest.fixture
def client(monkeypatch):
    from app.engine.steps import s1_ingest
    from app.parsers.figma import FigmaClient

    from app.parsers.notion import NotionClient

    monkeypatch.setattr(s1_ingest, "FigmaClient", lambda token: FigmaClient(token, transport=figma_transport()))
    monkeypatch.setattr(s1_ingest, "NotionClient", lambda token: NotionClient(token, transport=notion_transport()))

    class FakeResp:
        status_code = 200

    monkeypatch.setattr(s1_ingest.httpx, "get", lambda *a, **k: FakeResp())
    from app.main import app

    with TestClient(app) as c:
        yield c


# ------------------------------------------------------------------ fake Notion
NOTION_PAGE = "0123456789abcdef0123456789abcdef"
NOTION_PAGE_ID = "01234567-89ab-cdef-0123-456789abcdef"


def notion_transport(status: int = 200) -> httpx.MockTransport:
    def rt(text, **ann):
        return [{"plain_text": text, "annotations": ann}]

    def block(id, type, text="", children=False, **extra):
        return {"id": id, "type": type, "has_children": children, type: {"rich_text": rt(text), **extra}}

    long = "Users can search recipients by name, and recent recipients are listed first in the share sheet. "
    children = {
        NOTION_PAGE_ID: [
            [block("h1", "heading_1", "Recipient selection"), block("p1", "paragraph", long * 2),
             block("b1", "bulleted_list_item", "Opted-out recipients are disabled", children=True)],
            [block("n1", "numbered_list_item", "Open share"), block("n2", "numbered_list_item", "Pick recipient"),
             {"id": "t1", "type": "table", "has_children": True, "table": {}},
             {"id": "cp", "type": "child_page", "has_children": True, "child_page": {"title": "Edge cases"}},
             {"id": "db", "type": "child_database", "has_children": False, "child_database": {"title": "Copy deck"}}],
        ],
        "b1": [[block("b1a", "bulleted_list_item", "A notice explains why")]],
        "t1": [[{"id": "r1", "type": "table_row", "table_row": {"cells": [rt("Field"), rt("Rule")]}},
                {"id": "r2", "type": "table_row", "table_row": {"cells": [rt("Name"), rt("Max 40 characters")]}}]],
        "cp": [[block("cp1", "paragraph", "When offline, the share button shows a retry message.")]],
    }

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == "Bearer notion-test" and req.headers["Notion-Version"]
        if status != 200:
            return httpx.Response(status, json={"object": "error"})
        path = req.url.path
        if path == f"/v1/pages/{NOTION_PAGE_ID}":
            return httpx.Response(200, json={"properties": {"Name": {"type": "title", "title": rt("Share v2 PRD")}}})
        m = path.removeprefix("/v1/blocks/").removesuffix("/children")
        pages = children.get(m)
        if pages is None:
            return httpx.Response(404, json={})
        i = int(req.url.params.get("start_cursor", "0"))
        return httpx.Response(200, json={"results": pages[i], "has_more": i + 1 < len(pages),
                                         "next_cursor": str(i + 1) if i + 1 < len(pages) else None})

    return httpx.MockTransport(handler)
