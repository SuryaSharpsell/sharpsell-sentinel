# Test Pilot (Sharpsell)

Local web app that takes a PRD, Figma and builds, and walks a feature through the 9-step test pipeline:
inputs → requirements and PRD gaps → test plan → review → element IDs → Maestro flows → run and fix → suite run → report.

**This is v0.2 (milestones M1–M3 of the build spec).** Working now:

- Home, New job and Job pages, with live progress over a WebSocket (reload-safe, reconnects by itself)
- Step 1 **Read inputs**: one or more PRD documents (PDF/DOCX/Markdown files and Notion page links, sub-pages included) combined into one Markdown PRD whose section refs name the document and page, Figma via the REST API (frames, on-screen text, PNGs) or PNG uploads, existing test cases (XLSX/CSV, columns matched automatically; saved as plan **v0**), APK / iOS simulator `.app` app-ID check, web URL check
- Step 2 **Requirements and PRD gaps** with Claude: numbered `REQ-<KEY>-NN` requirements with acceptance criteria and PRD source, plus questions for the PM that you can answer or ignore in the UI
- Step 3 **Test plan** with Claude: `TC-<KEY>-NNN` cases with priority (P0–P3), type (`auto_e2e`, `auto_lower`, `auto_stubbed`, `manual_assisted`, `manual_exploratory`) and the rubric rule behind it, steps, expected result, test data, fixtures, and a path to automation for manual cases. Uses requirements, Figma screens, gap answers and your uploaded cases (their IDs are kept when they look like real IDs, and every uploaded case is linked or listed as dropped). Code check: every requirement has at least one case (one fill-in AI call, then the step fails and names the requirement)
- Step 4 **Review**: the job shows "Waiting for you" until you click **Approve plan**
- **Test cases tab**: table with search and filters (priority, type, requirement), side panel to view and edit a case, add and delete cases, version picker, Compare, Download XLSX / CSV, Upload edited file, Regenerate, Approve plan
- **Versions**: v0 = uploaded file, v1 = AI plan, then a new version on the first edit after an approval, on Regenerate, and on each re-uploaded file. Edits to an unapproved version update it in place (each edit is logged). Approved versions and v0 are never changed
- **Compare**: any two versions (shortcuts: uploaded vs AI plan, previous vs latest). Summary counts, changed cells highlighted, click a row for old and new side by side, plus a requirement coverage view (gained and lost)
- **Export**: XLSX with 4 sheets (Test cases, Requirements, Manual list, Changes; Changes is filled when you download from Compare) and CSV (Test cases only, UTF-8 with BOM). The XLSX has Priority and Type dropdowns, and uploading it back creates a new version whose diff shows exactly what you changed
- Dry run mode: all 9 steps with stubs, no AI and no uploads
- Cancel a job, retry any step, "Run again" for steps 1–2 and "Regenerate plan" for step 3

Steps 5–9 show "Arrives in M4/M5" and are skipped after you approve the plan.

## Setup (once, on the QA Mac)

```bash
# 1. Tools
curl -LsSf https://astral.sh/uv/install.sh | sh      # Python manager (installs Python 3.12 itself)
node --version                                       # Node 18+ (only needed if you change the UI)

# 2. Config
cp config.example.toml config.toml                   # edit app_repo_path if sharp-sell isn't next to this folder

# 3. Secrets: either export them (e.g. in ~/.zshrc) ...
export ANTHROPIC_API_KEY=sk-ant-...                  # needed for steps 2 and 3
export FIGMA_TOKEN=figd_...                          # Figma > Settings > Security > Personal access tokens (read-only)
export NOTION_TOKEN=ntn_...                          # optional, for PRDs in Notion (see below)
# ... or put the same KEY=value lines in .env next to this README (gitignored; ./testpilot loads it)
```

Optional: install Android command-line tools so `apkanalyzer` can read APK app IDs (without it you only get a warning).

### PRDs in Notion

1. Notion → Settings → Connections → **Develop or manage integrations** → New integration (type Internal, capability **Read content** only). Copy its secret into `NOTION_TOKEN`.
2. Open each PRD page → **•••** → **Connections** → add the integration. Sub-pages are shared with it automatically.
3. Paste the page link into **PRD Notion links** on New job. Text, headings, lists, toggles, callouts, tables and sub-pages are read; databases inside the page are not (export them as CSV or PDF and upload instead).

