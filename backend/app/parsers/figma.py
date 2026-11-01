"""Figma REST API client: read frames, their visible text, and export PNGs."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

API = "https://api.figma.com/v1"
MAX_FRAMES = 40
FRAME_TYPES = {"FRAME", "COMPONENT", "COMPONENT_SET", "INSTANCE"}


class FigmaError(Exception):
    pass


@dataclass
class FigmaRef:
    file_key: str
    node_ids: list[str] = field(default_factory=list)


@dataclass
class Frame:
    node_id: str
    name: str
    page: str
    texts: list[str]
    png_path: Path | None = None


def parse_figma_url(url: str) -> FigmaRef:
    u = urlparse(url.strip())
    if "figma.com" not in u.netloc:
        raise FigmaError(f"Not a Figma link: {url}")
    parts = [p for p in u.path.split("/") if p]
    # /file/KEY/..., /design/KEY/..., /proto/KEY/..., /design/KEY/branch/BRANCH_KEY/...
    if len(parts) < 2 or parts[0] not in ("file", "design", "proto", "board"):
        raise FigmaError(f"Can't find the file key in this Figma link: {url}")
    key = parts[1]
    if len(parts) >= 4 and parts[2] == "branch":
        key = parts[3]
    node_ids = []
    for raw in parse_qs(u.query).get("node-id", []):
        node_ids.append(raw.replace("-", ":"))
    return FigmaRef(key, node_ids)


def merge_refs(urls: list[str]) -> FigmaRef:
    refs = [parse_figma_url(u) for u in urls if u.strip()]
    if not refs:
        raise FigmaError("No Figma link given")
    keys = {r.file_key for r in refs}
    if len(keys) > 1:
        raise FigmaError("All Figma links must point to the same file")
    node_ids: list[str] = []
    for r in refs:
        for n in r.node_ids:
            if n not in node_ids:
                node_ids.append(n)
    # A link without node-id means "the whole file": drop node filtering if any link is whole-file
    if any(not r.node_ids for r in refs):
        node_ids = []
    return FigmaRef(refs[0].file_key, node_ids)


def _collect_texts(node: dict, out: list[str], limit: int = 200) -> None:
    if len(out) >= limit or node.get("visible") is False:
        return
    if node.get("type") == "TEXT":
        t = (node.get("characters") or "").strip()
        if t and t not in out:
            out.append(t)
    for c in node.get("children", []) or []:
        _collect_texts(c, out, limit)


def _frames_under(node: dict, page: str) -> list[tuple[dict, str]]:
    t = node.get("type")
    if t in FRAME_TYPES:
        return [(node, page)]
    if t in ("CANVAS", "SECTION", "GROUP", "DOCUMENT"):
        name = node.get("name", page) if t == "CANVAS" else page
        found: list[tuple[dict, str]] = []
        for c in node.get("children", []) or []:
            if c.get("visible") is False:
                continue
            found.extend(_frames_under(c, name))
        return found
    return []


class FigmaClient:
    def __init__(self, token: str, transport: httpx.BaseTransport | None = None) -> None:
        self.http = httpx.Client(
            base_url=API, headers={"X-Figma-Token": token}, timeout=60, transport=transport
        )
        # Separate client for image downloads so the token is never sent to the image host
        self.dl = httpx.Client(timeout=60, transport=transport, follow_redirects=True)

    def _get(self, path: str, **params) -> dict:
        r = self.http.get(path, params=params)
        if r.status_code == 403:
            raise FigmaError("Figma refused the request (403). Check FIGMA_TOKEN and that it can open this file.")
        if r.status_code == 404:
            raise FigmaError("Figma file not found (404). Check the link.")
        if r.status_code == 429:
            raise FigmaError("Figma rate limit hit (429). Wait a minute and click Retry.")
        r.raise_for_status()
        return r.json()

    def list_frames(self, ref: FigmaRef) -> tuple[str, list[tuple[dict, str]]]:
        """Returns (file name, [(frame node without deep children, page name)])."""
        if ref.node_ids:
            data = self._get(f"/files/{ref.file_key}/nodes", ids=",".join(ref.node_ids), depth=2)
            frames: list[tuple[dict, str]] = []
            for nid, wrap in (data.get("nodes") or {}).items():
                if not wrap:
                    raise FigmaError(f"Node {nid} was not found in the Figma file")
                frames.extend(_frames_under(wrap["document"], ""))
            return data.get("name", ""), frames
        data = self._get(f"/files/{ref.file_key}", depth=3)
        frames = _frames_under(data["document"], "")
        return data.get("name", ""), frames

    def frame_texts(self, file_key: str, node_ids: list[str]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for i in range(0, len(node_ids), 10):
            batch = node_ids[i : i + 10]
            data = self._get(f"/files/{file_key}/nodes", ids=",".join(batch))
            for nid, wrap in (data.get("nodes") or {}).items():
                texts: list[str] = []
                if wrap:
                    _collect_texts(wrap["document"], texts)
                out[nid] = texts
        return out

    def export_pngs(self, file_key: str, node_ids: list[str], dest: Path) -> dict[str, Path]:
        dest.mkdir(parents=True, exist_ok=True)
        saved: dict[str, Path] = {}
        for i in range(0, len(node_ids), 20):
            batch = node_ids[i : i + 20]
            data = self._get(f"/images/{file_key}", ids=",".join(batch), format="png", scale=1)
            for nid, url in (data.get("images") or {}).items():
                if not url:
                    continue
                r = self.dl.get(url)
                if r.status_code == 200:
                    p = dest / (re.sub(r"[^A-Za-z0-9]+", "_", nid) + ".png")
                    p.write_bytes(r.content)
                    saved[nid] = p
        return saved

    def read(self, ref: FigmaRef, dest: Path, warn=lambda m: None) -> tuple[str, list[Frame]]:
        file_name, raw = self.list_frames(ref)
        if not raw:
            raise FigmaError("No frames found. Link a page or frames that contain screens.")
        if len(raw) > MAX_FRAMES:
            warn(
                f"The Figma selection has {len(raw)} frames; using the first {MAX_FRAMES}. "
                "Add frame links (node-id) to choose exactly which screens to use."
            )
            raw = raw[:MAX_FRAMES]
        ids = [n["id"] for n, _ in raw]
        texts = self.frame_texts(ref.file_key, ids)
        try:
            pngs = self.export_pngs(ref.file_key, ids, dest)
        except FigmaError as e:
            warn(f"Could not export frame images ({e}); continuing with text only.")
            pngs = {}
        frames = [
            Frame(node_id=n["id"], name=n.get("name", n["id"]), page=page, texts=texts.get(n["id"], []), png_path=pngs.get(n["id"]))
            for n, page in raw
        ]
        return file_name, frames
