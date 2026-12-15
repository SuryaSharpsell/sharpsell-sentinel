from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import admin_setup, fixes, generated, jobs, runs, suite, suite_review, testcases, testdata, ws
from app.config import REPO_ROOT
from app.db import get_engine
from app.engine.pipeline import recover_interrupted_jobs
from app.events import bus

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DIST = REPO_ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    bus.bind_loop(asyncio.get_running_loop())
    if os.environ.get("TESTPILOT_FAKE_AI") == "1":
        from app.agents import claude, fake

        claude.set_fake_responder(fake.respond)
        claude.set_fake_agent(fake.agent)
        logging.getLogger("testpilot").warning("TESTPILOT_FAKE_AI=1: AI replies are offline placeholders, not Claude")
    get_engine()
    recover_interrupted_jobs()
    from app.maestro.runner import recover_interrupted_runs

    recover_interrupted_runs()
    from app.maestro.admin_setup import left_changed

    for x in left_changed():  # the page shows a Put back button too
        logging.getLogger("testpilot").warning("Admin settings left changed at %s. Normal: %s", x["url"], x["text"])
    from app.engine import fixer

    fixer.recover()
    fixer.fixes.kick()
    yield


app = FastAPI(title="Test Pilot", version="0.3.0", lifespan=lifespan)
app.include_router(jobs.router)
app.include_router(testcases.router)
app.include_router(runs.router)
app.include_router(generated.router)
app.include_router(suite_review.router)
app.include_router(fixes.router)
app.include_router(testdata.router)
app.include_router(admin_setup.router)
app.include_router(suite.router)
app.include_router(ws.router)


@app.get("/api/health")
def health():
    return {"ok": True}


if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def spa(path: str):
    if path.startswith(("api/", "ws/")):
        raise HTTPException(404)
    f = DIST / path
    if path and f.is_file() and DIST in f.resolve().parents:
        return FileResponse(f)
    index = DIST / "index.html"
    if not index.exists():
        raise HTTPException(503, "Frontend not built. Run: cd frontend && npm install && npm run build")
    return FileResponse(index)
