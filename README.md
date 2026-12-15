# Sentinel (Sharpsell)

Sentinel was called Test Pilot. The old names still work for now: `./testpilot` runs `./sentinel`, `TESTPILOT_*` variables are read when the `SENTINEL_*` one isn't set, and an existing `data/testpilot.db` keeps being used. Git branches keep their `testpilot/` prefix (`testpilot/<feature>`, `testpilot/suite`) so existing branches still match.

Local web app that takes a PRD, Figma and builds, and walks a feature through the 9-step test pipeline:
inputs → requirements and PRD gaps → test plan → review → element IDs → Maestro flows → run and fix → suite run → report.

**This is v0.4 (milestones M1–M5 of the build spec).** Working now:

- Home (each job with its plan size and passed / failed test cases, from each case's newest run), New job and Job pages, with live progress over a WebSocket (reload-safe, reconnects by itself)
- Step 1 **Read inputs**: one or more PRD documents (PDF/DOCX/Markdown files and Notion page links, sub-pages included) combined into one Markdown PRD whose section refs name the document and page, Figma via the REST API (frames, on-screen text, PNGs) or PNG uploads, existing test cases (XLSX/CSV, columns matched automatically, a Feature / Module column becomes the case's feature group; saved as plan **v0**), APK / iOS simulator `.app` app-ID check, web URL check
- Step 2 **Requirements and PRD gaps** with Claude: numbered `REQ-<KEY>-NN` requirements with acceptance criteria and PRD source, plus questions for the PM that you can answer or ignore in the UI
- **Start from test cases** (New job > Start from: My test cases + Figma): your sheet is the plan. Figma is required, the PRD optional. Step 2 extracts requirements only when there is a PRD. Step 3 keeps every case's ID, title and what it tests, and fills type, reason, platforms and feature group (prompt `s3_cases`), then compares the plan with the Figma screens (and the PRD's requirements) and adds the cases it misses, marked **suggested** (prompt `s3_missing`). You review and approve the plan as usual
- **Feature groups**: every case has one ("Share flow", "Conversation screen"): the sheet's Feature column, else the AI's pick, reusing names other jobs use. Edit it in the case panel; filter by it on the Test cases tab. A group is the case's folder in the suite (`Maestro/share-flow/`)
- Step 3 **Test plan** with Claude: `TC-<KEY>-NNN` cases with priority (P0–P3), type (`auto_e2e`, `auto_lower`, `auto_stubbed`, `manual_assisted`, `manual_exploratory`) and the rubric rule behind it, steps, expected result, test data, fixtures, and a path to automation for manual cases. Uses requirements, Figma screens, gap answers and your uploaded cases (their IDs are kept when they look like real IDs, and every uploaded case is linked or listed as dropped). Code check: every requirement has at least one case (one fill-in AI call, then the step fails and names the requirement)
- Step 4 **Review**: the job shows "Waiting for you" until you click **Approve plan**
- **Test cases tab**: table with search and filters (priority, type, requirement), side panel to view and edit a case, add and delete cases, version picker, Compare, Download XLSX / CSV, Upload edited file, Regenerate, Approve plan
- **Versions**: v0 = uploaded file, v1 = AI plan, then a new version on the first edit after an approval, on Regenerate, and on each re-uploaded file. Edits to an unapproved version update it in place (each edit is logged). Approved versions and v0 are never changed
- **Compare**: any two versions (shortcuts: uploaded vs AI plan, previous vs latest). Summary counts, changed cells highlighted, click a row for old and new side by side, plus a requirement coverage view (gained and lost)
- **Export**: XLSX with 4 sheets (Test cases, Requirements, Manual list, Changes; Changes is filled when you download from Compare) and CSV (Test cases only, UTF-8 with BOM). The XLSX has Priority and Type dropdowns, and uploading it back creates a new version whose diff shows exactly what you changed
- **Flows and runs tab** (M4): pick iOS / Android / web, a device (Boot buttons for shut-down simulators and AVDs; a booted emulator keeps running when Sentinel restarts), and **this job's test cases by priority** (a chip per priority in the plan with flows written / automated cases, e.g. P1 · 0/117; the flows Sentinel wrote run from the job's draft suite, and **Write N flows** starts steps 6-7 for the cases that have none), or flows picked from the app repo's suite (with select-all by priority), then Run. Each flow shows step 7's verdict in words: passed 3 runs in a row, or couldn't pass and why. While it runs: "Running 2 of 5: TC-…" with a progress bar, and the device's screen beside the steps (about once a second; Android's notification prompt is granted before each run so it can't cover the app). Each Maestro step ticks off live. Results per flow with the failing step, error and screenshot, and a link to `evidence.html` (built by the app repo's own `make_evidence_report.py`). Flow list with last result per platform and a read-only YAML view. Open Maestro Studio button
- Runs use the same command line as `Maestro/run_report.sh` (APP_ID, HTML-DETAILED report, `--debug-output`, run from the suite folder so `config.yaml` and its excluded tags apply). One run at a time per device; others queue. The job's build is installed first unless the device already has that exact build (sha256)
- Step 5 **Element IDs** (M5): searches the feature's code (`[flows] code_path`, or the job's own folder set on the Flows tab) for `*SemanticsIds` files and `Semantics(identifier:)`, and reads the uploaded semantics ID list if there is one (Flows tab > Element IDs > Upload ID list, or on New job; CSV `semantics_id,screen,element`, JSON or one ID per line, `{name}` for patterns; works without the app code on this Mac). Claude lists the elements each approved `auto_e2e` case touches and picks an existing ID; when the app has none it suggests a name for the app team. Code checks every ID against the app (defined? used by a widget?). Result: the ID contract on the Flows tab and `proposed_ids.patch` (constants for the missing IDs, added to the feature's IDs file; `git apply --check`-clean, never applied by Sentinel)
- Step 6 **Write flows** (M5): one Maestro flow per picked case, written by Claude with file tools (read the suite's README, subflows and flows; write only in `<suite>/<feature>/`; lint until it passes). Works in a per-job copy of the suite (`data/jobs/<job>/suite/`), so the app repo is only read. Cases that run on web also get a web wrapper like the suite's `web/` flows. Which cases: **Pick cases** on the Flows tab, else `[flows] priorities` / `max_cases` (default: P0, up to 10). Flows use only the app's semantics IDs (its code plus the uploaded list); Sentinel never makes one up. A case that needs an element the app has no ID for gets no flow: it is blocked as "no ID in the app" and listed with the missing elements. A retry rewrites flows that no longer pass lint. After step 6, step 7 waits until you approve the flows on the Flows tab (**Review the flows** > **Approve**; unticked flows leave the pick; `[flows] review = false` turns the gate off)
- `maestro/lint.py` checks the spec's 8 conventions (`appId: ${APP_ID}`, name and tags with case and requirement IDs, `id:` selectors (text only in copy assertions, as a warning), no fixed waits, ends with an assertion, no per-platform copies, no accounts or OTPs, send flows tagged `sends-message`; and every `id:` is one of the app's semantics IDs), plus `maestro check-syntax`. It also follows every `runFlow` down: each file must exist, no chain may loop back on itself, and the subflows Sentinel wrote in the feature folder must pass the subflow rules. Step 7 runs this before a flow's first device run, so a subflow another fix broke is caught as lint instead of failing every run
- Step 7 **Run and fix** (M5): runs each flow on iOS, then Android, then web (where the case and job have a build or web URL). With no device running for a platform it starts the first simulator / AVD on the Mac and waits for it (`[maestro] auto_boot`), and installs the job's build when the device doesn't have it. While any step or run is working, the Mac is kept awake with `caffeinate -ims` (`[maestro] keep_awake`; a closed lid on battery still sleeps). While writing (step 6) or fixing (step 7) a flow, the AI can look at the booted simulator / emulator through Maestro's own MCP server (`maestro mcp`): `look_at_screen` lists the real IDs and texts on screen, and `try_steps` runs a few commands to reach a screen (never a send, another app or clearState; it waits while a run uses the device). Turn it off with `[maestro] live_screen = false`. 3 passes in a row = passed. On a failure Claude gets the error, failed step, on-screen elements (Maestro's hierarchy) and the screenshot, and fixes the flow or gives up with a cause; after 5 failed runs the platform is blocked with a cause (missing ID, app bug, test data, environment). A selector whose ID step 5 found missing blocks at once, without paying for a fix. Two checks on the AI's fixes: a fix that stops checking the flow's end state (the IDs it asserts after its last action, when the app has them) is put back, so a test can't be gutted into a pass; and a "missing ID" block naming an ID the app code has becomes "test data" (the ID exists but wasn't on screen). Pilot numbers (first-run pass rate, fixes) go to `pilot_metrics.json` and the Flows tab
- **Flows tab** (M5): Element IDs card (counts, list, code folder, Download IDs patch), the flows Sentinel wrote with state and result per platform, a panel per flow (YAML, web wrapper, last error, lint, runs), and the case picker
- Step 8 **Run suite**: runs the flows step 7 passed (from the draft suite) on each platform (starting a device as step 7 does); a job without any runs the app repo's default suite (web if the job has only a web URL)
- **The app keeps running between cases** (lint rule 10): a flow starts with its group's start subflow `<group>/subflows/start.yaml`, which keeps the running app (`launchApp: stopApp: false`) and relaunches only when the app isn't on the group's entry screen. Nothing else restarts the app unless the case is tagged `fresh-app`
- **Test suite** page: one shared suite of every flow step 7 passed, from every job, grouped by feature (`data/suite/`). Each group has `_suite.yaml` and the top level `testpilot_suite.yaml` (Maestro workspace configs: ordered, carry on after a failure, leave out flows that send a message), so `maestro test --config share-flow/_suite.yaml share-flow` runs a group from the CLI. Run a group or the whole suite on a device from the page (one Maestro session, the app already installed); **Commit** puts the suite on the local branch `testpilot/suite` (never pushed)
- Step 9 **Report**: `summary.md` / `summary.json` (counts, coverage, manual list, flows, run results with evidence links) and the approved catalog committed as `tests/catalog/<feature>.yaml`, with the passed flows (and their group's subflows) in `Maestro/<group>/`, on the local branch `testpilot/<feature>` in the app repo. It uses its own git worktree under `data/worktrees/`, so your checkout and uncommitted work are never touched, and it never pushes
- Dry run mode: all 9 steps with stubs, no AI and no uploads
- Cancel a job, retry any step, "Run again" for steps 1–2 and "Regenerate plan" for step 3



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
# ... or put the same KEY=value lines in .env next to this README (gitignored; ./sentinel loads it)
```

For runs: Maestro CLI (`curl -Ls https://get.maestro.mobile.dev | bash`, the version in `config.toml [maestro]`), Xcode with an iOS Simulator, Android Studio with an AVD. Sentinel finds `adb`, `emulator` and `aapt2` in the Android SDK folder (`~/Library/Android/sdk` or `ANDROID_HOME`) without PATH changes. QA login values for flows (`LOGIN_EMAIL`, `LOGIN_OTP`) can go in `.env`; they are passed to Maestro with `-e`.

### Claude or a local model

Each job uses Claude (Anthropic API) or a local model on this Mac, picked on **New job** or any time on the job page (**AI** menu, next to the title; it applies from the next AI call, so you can switch after a step fails on credits and click Retry). "Config default" follows `[ai]` in `config.toml`, where each kind of work can go its own way, e.g. Claude for the plan and local for flows:

```toml
[ai]
plan = "claude"   # requirements and test plans (steps 2-3)
write = "local"   # element IDs, writing and fixing flows (steps 5-7)
fast = "local"    # column mapping, failure labels
```

The local model is any server with an OpenAI-compatible API (`[local] base_url`): Ollama by default, or LM Studio, llama.cpp's `llama-server`, `mlx_lm.server`. Nothing leaves the Mac. Setup with Ollama:

```bash
ollama pull qwen3-coder:30b   # writing and fixing flows: tool calling and YAML (18.6 GB)
ollama pull qwen3:30b         # requirements, plans, small tasks (18.6 GB)
```

Then in the Ollama app set **Settings → Context length** to 32k or more (or start it with `OLLAMA_CONTEXT_LENGTH=32768 ollama serve`). Ollama's default is too small for PRD sections and test plans and it cuts long prompts without an error; Sentinel notices and tells you. Local calls show in `llm_calls` as `local:<model>`.

What to expect: on a 48 GB M4 Pro these 30B mixture-of-experts models are fast enough, but both can't stay loaded with a large context, so Ollama swaps them between steps (a short pause). To avoid that, set all three `[local.models]` to `qwen3-coder:30b`. Plans from a local model are noticeably less thorough than Claude Opus; flows need more fix rounds than with Sonnet. A practical mix: Claude for steps 2-3 (a few calls per feature), local for steps 5-7 (the many calls). `gpt-oss:20b` (13.8 GB) is a lighter alternative; for step 7 fixes that also read the failure screenshot, use a vision model such as `qwen3-vl:30b` as the write model and set `[local] vision = true`.

### PRDs in Notion

1. Notion → Settings → Connections → **Develop or manage integrations** → New integration (type Internal, capability **Read content** only). Copy its secret into `NOTION_TOKEN`.
2. Open each PRD page → **•••** → **Connections** → add the integration. Sub-pages are shared with it automatically.
3. Paste the page link into **PRD Notion links** on New job. Text, headings, lists, toggles, callouts, tables and sub-pages are read; databases inside the page are not (export them as CSV or PDF and upload instead).

No integration allowed in your workspace? Export the page (••• → Export → PDF or Markdown) and upload the file.

## Run

```bash
./sentinel ui         # opens http://127.0.0.1:7777
```

The first run installs Python packages into `backend/.venv`. The built UI is in `frontend/dist`; if it's missing, the launcher builds it with npm.

Try it in this order:
1. **New job → tick Dry run → Start.** Watch all 9 steps tick through. Reload the page mid-run: the state is the same.
2. **A real job:** upload a PRD, add a Figma link (or PNG exports), a build or web URL, and optionally your current test cases. Step 2 lists requirements and PRD gaps; step 3 writes the plan and the job waits for you.
3. **Test cases tab:** filter, open a case, edit it, then **Approve plan**. Edit again after approving: a new version starts. Use **Compare → Uploaded vs AI plan** to see what the AI changed from your file.
4. **Round trip:** Download XLSX, change a priority and delete a row in Excel, then **Upload edited file**. Compare previous vs latest shows just those changes.
5. **Flows (M5):** before approving, open **Flows and runs → Pick cases** and pick 2–3 `auto_e2e` cases. Approve (step 7 starts the emulator if none is running), and watch steps 5–7: the Element IDs card, each flow going ready → running → (fixing) → passed or blocked, and the emulator window. Click a flow for its YAML and runs. For a job that is already past step 4, pick cases and click **Write flows**, or Retry step 5.

No API key handy? `SENTINEL_FAKE_AI=1 ./sentinel ui` runs every step with an offline stand-in for Claude (placeholder text, for trying the screens only).

### Runs: what to know

- **iOS** needs a simulator build (`.app`, zipped) of the app. An IPA is a device build and won't install on the Simulator. Add or replace a build on an existing job from the Run panel (no need to re-run steps 1–3). To make one for sharpsell-test (UAT): boot a simulator, run `bin/run uat deviceId=<simulator id>` in sharp-sell as usual, then zip `baseapp/build/ios/iphonesimulator/Runner.app` (`ditto -c -k --keepParent Runner.app ~/Desktop/Runner-sim.zip`).
- **Android**: if the emulator already has the app signed with another key (e.g. a debug build from Android Studio), install fails; uninstall it first (`adb uninstall <app id>`, clears its data) or untick "Install this job's build".
- **"Device server died during 'deviceInfo'"** means Maestro's own driver couldn't start on the device. Try again once; then restart the emulator. Seen with Maestro 2.11 on an Android 16 (API 36) emulator; an API 34/35 AVD is the safer choice.
- **Web** runs the `web/` flows in Maestro's Chrome with the job's web URL as `WEB_URL`; the site needs the app's `?e2e=1` switch (see the suite README). The browser is 1440x900 like `run_report.sh` (`[maestro] web_screen_size`); at Maestro's default 1024x625 the web app hides some buttons and the flows fail.
- **Flows Sentinel writes** (steps 6–7) run from `data/jobs/<job>/suite/`, a copy of the app repo's suite refreshed at step 6, so `../subflows/...` works as it will in the app repo. In sharp-sell the `Maestro/` folder isn't committed yet, so the `testpilot/` branch gets the new flows without the shared subflows; commit `Maestro/` there first. A flow blocked on a missing ID passes once the app has the ID: apply `proposed_ids.patch` (each constant still needs a `Semantics` widget where the element is drawn), rebuild, and Retry step 7.
- Run output lives in `data/jobs/<job>/runs/<run>/` (`evidence.html`, `report.html`, `evidence/`, `maestro-output.txt`, `command.txt`). Nothing is written into the app repo except by step 9's branch.

### Admin web app

New job asks what to test: the Sharpsell app (then Common, Standalone or both, with its builds) or the **Admin web app**, which takes only its web URL.

| | Sharpsell app | Admin web app |
|---|---|---|
| Repo (step 5 reads IDs, step 9 commits) | `app_repo_path` | `[apps.admin] repo_path` |
| Login | `LOGIN_EMAIL`, `LOGIN_OTP` | `ADMIN_LOGIN_EMAIL`, `ADMIN_LOGIN_OTP` (flows still read `LOGIN_EMAIL` / `LOGIN_OTP`) |
| Test switch | `?e2e=1` | `#e2e=1`, added to the URL by Sentinel |
| Shared Test suite page | yes | no, its flows stay in the job and on the admin repo's branch |

Before the first run:

1. The deployed panel must have the `#e2e=1` switch and the login IDs (`admin_login_email`, `admin_login_phone`, `admin_login_type_email`, `admin_login_submit`, `admin_login_otp`, `admin_home`). Without them Maestro sees an empty page.
2. Put a test admin with a fixed OTP in `.env` and restart Sentinel. Use a test company: admin tests change its settings for everyone.
3. Keep the checkout at `repo_path` up to date: step 5 reads the semantics IDs from the files on disk.

Admin flows use semantics IDs only, like the app's. While the panel has few IDs, expect many cases to stop as "missing ID"; step 5 gives a patch that adds them. If the admin repo has no `Maestro/` suite, the job starts from `backend/app/maestro/starter_admin/`, and step 9 commits it with the flows.

### Admin settings before an app test

Some app cases need an admin setting first, for example "source `lms` is Locked". Give the app job an **Admin web app URL** (on New job, or later on the **Run & fix** tab under **Admin settings**). A case then lists what it needs in **Preconditions**, one line per setting:

```
Admin: set source | SOURCE=lms | ENABLED=on | MODE=locked
Admin: set consent level | LEVEL=L2
Admin: set number masking | MASKING=on
```

That panel lists the actions and their values. Step 3 writes these lines when the job has an admin URL, and step 4 marks lines it can't use.

For each run, Sentinel:

1. Logs in to the admin panel in a hidden browser (`ADMIN_LOGIN_EMAIL` / `ADMIN_LOGIN_OTP`) and changes only the settings that differ. Evidence: `runs/<run>/admin/`.
2. Closes the app fully (login is kept), so it reads the new settings when it starts.
3. Runs the case's normal flow.
4. After the last run, puts the settings back to their **normal values**.

Cases with no `Admin:` line run first, then cases are grouped by the settings they need. Expect 30 to 60 seconds for each change. If the admin part fails, the app test does not run and the case is blocked as "admin setup failed", with a screenshot; the AI does not try to fix it.

Keep the company safe:

- Enter each setting's normal value once (Run & fix > Admin settings). A case whose setting has no normal value does not run.
- Settings are put back after pass, fail and cancel. If Sentinel was stopped midway, the home page shows **Admin settings left changed** with a **Put back** button.
- Runs on the same admin URL wait for each other.
- The app re-reads its share config in the background after start, with no "done" signal, so a very fast first step could still see the old value. Flows wait for the screen that shows it.

Actions live in `backend/app/maestro/starter_admin/actions/`, or in the admin repo's `Maestro/actions/` once it has one. Each file's header lists its parameters (`# Key:`, `# Values:`, `# Never:`). The Share config IDs they use are on the admin panel's `feat/maestro-e2e-switch` branch, which must be deployed first.

### Test case spreadsheet columns

Download and upload use the same headers, in this order: ID, Title, Requirement, Priority, Type, Reason, Platforms, Preconditions, Steps, Expected, Test data, Automation path, Notes. The first 11 are the build spec's fixed order; the last two come back on upload so nothing is lost. Steps are one per line (numbering is optional), requirements and platforms are comma-separated. A re-uploaded file needs the ID column so cases can be matched; rows without an ID become new cases. Columns missing from the file keep their values from the latest version.

## Folders

```text
sentinel                  launcher: ./sentinel ui (./testpilot: old name, runs it)
config.example.toml       copy to config.toml (gitignored)
backend/app/
  api/                    REST (jobs.py) and WebSocket (ws.py)
  engine/pipeline.py      runs steps in order, saves state, emits events
  api/testcases.py        test cases: versions, edit, approve, diff, export, re-upload
  api/generated.py        steps 5-7 on the Flows tab: ID contract and patch, case pick, written flows
  engine/steps/           s1_ingest … s4_review, s5_ids.py, s6_write_flows.py, s7_verify.py, s8_run.py, s9_report.py, stubs.py
  versions.py             test case versions: copy-on-write edits, coverage, diff, spreadsheet rows
  exporters/              xlsx.py (4 sheets), csv.py (UTF-8 BOM), columns.py
  maestro/                devices.py (list, boot, install), runner.py (maestro test + live steps), output_parser.py,
                          results.py (commands.json), flows.py (suite flows, tags, default suite),
                          semantics.py (IDs in the app code, proposed patch), lint.py (flow conventions),
                          workspace.py (draft suite, AI file tools, case pick, hierarchy summary)
  gitops.py               commit to testpilot/<feature> in a separate worktree (never pushes)
  agents/claude.py        Claude wrapper: JSON schema check, one retry, token logging, {{include:x}} in prompts;
                          run_agent = tool-use loop for steps 6-7 (each turn logged)
  agents/prompts/         one .md prompt per AI step (versioned); rubric.md = manual vs automation rubric
  agents/local.py         local models through an OpenAI-compatible API (Ollama, LM Studio, llama.cpp, MLX)
  agents/fake.py          offline stand-in for Claude (SENTINEL_FAKE_AI=1, tests)
  parsers/                prd, notion, figma, testcases, builds
  db/models.py            SQLite tables
backend/tests/            pytest (63 tests: fake AI, Figma, Notion, a fake `maestro` and a throwaway app repo)
frontend/src/             React + Vite + Tailwind
data/                     jobs (uploads, artifacts, runs), worktrees, sentinel.db (gitignored; testpilot.db in older folders)
```

## Development

```bash
cd backend && uv sync --extra dev && uv run pytest        # backend tests
./sentinel ui --reload --no-open                          # backend with auto-reload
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

v1 (M1–M5) is built. Left from M5: the **pilot run** on the real feature (pick a handful of P0 cases, run steps 5–9 with real keys and devices, and read `pilot_metrics.json`).

Notes on M5 vs the spec: step 6 uses the Anthropic SDK's tool-use loop with Sentinel's own file tools (read anywhere in the draft suite, write only in the feature folder, lint) rather than the Agent SDK, so it has no shell access and runs offline in tests. Step 7 reads the on-screen elements from Maestro's own failure capture (`screen-hierarchy/`) instead of calling `maestro hierarchy` afterwards, which also works on web.
