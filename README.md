# Test Pilot (Sharpsell)

Local web app that takes a PRD, Figma and builds, and walks a feature through the 9-step test pipeline:
inputs → requirements and PRD gaps → test plan → review → element IDs → Maestro flows → run and fix → suite run → report.

**This is v0.3 (milestones M1–M4 of the build spec).** Working now:

- Home, New job and Job pages, with live progress over a WebSocket (reload-safe, reconnects by itself)
- Step 1 **Read inputs**: one or more PRD documents (PDF/DOCX/Markdown files and Notion page links, sub-pages included) combined into one Markdown PRD whose section refs name the document and page, Figma via the REST API (frames, on-screen text, PNGs) or PNG uploads, existing test cases (XLSX/CSV, columns matched automatically; saved as plan **v0**), APK / iOS simulator `.app` app-ID check, web URL check
- Step 2 **Requirements and PRD gaps** with Claude: numbered `REQ-<KEY>-NN` requirements with acceptance criteria and PRD source, plus questions for the PM that you can answer or ignore in the UI
- Step 3 **Test plan** with Claude: `TC-<KEY>-NNN` cases with priority (P0–P3), type (`auto_e2e`, `auto_lower`, `auto_stubbed`, `manual_assisted`, `manual_exploratory`) and the rubric rule behind it, steps, expected result, test data, fixtures, and a path to automation for manual cases. Uses requirements, Figma screens, gap answers and your uploaded cases (their IDs are kept when they look like real IDs, and every uploaded case is linked or listed as dropped). Code check: every requirement has at least one case (one fill-in AI call, then the step fails and names the requirement)
- Step 4 **Review**: the job shows "Waiting for you" until you click **Approve plan**
- **Test cases tab**: table with search and filters (priority, type, requirement), side panel to view and edit a case, add and delete cases, version picker, Compare, Download XLSX / CSV, Upload edited file, Regenerate, Approve plan
- **Versions**: v0 = uploaded file, v1 = AI plan, then a new version on the first edit after an approval, on Regenerate, and on each re-uploaded file. Edits to an unapproved version update it in place (each edit is logged). Approved versions and v0 are never changed
- **Compare**: any two versions (shortcuts: uploaded vs AI plan, previous vs latest). Summary counts, changed cells highlighted, click a row for old and new side by side, plus a requirement coverage view (gained and lost)
- **Export**: XLSX with 4 sheets (Test cases, Requirements, Manual list, Changes; Changes is filled when you download from Compare) and CSV (Test cases only, UTF-8 with BOM). The XLSX has Priority and Type dropdowns, and uploading it back creates a new version whose diff shows exactly what you changed
- **Flows and runs tab** (M4): pick iOS / Android / web, a device (Boot buttons for shut-down simulators and AVDs), and the default suite or individual flows, then Run. Each Maestro step ticks off live; the Simulator, emulator or Chrome window on the Mac is the live view. Results per flow with the failing step, error and screenshot, and a link to `evidence.html` (built by the app repo's own `make_evidence_report.py`). Flow list with last result per platform and a read-only YAML view. Open Maestro Studio button
- Runs use the same command line as `Maestro/run_report.sh` (APP_ID, HTML-DETAILED report, `--debug-output`, run from the suite folder so `config.yaml` and its excluded tags apply). One run at a time per device; others queue. The job's build is installed first unless the device already has that exact build (sha256)
- Step 8 **Run suite**: runs the default suite on each platform the job has a build for and a booted device (web if the job has only a web URL)
- Step 9 **Report**: `summary.md` / `summary.json` (counts, coverage, manual list, run results with evidence links) and the approved catalog committed as `tests/catalog/<feature>.yaml` on the local branch `testpilot/<feature>` in the app repo. It uses its own git worktree under `data/worktrees/`, so your checkout and uncommitted work are never touched, and it never pushes
- Dry run mode: all 9 steps with stubs, no AI and no uploads
- Cancel a job, retry any step, "Run again" for steps 1–2 and "Regenerate plan" for step 3

Steps 5–7 (element IDs, flow writing, run-and-fix) arrive in M5 and are skipped; until then step 8 runs the app repo's existing suite.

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

For runs: Maestro CLI (`curl -Ls https://get.maestro.mobile.dev | bash`, the version in `config.toml [maestro]`), Xcode with an iOS Simulator, Android Studio with an AVD. Test Pilot finds `adb`, `emulator` and `aapt2` in the Android SDK folder (`~/Library/Android/sdk` or `ANDROID_HOME`) without PATH changes. QA login values for flows (`LOGIN_EMAIL`, `LOGIN_OTP`) can go in `.env`; they are passed to Maestro with `-e`.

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

### Runs: what to know

- **iOS** needs a simulator build (`.app`, zipped) of the app. An IPA is a device build and won't install on the Simulator. Add or replace a build on an existing job from the Run panel (no need to re-run steps 1–3). To make one for sharpsell-test (UAT): boot a simulator, run `bin/run uat deviceId=<simulator id>` in sharp-sell as usual, then zip `baseapp/build/ios/iphonesimulator/Runner.app` (`ditto -c -k --keepParent Runner.app ~/Desktop/Runner-sim.zip`).
- **Android**: if the emulator already has the app signed with another key (e.g. a debug build from Android Studio), install fails; uninstall it first (`adb uninstall <app id>`, clears its data) or untick "Install this job's build".
- **"Device server died during 'deviceInfo'"** means Maestro's own driver couldn't start on the device. Try again once; then restart the emulator. Seen with Maestro 2.11 on an Android 16 (API 36) emulator; an API 34/35 AVD is the safer choice.
- **Web** runs the `web/` flows in Maestro's Chrome with the job's web URL as `WEB_URL`; the site needs the app's `?e2e=1` switch (see the suite README). The browser is 1440x900 like `run_report.sh` (`[maestro] web_screen_size`); at Maestro's default 1024x625 the web app hides some buttons and the flows fail.
- Run output lives in `data/jobs/<job>/runs/<run>/` (`evidence.html`, `report.html`, `evidence/`, `maestro-output.txt`, `command.txt`). Nothing is written into the app repo except by step 9's branch.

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
  engine/steps/           s1_ingest.py, s2_requirements.py, s3_plan.py, s4_review.py, s8_run.py, s9_report.py, stubs.py
  versions.py             test case versions: copy-on-write edits, coverage, diff, spreadsheet rows
  exporters/              xlsx.py (4 sheets), csv.py (UTF-8 BOM), columns.py
  maestro/                devices.py (list, boot, install), runner.py (maestro test + live steps), output_parser.py,
                          results.py (commands.json), flows.py (suite flows, tags, default suite)
  gitops.py               commit to testpilot/<feature> in a separate worktree (never pushes)
  agents/claude.py        Claude wrapper: JSON schema check, one retry, token logging, {{include:x}} in prompts
  agents/prompts/         one .md prompt per AI step (versioned); rubric.md = manual vs automation rubric
  agents/fake.py          offline stand-in for Claude (TESTPILOT_FAKE_AI=1, tests)
  parsers/                prd, notion, figma, testcases, builds
  db/models.py            SQLite tables
backend/tests/            pytest (51 tests: fake AI, Figma, Notion, a fake `maestro` and a throwaway app repo)
frontend/src/             React + Vite + Tailwind
data/                     jobs (uploads, artifacts, runs), worktrees, testpilot.db (gitignored)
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

- **M5** Step 5 element-ID check (semantics IDs, ID contract, proposed IDs patch), `maestro/lint.py`, step 6 flow writer (Agent SDK, reuses subflows), step 7 run-and-fix loop (5 tries, 3 passes in a row), flow states on the Flows tab, pilot run end to end
