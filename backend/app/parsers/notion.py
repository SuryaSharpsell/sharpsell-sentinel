"""Notion API client: a page (and its sub-pages) -> Markdown, for PRDs written in Notion.

Needs a Notion internal integration token (read content only) in NOTION_TOKEN, and the page shared with
that integration (page menu ••• > Connections). Notion pages have no page numbers, so the Markdown gets a
single `<!-- page 1 -->` marker like a DOCX; sections give the source reference.
"""
from __future__ import annotations

import re
import time
from typing import Callable
from urllib.parse import parse_qs, urlparse

import httpx

API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
MAX_BLOCKS = 5000  # safety cap for huge pages
MAX_DEPTH = 6
MAX_SUBPAGES = 30


class NotionError(Exception):
    pass


def parse_notion_url(url: str) -> str:
    """Page ID (dashed UUID) from a notion.so / notion.site link, or a bare 32-hex ID."""
    raw = url.strip()
    u = urlparse(raw)
    if u.netloc and not re.search(r"(^|\.)notion\.(so|site)$", u.netloc):
        raise NotionError(f"Not a Notion link: {url}")
    candidates = parse_qs(u.query).get("p", []) + [u.path if u.netloc else raw]
    for c in candidates:
        found = re.findall(r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}", c)
        if found:
            h = found[-1].replace("-", "").lower()
            return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
    raise NotionError(f"Can't find the page ID in this Notion link: {url}. Use the page's 'Copy link'.")


def _text(rich: list[dict]) -> str:
    out = []
    for r in rich or []:
        t = r.get("plain_text", "")
        if r.get("annotations", {}).get("code") and t.strip():
            t = f"`{t}`"
        out.append(t)
    return "".join(out)


class NotionClient:
    def __init__(self, token: str, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(
            base_url=API, timeout=30, transport=transport,
            headers={"Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION},
        )
        self._blocks = 0
        self._subpages = 0

    def _get(self, path: str, params: dict | None = None) -> dict:
        for attempt in range(4):
            r = self._http.get(path, params=params)
            if r.status_code == 429 and attempt < 3:  # rate limited: wait as told
                time.sleep(min(float(r.headers.get("Retry-After", "1")), 10))
                continue
            break
        if r.status_code == 401:
            raise NotionError("Notion rejected the token. Check NOTION_TOKEN (an internal integration secret, starts with ntn_ or secret_).")
        if r.status_code in (403, 404):
            raise NotionError(
                "Test Pilot can't see this Notion page. In Notion, open the page, click ••• > Connections, "
                "and add your Test Pilot integration. Then click Retry."
            )
        if r.status_code >= 400:
            raise NotionError(f"Notion API error {r.status_code}: {r.text[:200]}")
        return r.json()

    def page_markdown(self, url: str, warn: Callable[[str], None] | None = None) -> tuple[str, str]:
        """Returns (page title, Markdown)."""
        page_id = parse_notion_url(url)
        page = self._get(f"/pages/{page_id}")
        title = self._title(page) or "Untitled"
        lines = ["<!-- page 1 -->", f"# {title}", ""]
        self._children(page_id, lines, depth=0, warn=warn or (lambda m: None))
        if self._blocks >= MAX_BLOCKS and warn:
            warn(f"Notion page “{title}” is very long; only the first {MAX_BLOCKS} blocks were read")
        return title, "\n".join(lines)

    @staticmethod
    def _title(page: dict) -> str:
        for prop in (page.get("properties") or {}).values():
            if prop.get("type") == "title":
                return _text(prop.get("title", [])).strip()
        return ""

    def _list(self, block_id: str) -> list[dict]:
        out, cursor = [], None
        while True:
            params = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
            data = self._get(f"/blocks/{block_id}/children", params)
            out.extend(data.get("results", []))
            if not data.get("has_more") or len(out) + self._blocks >= MAX_BLOCKS:
                return out
            cursor = data.get("next_cursor")

    def _children(self, block_id: str, lines: list[str], depth: int, warn: Callable[[str], None], indent: str = "") -> None:
        if depth > MAX_DEPTH:
            return
        number = 0
        for b in self._list(block_id):
            if self._blocks >= MAX_BLOCKS:
                return
            self._blocks += 1
            t = b.get("type", "")
            body = b.get(t, {}) or {}
            text = _text(body.get("rich_text", []))
            number = number + 1 if t == "numbered_list_item" else 0
            nested = indent
            if t in ("heading_1", "heading_2", "heading_3"):
                level = int(t[-1]) + 1  # page title is the only "#"
                lines += ["", f"{'#' * level} {text}", ""]
            elif t == "paragraph":
                lines.append(f"{indent}{text}" if text else "")
            elif t == "bulleted_list_item":
                lines.append(f"{indent}- {text}")
                nested = indent + "  "
            elif t == "numbered_list_item":
                lines.append(f"{indent}{number}. {text}")
                nested = indent + "   "
            elif t == "to_do":
                lines.append(f"{indent}- [{'x' if body.get('checked') else ' '}] {text}")
                nested = indent + "  "
            elif t == "toggle":
                lines.append(f"{indent}- {text}")
                nested = indent + "  "
            elif t in ("quote", "callout"):
                icon = (body.get("icon") or {}).get("emoji", "") if t == "callout" else ""
                lines.append(f"{indent}> {icon + ' ' if icon else ''}{text}")
            elif t == "code":
                lines += [f"{indent}```{body.get('language', '')}", text, f"{indent}```"]
            elif t == "table":
                self._table(b["id"], lines)
                continue
            elif t == "divider":
                lines.append("---")
            elif t == "child_page":
                self._subpages += 1
                if self._subpages > MAX_SUBPAGES:
                    warn(f"Sub-page “{body.get('title', '')}” skipped (more than {MAX_SUBPAGES} sub-pages)")
                    continue
                lines += ["", f"## {body.get('title', 'Sub-page')}", ""]
                self._children(b["id"], lines, depth + 1, warn)
                continue
            elif t == "child_database":
                warn(f"Notion database “{body.get('title', '')}” is not read; export it as CSV if it holds requirements")
                lines.append(f"{indent}[Database: {body.get('title', '')}]")
                continue
            elif t in ("image", "video", "file", "pdf", "embed", "bookmark", "link_preview"):
                caption = _text(body.get("caption", []))
                lines.append(f"{indent}[{t}{': ' + caption if caption else ''}]")
            elif t in ("column_list", "column", "synced_block"):
                pass  # containers: their children carry the content
            elif text:
                lines.append(f"{indent}{text}")
            if b.get("has_children") and t not in ("child_page", "child_database"):
                self._children(b["id"], lines, depth + 1, warn, nested)

    def _table(self, block_id: str, lines: list[str]) -> None:
        rows = [[_text(c).replace("|", "/").replace("\n", " ") for c in r.get("table_row", {}).get("cells", [])]
                for r in self._list(block_id) if r.get("type") == "table_row"]
        if not rows:
            return
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        lines += ["", "| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
        lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        lines.append("")