No integration allowed in your workspace? Export the page (••• → Export → PDF or Markdown) and upload the file.

## Run

```bash
./testpilot ui        # opens http://127.0.0.1:7777
```

The first run installs Python packages into `backend/.venv`. The built UI is in `frontend/dist`; if it's missing, the launcher builds it with npm.

Try it in this order:
1. **New job → tick Dry run → Start.** Watch all 9 steps tick through. Reload the page mid-run: the state is the same.
2. **A real job:** upload a PRD, add a Figma link (or PNG exports), a build or web URL, and optionally your current test cases. Step 2 lists requirements and PRD gaps; step 3 writes the plan and the job waits for you.
3. **Test cases tab:** filter, open a case, edit it, then **Approve plan**. Edit again after approving: a new version starts. Use **Compare → Uploaded vs AI plan** to see what the AI changed from your file.
4. **Round trip:** Download XLSX, change a priority and delete a row in Excel, then **Upload edited file**. Compare previous vs latest shows just those changes.

No API key handy? `TESTPILOT_FAKE_AI=1 ./testpilot ui` runs every step with an offline stand-in for Claude (placeholder text, for trying the screens only).

### Test case spreadsheet columns

Download and upload use the same headers, in this order: ID, Title, Requirement, Priority, Type, Reason, Platforms, Preconditions, Steps, Expected, Test data, Automation path, Notes. The first 11 are the build spec's fixed order; the last two come back on upload so nothing is lost. Steps are one per line (numbering is optional), requirements and platforms are comma-separated. A re-uploaded file needs the ID column so cases can be matched; rows without an ID become new cases. Columns missing from the file keep their values from the latest version.

## Folders

```text
testpilot                 launcher: ./testpilot ui
config.example.toml       copy to config.toml (gitignored)
backend/app/
  api/                    REST (jobs.py) and WebSocket (ws.py)
  engine/pipeline.py      runs steps in order, saves state, emits events
  api/testcases.py        test cases: versions, edit, approve, diff, export, re-upload
  engine/steps/           s1_ingest.py, s2_requirements.py, s3_plan.py, s4_review.py, stubs.py
  versions.py             test case versions: copy-on-write edits, coverage, diff, spreadsheet rows
  exporters/              xlsx.py (4 sheets), csv.py (UTF-8 BOM), columns.py
  agents/claude.py        Claude wrapper: JSON schema check, one retry, token logging, {{include:x}} in prompts
  agents/prompts/         one .md prompt per AI step (versioned); rubric.md = manual vs automation rubric
  agents/fake.py          offline stand-in for Claude (TESTPILOT_FAKE_AI=1, tests)
  parsers/                prd, notion, figma, testcases, builds
  db/models.py            SQLite tables
backend/tests/            pytest (39 tests, fake AI, Figma and Notion)
frontend/src/             React + Vite + Tailwind
data/                     jobs, uploads, testpilot.db (gitignored)
```

## Development

```bash
cd backend && uv sync --extra dev && uv run pytest        # backend tests
./testpilot ui --reload --no-open                         # backend with auto-reload
cd frontend && npm install && npm run dev                 # UI with hot reload on :5173 (proxies to :7777)
cd frontend && npm run build                              # rebuild frontend/dist
```

## Security

- Listens on 127.0.0.1 only. Keys come from environment variables or the gitignored `.env`, never from files in git.
- `prod` is blocked as an environment.
- Uploads and results stay in `data/` on this Mac.
- Get infosec approval for the AI provider setup before uploading client PRDs.

## Changing the rubric

`backend/app/agents/prompts/rubric.md` is copied from the strategy doc and pulled into the step 3 prompts with `{{include:rubric}}`. Edit it there and bump its version line; `llm_calls.prompt_version` records both, e.g. `s3_plan@1+rubric@1`.

## Next (from the build spec)

- **M4** Maestro runner: devices, build install, live steps, evidence report, step 9 summary and branch
- **M5** Element-ID check, flow writer, run-and-fix loop
