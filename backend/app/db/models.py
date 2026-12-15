"""Database tables.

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
    code_path: str | None = None  # app-repo folder with this feature's code (step 5); None = config [flows] code_path
    ai_provider: str | None = None  # claude | local for every AI call of this job; None = config [ai] per kind
    app: str  # common | standalone | both | admin (the admin web app)
    environment: str
    dry_run: bool = False
    source: str = "prd"  # prd: plan written from the PRD | testcases: the uploaded test cases are the plan
    status: str = "running"
    current_step: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class Input(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    kind: str  # prd | figma_link | figma_png | testcases | apk | ios_app | web_url | admin_url (app jobs: the panel with the settings)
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
    feature_group: str = ""  # the feature it belongs to ("Share flow"): its folder in the shared Maestro suite
    origin: str = ""  # uploaded | suggested (Test Pilot found it missing) | "" (written from the PRD)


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


class Run(SQLModel, table=True):
    """One `maestro test` run on one device, like run_report.sh. Output lives in report_dir."""

    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    platform: str  # ios | android | web
    device_id: str  # simulator UDID, adb serial, or "chromium"
    device_name: str = ""
    status: str = "queued"  # queued | running | passed | failed | error | cancelled
    flows_json: str = "[]"  # flow files relative to the suite dir
    include_tags: str = ""
    exclude_tags: str = ""
    app_id: str = ""
    install_build: bool = True  # install the job's build first if the device doesn't have it
    headless: bool = False  # web only
    source: str = "manual"  # manual (run panel) | s8_run | s7_verify (pipeline)
    suite_dir: str | None = None  # run from this suite folder instead of the app repo's (Test Pilot's draft flows)
    passed: int = 0
    failed: int = 0
    exit_code: int | None = None
    error: str | None = None
    report_dir: str | None = None
    admin_url: str | None = None  # the admin panel whose settings the flows need; None = the job's own (Suite page runs)
    admin_json: str = ""  # what happened to the admin settings before the run (runner._admin_setup)
    created_at: datetime = Field(default_factory=now)
    started_at: datetime | None = None
    ended_at: datetime | None = None


class RunResult(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(index=True, foreign_key="run.id")
    flow_file: str  # e.g. unit_select_recipient_search (MAESTRO_FILENAME)
    flow_name: str = ""
    status: str  # passed | failed
    steps: int = 0
    duration_s: float = 0
    failed_step: str | None = None
    error: str | None = None
    screenshot_path: str | None = None  # failure shot, else the flow's own takeScreenshot
    evidence_dir: str | None = None


class FixItem(SQLModel, table=True):
    """One failed flow from any run (a job's Runs tab, the Suite page) queued for the AI to fix: re-run it on its
    own first; if it still fails, fix it until it passes [flows] passes runs in a row on its own, or give up."""

    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")  # the flow's own job (its draft suite holds the file)
    flow_id: int = Field(foreign_key="flow.id")
    tc_id: str = ""
    platform: str
    device_id: str
    device_name: str = ""
    source_run_id: int | None = None  # the run the failure came from
    source_result_id: int | None = None
    status: str = "queued"  # queued | running | fixed | not_reproduced | blocked | cancelled | error
    cause: str | None = None  # when blocked: missing_id | app_bug | test_data | environment | lint
    reason: str | None = None
    tries: int = 0  # AI fixes made
    run_ids_json: str = "[]"
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class IdContract(SQLModel, table=True):
    """Step 5: one UI element an automated case needs, and its semantics ID (in the app code or proposed)."""

    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    screen: str = ""
    element: str = ""
    semantics_id: str
    exists_in_code: bool = False
    code_path: str | None = None  # file:line where the ID is defined
    used_in_code: bool = False  # some widget uses the constant (defined but unused can't be found by Maestro)
    tc_ids_json: str = "[]"  # cases that need it
    proposed_constant: str | None = None  # name for the IDs file when it doesn't exist yet


class Flow(SQLModel, table=True):
    """Steps 6-7: one Maestro flow Test Pilot wrote for one test case, and how verifying it went."""

    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, foreign_key="job.id")
    tc_id: str
    path: str  # relative to the draft suite folder, e.g. commwiz-share-flow/tc_csf_001.yaml
    web_path: str | None = None  # web wrapper, when the case runs on web
    state: str = "drafting"  # drafting | ready | running | fixing | passed | blocked
    attempts: int = 0  # fixes made in step 7, all platforms
    last_error: str | None = None
    blocked_reason: str | None = None  # missing_id | app_bug | test_data | environment | lint | admin_setup
    lint_json: str = "[]"
    platform_results_json: str = "{}"  # platform -> {status, passes, tries, run_id, error}
    approved_at: datetime | None = None  # a person approved the YAML; step 7 runs only approved flows
    updated_at: datetime = Field(default_factory=now)
