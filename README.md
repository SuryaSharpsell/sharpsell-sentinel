# Test Pilot (Sharpsell)

Local web app that takes a PRD, Figma and builds, and walks a feature through the 9-step test pipeline:
inputs → requirements and PRD gaps → test plan → review → element IDs → Maestro flows → run and fix → suite run → report.

**This is v0.1 (milestones M1 + M2 of the build spec).** Working now:

- Home, New job and Job pages, with live progress over a WebSocket (reload-safe, reconnects by itself)
- Step 1 **Read inputs**: PRD (PDF/DOCX) to Markdown with page refs, Figma via the REST API (frames, on-screen text, PNGs) or PNG uploads, existing test cases (XLSX/CSV, columns matched automatically), APK / iOS simulator `.app` app-ID check, web URL check
- Step 2 **Requirements and PRD gaps** with Claude: numbered `REQ-<KEY>-NN` requirements with acceptance criteria and PRD source, plus questions for the PM that you can answer or ignore in the UI
- Dry run mode: all 9 steps with stubs, no AI and no uploads
- Cancel a job, retry any step, "run again" for steps 1–2

Steps 3–9 show "Arrives in M3/M4/M5" and are skipped.

## Setup (once, on the QA Mac)

```bash
# 1. Tools
curl -LsSf https://astral.sh/uv/install.sh | sh      # Python manager (installs Python 3.12 itself)
node --version                                       # Node 18+ (only needed if you change the UI)

# 2. Config
cp config.example.toml config.toml                   # edit app_repo_path if sharp-sell isn't next to this folder

# 3. Secrets (add to ~/.zshrc so they survive restarts)
export ANTHROPIC_API_KEY=sk-ant-...                  # needed for step 2
export FIGMA_TOKEN=figd_...                          # Figma > Settings > Security > Personal access tokens (read-only)
```

Optional: install Android command-line tools so `apkanalyzer` can read APK app IDs (without it you only get a warning).

## Run

```bash
./testpilot ui        # opens http://127.0.0.1:7777
```

The first run installs Python packages into `backend/.venv`. The built UI is in `frontend/dist`; if it's missing, the launcher builds it with npm.

Try it in this order:
1. **New job → tick Dry run → Start.** Watch all 9 steps tick through. Reload the page mid-run: the state is the same.
2. **A real job:** upload a PRD, add a Figma link (or PNG exports) and a build or web URL. Step 2 lists requirements and PRD gaps. Answer the gaps, then click **Run again** on step 2 to use the answers.

## Folders

```text
testpilot                 launcher: ./testpilot ui
config.example.toml       copy to config.toml (gitignored)
backend/app/
  api/                    REST (jobs.py) and WebSocket (ws.py)
  engine/pipeline.py      runs steps in order, saves state, emits events
  engine/steps/           s1_ingest.py, s2_requirements.py, stubs.py
  agents/claude.py        Claude wrapper: JSON schema check, one retry, token logging
  agents/prompts/         one .md prompt per AI step (versioned)
  parsers/                prd, figma, testcases, builds
  db/models.py            SQLite tables
backend/tests/            pytest (15 tests, fake AI + fake Figma)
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

- Listens on 127.0.0.1 only. Keys come from environment variables, never files.
- `prod` is blocked as an environment.
- Uploads and results stay in `data/` on this Mac.
- Get infosec approval for the AI provider setup before uploading client PRDs.

## Next (from the build spec)

- **M3** Test plan (step 3), review and approve (step 4), versions, diff, XLSX/CSV export
- **M4** Maestro runner: devices, build install, live steps, evidence report
- **M5** Element-ID check, flow writer, run-and-fix loop
