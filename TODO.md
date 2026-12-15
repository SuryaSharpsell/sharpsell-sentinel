# Test Pilot: to do

Work agreed on but set aside for later. Newest first.

## Fast path for detailed test-case uploads (step 3)

Added 2026-11-11. Status: planned, not started.

**Problem.** For a job started from test cases, step 3 sends every uploaded case back through the AI (`s3_cases`, 10 at a time) and then runs a Figma "missing cases" pass (`s3_missing`). On the detailed Commwiz sanity sheet (50 cases) this:
- took about 9.5 minutes,
- dropped 13 cases back to their raw rows because the AI's reply skipped them ("kept as uploaded"),
- ignored the sheet's Automation column, so 8 Semi/Manual cases came out as automated ("65 automated · 0 manual"),
- added 15 Figma-suggested cases nobody asked for.

**Rule.** Nothing may depend on one file's layout: after deployment every team's sheet will look different. The AI handles what varies between sheets (matching columns, filling gaps, asking questions); code makes the decisions.

**Plan.**
1. Step 1, column matching (`testcase_columns` prompt, AI, any layout): add the fields it doesn't know yet: feature group, automation (auto / semi / manual), and whether the case sends a message. Every sheet then arrives in the same shape.
2. Step 3, completeness check (code, on the standard fields, not on any column name):
   - A case that already has steps, expected result, group, platforms and automation is taken as it is, with no AI rewrite.
   - Only cases with missing fields go to the AI, and only for those fields, on the fast model.
   - Steps written as one paragraph get split into single actions by the AI, without changing what they say.
3. Questions instead of rewrites: one AI pass lists real questions (conflicts, vague expected results, missing data, unknown IDs). They show at step 4; the user answers them before flows are written.
4. Figma "missing cases" check becomes an opt-in button, not something that always runs.
5. The sheet's own automation type, priority and group always win; the AI never overrides them.
6. Step 4 stays a short check; with no questions and no suggestions it can approve itself.

**Done when.** Tested on two sheets: the detailed `commwiz_sanity_steps.xlsx` (fast route: seconds, all 50 cases intact, Automation labels kept) and a rough tester sheet such as `commwiz_sanity_orginal.xlsx` (full preparation still works).

## Step 7 pass rule: 2 or 3 passes in a row

Added 2026-11-06. Status: proposed, waiting for a decision.

Today a flow needs `[flows] passes = 3` clean runs in a row. Proposal: 2 for a flow that passed on its first try, 3 for a flow the AI had to fix.

## Video evidence for passed and failed runs

Added 2026-11-06. Status: planned, deferred ("not now").

Record each run outside Maestro (`adb shell screenrecord` / `xcrun simctl io recordVideo`), keep the last passing and last failed video per case and platform, one video per suite run with case chapters, a player with "jump to failed step", `[evidence] video` settings. Videos stay in `data/`, never committed. Cons to weigh: disk space, CPU load on the device, Android's 3-minute limit, secure screens recording black, data visible on screen, no web.
