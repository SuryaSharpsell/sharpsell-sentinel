"""PRD (PDF or DOCX) -> Markdown with page markers, plus section splitting for the AI.

A job can have several PRD documents (files and Notion pages). `combine_documents` joins them with
`<!-- doc N: name -->` markers so each section's reference names its document.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from pathlib import Path

PAGE_MARK = re.compile(r"<!-- page (\d+) -->")
DOC_MARK = re.compile(r"<!-- doc \d+: (.*?) -->")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


class PrdParseError(Exception):
    pass


def prd_to_markdown(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        md = _pdf_to_markdown(path)
    elif suffix == ".docx":
        md = _docx_to_markdown(path)
    elif suffix in (".md", ".txt"):
        md = path.read_text(errors="replace")
    else:
        raise PrdParseError(f"Unsupported PRD format {suffix}. Use PDF or DOCX.")
    return check_text(md, path.name)


def check_text(md: str, name: str) -> str:
    """Tidies blank lines and rejects documents with almost no text (e.g. scanned PDFs)."""
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    if len(re.sub(r"<!--.*?-->|^#.*$|\s", "", md, flags=re.M)) < 200:
        raise PrdParseError(
            f"{name} has almost no text. If it is a scanned PDF, export it from the source "
            "(Google Docs, Word, Confluence, Notion) as a text PDF or DOCX."
        )
    return md + "\n"


def combine_documents(docs: list[tuple[str, str]]) -> str:
    """docs: (name, markdown). One document is returned as is; several get doc markers."""
    if len(docs) == 1:
        return docs[0][1]
    return "\n".join(f"<!-- doc {i}: {name.replace('-->', '')} -->\n{md}" for i, (name, md) in enumerate(docs, start=1))


# ---------------------------------------------------------------- PDF
def _pdf_to_markdown(path: Path) -> str:
    import pymupdf as fitz

    try:
        doc = fitz.open(path)
    except Exception as e:  # noqa: BLE001
        raise PrdParseError(f"Could not open the PDF: {e}") from e

    pages: list[list[tuple[float, bool, str]]] = []
    sizes: list[float] = []
    for page in doc:
        lines: list[tuple[float, bool, str]] = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [sp for sp in line["spans"] if sp["text"].strip()]
                if not spans:
                    continue
                text = "".join(sp["text"] for sp in spans).strip()
                size = max(sp["size"] for sp in spans)
                bold = all(sp["flags"] & 16 for sp in spans)
                lines.append((size, bold, text))
                sizes.extend(sp["size"] for sp in spans)
        pages.append(lines)

    body = statistics.median(sizes) if sizes else 11.0
    out: list[str] = []
    for n, lines in enumerate(pages, start=1):
        out.append(f"\n<!-- page {n} -->\n")
        for size, bold, text in lines:
            short = len(text) < 100 and not text.endswith((".", ","))
            if short and size >= body * 1.45:
                out.append(f"\n## {text}\n")
            elif short and size >= body * 1.15:
                out.append(f"\n### {text}\n")
            elif short and bold and len(text) < 70:
                out.append(f"\n#### {text}\n")
            elif re.match(r"^[••\-\*·▪◦]\s*", text):
                out.append("- " + re.sub(r"^[••\-\*·▪◦]\s*", "", text))
            else:
                out.append(text)
    return "\n".join(out)


# ---------------------------------------------------------------- DOCX
def _docx_to_markdown(path: Path) -> str:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        d = docx.Document(str(path))
    except Exception as e:  # noqa: BLE001
        raise PrdParseError(f"Could not open the DOCX: {e}") from e

    out: list[str] = ["<!-- page 1 -->"]  # DOCX has no pages; sections give the source reference
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            m = re.match(r"Heading (\d)", style)
            if style == "Title":
                out.append(f"\n# {text}\n")
            elif m:
                out.append(f"\n{'#' * min(int(m.group(1)) + 1, 6)} {text}\n")
            elif "List" in style:
                out.append(f"- {text}")
            else:
                out.append(text)
        elif tag == "tbl":
            t = Table(child, d)
            rows = [[c.text.strip().replace("\n", " ").replace("|", "/") for c in r.cells] for r in t.rows]
            if not rows:
                continue
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            out.append("")
            out.append("| " + " | ".join(rows[0]) + " |")
            out.append("|" + " --- |" * width)
            for r in rows[1:]:
                out.append("| " + " | ".join(r) + " |")
            out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- sections
@dataclass
class Section:
    title: str
    page: int
    text: str
    doc: str = ""

    @property
    def ref(self) -> str:
        r = f"p.{self.page} § {self.title}" if self.title else f"p.{self.page}"
        return f"{self.doc} · {r}" if self.doc else r


def split_sections(md: str) -> list[Section]:
    sections: list[Section] = []
    title, page, buf = "", 1, []
    cur_page = 1
    doc = ""

    def flush():
        text = "\n".join(buf).strip()
        if re.sub(r"<!--.*?-->|\s", "", text):
            sections.append(Section(title, page, text, doc))

    for line in md.splitlines():
        dm = DOC_MARK.search(line)
        if dm:
            flush()
            doc, title, page, buf, cur_page = dm.group(1).strip(), "", 1, [], 1
            continue
        pm = PAGE_MARK.search(line)
        if pm:
            cur_page = int(pm.group(1))
            buf.append(line)
            continue
        hm = HEADING.match(line)
        if hm and len(hm.group(1)) <= 3:
            flush()
            title, page, buf = hm.group(2).strip(), cur_page, [line]
        else:
            buf.append(line)
    flush()
    return sections


def chunk_sections(sections: list[Section], max_chars: int = 14000) -> list[list[Section]]:
    """Groups sections into chunks under max_chars. A single huge section is split by paragraphs."""
    chunks: list[list[Section]] = []
    cur: list[Section] = []
    size = 0
    for sec in sections:
        parts = [sec]
        if len(sec.text) > max_chars:
            parts, piece, n = [], [], 0
            for para in sec.text.split("\n\n"):
                if n + len(para) > max_chars and piece:
                    parts.append(Section(sec.title, sec.page, "\n\n".join(piece), sec.doc))
                    piece, n = [], 0
                piece.append(para)
                n += len(para) + 2
            if piece:
                parts.append(Section(sec.title, sec.page, "\n\n".join(piece), sec.doc))
        for part in parts:
            if size + len(part.text) > max_chars and cur:
                chunks.append(cur)
                cur, size = [], 0
            cur.append(part)
            size += len(part.text)
    if cur:
        chunks.append(cur)
    return chunks
