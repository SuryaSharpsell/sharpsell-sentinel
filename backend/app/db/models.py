"""Database tables. M1-M3 tables are live; M4-M5 tables are added in their milestones.

JSON-shaped fields are stored as text (`*_json`) and read with json.loads.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone

from sqlmodel import Field, SQLModel


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(6).replace('-', 'x').replace('_', 'y')}"


# Status values
JOB_STATUSES = ("running", "waiting", "done", "failed", "cancelled")
STEP_STATUSES = ("pending", "running", "waiting", "done", "failed", "skipped")


class Job(SQLModel, table=True):
    id: str = Field(default_factory=lambda: new_id("j"), primary_key=True)
    name: str
    feature_key: str  # e.g. "CW" -> REQ-CW-01, TC-CW-001
    app: str  # common | standalone | both
    environment: str
    dry_run: bool = False
    status: str = "running"
    current_step: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class Input(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    kind: str  # prd | figma_link | figma_png | testcases | apk | ios_app | web_url
    filename: str | None = None
    path: str | None = None
    url: str | None = None
    sha256: str | None = None
    created_at: datetime = Field(default_factory=now)


class JobStep(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    step_key: str
    order: int
    status: str = "pending"
    started_at: datetime | None = None
    ended_at: datetime | None = None
    error: str | None = None
    summary: str | None = None  # one line shown under the step in the tracker
    output_path: str | None = None


class Event(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    type: str  # job.status | step.status | log | gap.created | ...
    step: str | None = None
    status: str | None = None
    level: str = "info"  # info | warn | error
    message: str = ""
    data_json: str | None = None
    created_at: datetime = Field(default_factory=now)


class Requirement(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    req_id: str  # REQ-CW-01
    title: str
    text: str
    acceptance_criteria_json: str  # list[str]
    source_ref: str  # PRD page or section
    screens_json: str = "[]"  # related screen names


class PrdGap(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    question: str
    why: str = ""
    severity: str = "medium"  # high | medium | low
    source_ref: str = ""
    answer: str | None = None
    status: str = "open"  # open | answered | ignored


class Screen(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    name: str
    figma_node_id: str | None = None
    figma_png_path: str | None = None
    text_json: str = "[]"  # visible text strings on the frame
    notes: str | None = None


class TestcaseVersion(SQLModel, table=True):
    """One saved state of the test plan. v0 = uploaded file, v1 = first AI plan, then edits / regenerations / re-uploads.

    A version is locked once approved (and v0 always is): the next edit copies it into a new version.
    """

    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    version_no: int
    source: str  # uploaded | ai | edited
    note: str = ""
    created_at: datetime = Field(default_factory=now)
    approved_at: datetime | None = None


class TestCase(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    version_id: int = Field(index=True, foreign_key="testcaseversion.id")
    order: int = 0
    tc_id: str  # TC-CW-001 (or the uploaded file's own ID)
    title: str
    requirement_ids_json: str = "[]"  # list[str]
    priority: str = ""  # P0-P3
    type: str = ""  # auto_e2e | auto_lower | auto_stubbed | manual_assisted | manual_exploratory
    reason: str = ""
    platforms_json: str = "[]"  # list of android | ios | web
    preconditions: str = ""
    steps_json: str = "[]"  # list[str]
    expected: str = ""
    test_data: str = ""
    fixtures: str = ""
    automation_path: str = ""  # what would make a manual case automatable
    notes: str = ""  # manual: evidence to capture, device; uploaded: extra columns
    source_tc_id: str | None = None  # the uploaded case this one comes from (diff v0 vs AI)


class LlmCall(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str | None = Field(default=None, index=True)
    step_key: str
    model: str
    prompt_version: str
    input_tokens: int = 0
    output_tokens: int = 0
    duration_ms: int = 0
    ok: bool = True
    error: str | None = None
    created_at: datetime = Field(default_factory=now)
