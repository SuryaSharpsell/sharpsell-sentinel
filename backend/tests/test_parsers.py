from __future__ import annotations

import pytest

from app.parsers import builds
from app.parsers.figma import FigmaClient, FigmaError, merge_refs, parse_figma_url
from app.parsers.prd import chunk_sections, prd_to_markdown, split_sections
from app.parsers.testcases import parse_testcases
from tests.conftest import figma_transport


def test_pdf_to_markdown_has_pages_and_headings(sample_pdf):
    md = prd_to_markdown(sample_pdf)
    assert "<!-- page 1 -->" in md and "<!-- page 2 -->" in md
    assert "## CommWiz Share PRD" in md
    assert "### Recipient selection" in md or "## Recipient selection" in md
    secs = split_sections(md)
    titles = [s.title for s in secs]
    assert "Recipient selection" in titles and "Templates" in titles
    tmpl = next(s for s in secs if s.title == "Templates")
    assert tmpl.page == 2 and tmpl.ref == "p.2 § Templates"


def test_docx_to_markdown(sample_docx):
    md = prd_to_markdown(sample_docx)
    assert "## Recipient selection" in md
    assert "- Recent recipients first" in md
    assert "| Name | Max 40 characters |" in md


def test_chunking_splits_large_sections():
    from app.parsers.prd import Section

    secs = [Section("A", 1, "x" * 9000), Section("B", 2, ("para " * 400 + "\n\n") * 10)]
    chunks = chunk_sections(secs, max_chars=10000)
    assert all(sum(len(s.text) for s in c) <= 10000 + 2100 for c in chunks)
    assert len(chunks) >= 2


def test_parse_figma_urls():
    r = parse_figma_url("https://www.figma.com/design/KEY123/CommWiz?node-id=12-34&t=abc")
    assert r.file_key == "KEY123" and r.node_ids == ["12:34"]
    r = parse_figma_url("https://www.figma.com/file/KEY123/x")
    assert r.node_ids == []
    r = parse_figma_url("https://www.figma.com/design/KEY123/branch/BR9/x?node-id=1-2")
    assert r.file_key == "BR9"
    with pytest.raises(FigmaError):
        parse_figma_url("https://example.com/file/x")
    with pytest.raises(FigmaError):
        merge_refs(["https://www.figma.com/file/A/x", "https://www.figma.com/file/B/x"])
    assert merge_refs(["https://www.figma.com/file/A/x?node-id=1-2", "https://www.figma.com/file/A/x?node-id=1-3"]).node_ids == ["1:2", "1:3"]


def test_figma_client_reads_frames_texts_and_pngs(tmp_path):
    client = FigmaClient("figma-test", transport=figma_transport())
    name, frames = client.read(parse_figma_url("https://www.figma.com/file/KEY123/x"), tmp_path)
    assert name == "CommWiz"
    assert [f.name for f in frames] == ["Select recipient", "Choose template"]
    assert frames[0].texts == ["Select recipient", "Search", "Recent"]
    assert frames[0].png_path and frames[0].png_path.exists()


def test_testcases_csv_mapping(sample_csv):
    parsed = parse_testcases(sample_csv)
    assert parsed.mapping["TC No"] == "id"
    assert parsed.mapping["Test Scenario"] == "title"
    assert parsed.mapping["Test Steps"] == "steps"
    assert parsed.mapping["Expected Result"] == "expected"
    assert parsed.mapping["Pre-condition"] == "preconditions"
    assert len(parsed.rows) == 2 and parsed.rows[1]["notes"] == "flaky on web"


