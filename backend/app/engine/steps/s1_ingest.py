"""Step 1: read every input and save normalized artifacts.

PRD files + Notion pages -> artifacts/prd.md · Figma -> screens table + artifacts/figma/*.png · test cases -> artifacts/testcases_uploaded.json + test plan v0
builds -> artifacts/builds.json (detected app IDs) · web URL -> reachability check
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
from sqlmodel import delete

from app import versions
from app.db import session
from app.db.models import Screen
from app.engine.context import StepContext, StepError, StepResult
from app.parsers import builds as builds_parser
from app.parsers.figma import FigmaClient, FigmaError, merge_refs
from app.parsers.notion import NotionClient, NotionError
from app.parsers.prd import PrdParseError, check_text, combine_documents, prd_to_markdown, split_sections
from app.parsers.testcases import STANDARD, TestCaseParseError, parse_testcases


async def run(ctx: StepContext) -> StepResult:
    return await asyncio.to_thread(_run, ctx)


def _run(ctx: StepContext) -> StepResult:
    art = ctx.artifacts_dir()
    summary: list[str] = []

    # ---- PRD: files and Notion pages, combined into one document --------
    prds = ctx.inputs("prd")
    notion_links = [i.url for i in ctx.inputs("prd_link") if i.url]
    (art / "prd.md").unlink(missing_ok=True)
    if not prds and not notion_links:
        if ctx.job.source != "testcases":
            raise StepError("No PRD uploaded")
        ctx.log("No PRD: the uploaded test cases are the plan (add a PRD to also check them against its requirements)")
        summary.append("no PRD")
    else:
        docs: list[tuple[str, str]] = []
        for p in prds:
            ctx.log(f"Reading PRD: {p.filename}")
            try:
                docs.append((p.filename or Path(p.path).name, prd_to_markdown(Path(p.path))))
            except PrdParseError as e:
                raise StepError(str(e)) from e
        if notion_links:
            token = ctx.settings.notion_token
            if not token:
                raise StepError(
                    f"No Notion token. Set {ctx.settings.notion_token_env} in .env (Notion > Settings > Connections > "
                    "Develop or manage integrations > New internal integration, read content only), share the PRD page "
                    "with it, and click Retry. Or export the page as PDF and upload it instead."
                )
            client = NotionClient(token)
            for url in notion_links:
                ctx.check_cancel()
                try:
                    title, page_md = client.page_markdown(url, warn=ctx.warn)
                    docs.append((f"Notion: {title}", check_text(page_md, f"Notion page “{title}”")))
                except (NotionError, PrdParseError) as e:
                    raise StepError(str(e)) from e
                except httpx.HTTPError as e:
                    raise StepError(f"Could not reach Notion: {e}") from e
                ctx.log(f"Read Notion page “{title}” ({len(page_md):,} characters)")
        md = combine_documents(docs)
        (art / "prd.md").write_text(md)
        pages = md.count("<!-- page ")
        sections = split_sections(md)
        ctx.log(f"PRD read: {len(docs)} document(s), {len(sections)} section(s), {len(md):,} characters", data={"artifact": "prd.md"})
        if len(docs) > 1:
            summary.append(f"PRD {len(docs)} docs")
        elif notion_links:
            summary.append("PRD from Notion")
        else:
            summary.append(f"PRD {pages} page{'s' if pages != 1 else ''}" if pages else "PRD read")
        ctx.check_cancel()

    # ---- Figma -----------------------------------------------------------
    with session() as s:
        s.exec(delete(Screen).where(Screen.job_id == ctx.job_id))
        s.commit()
    links = [i.url for i in ctx.inputs("figma_link") if i.url]
    pngs = ctx.inputs("figma_png")
    if not links and not pngs:
        raise StepError("No Figma link or Figma PNGs given")
    n_frames = 0
    if links:
        token = ctx.settings.figma_token
        if not token:
            raise StepError(
                f"No Figma token. Set the {ctx.settings.figma_token_env} environment variable "
                "(Figma > Settings > Personal access tokens, read-only scope) and click Retry. "
                "Or upload PNG exports of the frames instead."
            )
        try:
            ref = merge_refs(links)
            ctx.log(f"Reading Figma file {ref.file_key}" + (f" ({len(ref.node_ids)} selected node(s))" if ref.node_ids else " (whole file)"))
            file_name, frames = FigmaClient(token).read(ref, ctx.artifacts_dir("figma"), warn=ctx.warn)
        except FigmaError as e:
            raise StepError(str(e)) from e
        except httpx.HTTPError as e:
            raise StepError(f"Could not reach Figma: {e}") from e
        with session() as s:
            for f in frames:
                s.add(Screen(
                    job_id=ctx.job_id, name=f.name, figma_node_id=f.node_id,
                    figma_png_path=str(f.png_path) if f.png_path else None,
                    text_json=json.dumps(f.texts), notes=f.page or None,
                ))
            s.commit()
        (art / "figma.json").write_text(json.dumps(
            {"file": file_name, "frames": [{"id": f.node_id, "name": f.name, "page": f.page, "texts": f.texts} for f in frames]},
            indent=2,
        ))
        n_frames += len(frames)
        ctx.log(f"Figma “{file_name}”: {len(frames)} frame(s), {sum(1 for f in frames if f.png_path)} image(s) saved")
    if pngs:
        with session() as s:
            for p in pngs:
                s.add(Screen(job_id=ctx.job_id, name=Path(p.filename or p.path).stem, figma_png_path=p.path))
            s.commit()
        n_frames += len(pngs)
        ctx.log(f"Figma PNG exports: {len(pngs)} image(s)")
    summary.append(f"{n_frames} Figma frame{'s' if n_frames != 1 else ''}")
    ctx.check_cancel()

    # ---- Test cases (optional; the plan itself for a job started from test cases) ----------
    tcs = ctx.inputs("testcases")
    if not tcs and ctx.job.source == "testcases":
        raise StepError("This job starts from test cases: upload the test case sheet (XLSX or CSV)")
    if tcs:
        ctx.log(f"Reading test cases: {tcs[0].filename}")
        try:
            parsed = parse_testcases(Path(tcs[0].path), ai_mapper=_ai_mapper(ctx))
        except TestCaseParseError as e:
            raise StepError(str(e)) from e
        (art / "testcases_uploaded.json").write_text(json.dumps(
            {"columns": STANDARD, "mapping": parsed.mapping, "sheet": parsed.sheet, "rows": parsed.rows}, indent=2
        ))
        mapped = ", ".join(f"{h} → {s}" for h, s in parsed.mapping.items() if s)
        ctx.log(f"Test cases: {len(parsed.rows)} row(s). Columns: {mapped}", data={"mapping": parsed.mapping})
        if parsed.unmapped:
            ctx.warn(f"Columns kept as notes: {', '.join(parsed.unmapped)}")
        rows, warnings = versions.rows_from_sheet(parsed.rows, ctx.job.feature_key, present={v for v in parsed.mapping.values() if v})
        for w in warnings:
            ctx.warn(w)
        versions.replace_uploaded(ctx.job_id, rows, note=f"Uploaded {tcs[0].filename}")
        summary.append(f"{len(parsed.rows)} uploaded test case{'s' if len(parsed.rows) != 1 else ''}")

    # ---- Builds ------------------------------------------------------------
    job = ctx.job
    allowed = set()
    for key in (["common", "standalone"] if job.app == "both" else [job.app]):
        if key in ctx.settings.apps:
            allowed.update(ctx.settings.apps[key].ids)
    builds: list[dict] = []
    for inp in ctx.inputs("apk") + ctx.inputs("ios_app"):
        try:
            if inp.kind == "apk":
                info = builds_parser.read_apk(Path(inp.path))
            else:
                info = builds_parser.read_ios_app(Path(inp.path), ctx.artifacts_dir("ios_app"))
        except builds_parser.BuildError as e:
            raise StepError(str(e)) from e
        label = "Android" if info.platform == "android" else "iOS"
        if info.note:
            ctx.warn(f"{label} build {inp.filename}: {info.note}")
        if info.app_id:
            ok = not allowed or info.app_id in allowed
            msg = f"{label} build {inp.filename}: app ID {info.app_id}" + (f", version {info.version}" if info.version else "")
            if ok:
                ctx.log(msg)
            else:
                ctx.warn(msg + f" is not in config.toml for this app ({', '.join(sorted(allowed))}). Add it if it is correct.")
        builds.append({"platform": info.platform, "file": inp.filename, "app_id": info.app_id, "version": info.version, "note": info.note})
    for inp in ctx.inputs("web_url"):
        try:
            r = httpx.get(inp.url, timeout=10, follow_redirects=True)
            ctx.log(f"Web URL {inp.url}: reachable (HTTP {r.status_code})")
        except httpx.HTTPError as e:
            ctx.warn(f"Web URL {inp.url} is not reachable from this Mac right now ({type(e).__name__}). Runs on web will fail until it is.")
        builds.append({"platform": "web", "url": inp.url})
    (art / "builds.json").write_text(json.dumps(builds, indent=2))
    if builds:
        summary.append(f"{len(builds)} build{'s' if len(builds) != 1 else ''}")

    return StepResult("done", " · ".join(summary))


def _ai_mapper(ctx: StepContext):
    if not ctx.settings.anthropic_api_key:
        return None

    def mapper(headers: list[str], samples: list[list[str]]) -> dict[str, str]:
        from app.agents.claude import ask_json
        from app.agents.schemas import ColumnMapping

        ctx.log("Asking the AI to match unfamiliar test case columns")
        user = "Headers:\n" + json.dumps(headers) + "\n\nSample rows:\n" + json.dumps(samples)
        out = ask_json(
            job_id=ctx.job_id, step_key=ctx.step_key, model_kind="fast", prompt="testcase_columns",
            user=user, schema=ColumnMapping, max_tokens=2000,
        )
        return out.mapping

    return mapper