def test_testcases_xlsx(tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Sharpsell regression"])
    ws.append([])
    ws.append(["Test Case ID", "Test Case Description", "Steps", "Expected Results", "Module"])
    ws.append(["TC-1", "Login works", "Enter OTP", "Home opens", "Auth"])
    p = tmp_path / "c.xlsx"
    wb.save(p)
    parsed = parse_testcases(p)
    assert parsed.rows == [{
        "id": "TC-1", "title": "Login works", "group": "Auth", "requirement": "", "priority": "", "type": "",
        "preconditions": "", "steps": "Enter OTP", "expected": "Home opens", "test_data": "",
        "platforms": "", "notes": "", "reason": "", "automation_path": "",
    }]


def test_ios_app_zip(ios_app_zip, tmp_path):
    info = builds.read_ios_app(ios_app_zip, tmp_path / "x")
    assert info.app_id == "com.sharpsell.sharpsellapp.dev" and info.note is None
    assert (tmp_path / "x" / "Runner.app" / "Info.plist").exists()


def test_apk_without_tools_gives_note(tmp_path, monkeypatch):
    import zipfile

    p = tmp_path / "a.apk"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("AndroidManifest.xml", b"\x00")
    monkeypatch.setattr(builds.shutil, "which", lambda _: None)
    info = builds.read_apk(p)
    assert info.app_id is None and "apkanalyzer" in info.note


# ------------------------------------------------------------------ Notion and several PRD documents
def test_notion_url_parsing():
    from app.parsers.notion import NotionError, parse_notion_url

    want = "01234567-89ab-cdef-0123-456789abcdef"
    for url in (
        "https://www.notion.so/sharpsell/Share-v2-PRD-0123456789abcdef0123456789abcdef",
        "https://www.notion.so/0123456789abcdef0123456789abcdef?v=1",
        "https://sharpsell.notion.site/Share-0123456789abcdef0123456789abcdef?pvs=4",
        "https://www.notion.so/sharpsell/db?p=0123456789abcdef0123456789abcdef&pm=s",
        "01234567-89ab-cdef-0123-456789abcdef",
    ):
        assert parse_notion_url(url) == want, url
    for bad in ("https://example.com/0123456789abcdef0123456789abcdef", "https://www.notion.so/no-id-here"):
        with pytest.raises(NotionError):
            parse_notion_url(bad)


def test_notion_page_to_markdown():
    from app.parsers.notion import NotionClient
    from tests.conftest import NOTION_PAGE, notion_transport

    warnings = []
    title, md = NotionClient("notion-test", transport=notion_transport()).page_markdown(
        f"https://www.notion.so/x/PRD-{NOTION_PAGE}", warn=warnings.append)
    assert title == "Share v2 PRD"
    assert md.startswith("<!-- page 1 -->\n# Share v2 PRD")
    assert "## Recipient selection" in md
    assert "- Opted-out recipients are disabled\n  - A notice explains why" in md  # nested list
    assert "1. Open share\n2. Pick recipient" in md  # numbering across the paginated reply
    assert "| Name | Max 40 characters |" in md
    assert "## Edge cases" in md and "retry message" in md  # sub-page content
    assert any("Copy deck" in w for w in warnings)


def test_notion_errors_are_clear():
    from app.parsers.notion import NotionClient, NotionError
    from tests.conftest import NOTION_PAGE, notion_transport

    with pytest.raises(NotionError, match="Connections"):
        NotionClient("notion-test", transport=notion_transport(404)).page_markdown(NOTION_PAGE)
    with pytest.raises(NotionError, match="NOTION_TOKEN"):
        NotionClient("notion-test", transport=notion_transport(401)).page_markdown(NOTION_PAGE)


def test_several_documents_keep_their_names_in_refs():
    from app.parsers.prd import combine_documents, split_sections

    one = "<!-- page 1 -->\n## Search\nSearch text\n<!-- page 2 -->\n## Opt out\nOpt text"
    two = "<!-- page 1 -->\n# Share v2\n## Offline\nOffline text"
    assert combine_documents([("a.pdf", one)]) == one
    refs = [s.ref for s in split_sections(combine_documents([("a.pdf", one), ("Notion: Share v2", two)]))]
    assert refs == ["a.pdf · p.1 § Search", "a.pdf · p.2 § Opt out", "Notion: Share v2 · p.1 § Share v2",
                    "Notion: Share v2 · p.1 § Offline"]
