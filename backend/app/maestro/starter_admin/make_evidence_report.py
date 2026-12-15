#!/usr/bin/env python3
"""Builds evidence.html for one run_report.sh run.

Reads <run>/evidence/<test>/commands.json (every step and its status), the
test's YAML (its `name:` and header comment) and the screenshots Maestro saved,
and writes <run>/evidence.html. Failed tests come first, each with:
  - a clear title (the flow's `name:`)
  - what the test checks (the flow's header comment)
  - what went wrong, in plain English, and where (step, screen/subflow)
  - the screenshot Maestro took at the failure, then the test's own shot
  - the raw Maestro error, folded away under "Technical details"

Usage: make_evidence_report.py Maestro/reports/<timestamp>
Works for run_report.sh runs and for Studio runs copied in by studio_report.sh.
"""
import base64
import html
import json
import re
import sys
from datetime import datetime
from urllib.parse import quote
from pathlib import Path

SUITE_DIR = Path(__file__).resolve().parent

# Plain-English names for CommwizShareSemanticsIds. Anything not listed is
# derived from the id itself (commwiz_share_search_clear -> "Search clear").
ELEMENT_NAMES = {
    "sheet": "the share sheet",
    "dialog": "the share dialog",
    "(sheet|dialog)": "the share sheet (dialog on web)",
    "title": "the share sheet title",
    "close": "the ✕ close button",
    "loader": "the loading spinner",
    "step_select_recipient": "the Select Recipient screen",
    "step_recipient_details": "the Confirm / Add Recipient screen",
    "step_templates": "the Choose Template screen",
    "search_field": "the search box",
    "search_clear": "the clear-search (✕) button",
    "add_recipient_button": "the “+” add recipient button",
    "search_too_short": "the “Type at least 4 characters” message",
    "search_no_results": "the “No results” message",
    "search_no_results_add_recipient": "the “Add new recipient” button under No results",
    "recent_header": "the Recent Conversations header",
    "recent_toggle": "the View More / View Less toggle",
    "recent_empty": "the empty Recent Conversations message",
    "phonebook_header": "the Phonebook header",
    "phonebook_empty": "the empty Phonebook message",
    "select_recipient_back": "the Back button on Select Recipient",
    "add_recipient_form": "the Add New Recipient form",
    "confirm_recipient_form": "the Confirm Recipient form",
    "recipient_lookup_error": "the recipient lookup error",
    "live_lookup_loader": "the number lookup spinner",
    "recipient_phone_field": "the recipient number field",
    "recipient_name_field": "the recipient name field",
    "name_alias_hint": "the name-change hint",
    "change_recipient": "the Change Recipient link",
    "consent_checkbox": "the consent checkbox",
    "consent_header": "the consent text",
    "consent_view_more": "the consent View more link",
    "consent_view_less": "the consent View less link",
    "opted_out_banner": "the Opted Out banner",
    # Shared by the Add and Confirm forms.
    "recipient_back": "the Back button on the recipient form",
    "recipient_continue": "the Continue button on the recipient form",
    "template_availability": "the “N template(s) available” line",
    "template_error": "the template error message",
    "template_empty": "the “no templates” message",
    "template_default_section": "the Default Template section",
    "template_all_section": "the All templates section",
    "template_back": "the Back button on Choose Template",
    "template_send": "the Send on WhatsApp button",
    "preview": "the template preview",
    "preview_title": "the template preview title",
    "preview_close": "the ✕ button on the template preview",
    "preview_read_more": "the Read more link in the preview",
    "preview_back": "the Back button on the template preview",
    "preview_select": "the “Select this template” button",
    "send_title": "the send status title",
    "send_subtitle": "the send status message",
    "send_close": "the ✕ button on the send status screen",
    "send_go_to_conversation": "the “Go to this conversation” button",
    "send_retry": "the “Try again” button",
    "send_free_form_banner": "the 24-hour free-form window banner",
    "send_success": "the “Message sent” screen",
}
ROW_PATTERNS = [
    (r"recent_recipient_(\d+)", "recent conversation #{n}"),
    (r"phonebook_recipient_(\d+)", "phonebook contact #{n}"),
    (r"template_default_(\d+)_preview", "the preview (eye) icon on default template #{n}"),
    (r"template_all_(\d+)_preview", "the preview (eye) icon on template #{n} in All templates"),
    (r"template_default_(\d+)", "default template #{n}"),
    (r"template_all_(\d+)", "template #{n} in All templates"),
    (r"send_(.+)", "the send status screen ({phase})"),
]
# Subflows, for "while …" context.
SUBFLOW_ACTIONS = {
    "open_share_sheet": "opening the share sheet (Enablement → Poster of the Day → Share)",
    "login": "logging in",
    "select_recipient": "checking Select Recipient",
    "confirm_recipient": "checking Confirm Recipient",
    "open_confirm_for_recent": "opening a recent conversation",
    "choose_template": "checking Choose Template",
    "template_preview": "checking the template preview",
    "back_to_select_recipient": "going back to Select Recipient",
    "close_share_sheet": "closing the share sheet",
}


def element_name(selector):
    if "idRegex" in selector:
        raw = selector["idRegex"]
        key = raw.removeprefix("commwiz_share_")
        if key in ELEMENT_NAMES:
            return ELEMENT_NAMES[key]
        for pattern, label in ROW_PATTERNS:
            m = re.fullmatch(pattern, key)
            if m:
                if "{n}" in label:
                    return label.format(n=int(m.group(1)) + 1)
                return label.format(phase=m.group(1).replace("_", " "))
        return f"the element “{raw}”" if key == raw else f"the {key.replace('_', ' ')}"
    if "textRegex" in selector:
        return f"the text “{selector['textRegex']}”"
    return "the expected element"


def state_words(selector):
    words = []
    if selector.get("enabled") is True:
        words.append("enabled")
    if selector.get("enabled") is False:
        words.append("disabled")
    if selector.get("selected") is True:
        words.append("selected")
    if selector.get("checked") is True:
        words.append("ticked")
    return " and ".join(words)


def evaluated(entry):
    name, body = next(iter(entry["command"].items()))
    return name, entry["metadata"].get("evaluatedCommand", {}).get(name, body)


def describe_failure(entry):
    """One plain-English sentence for the step that broke."""
    name, body = evaluated(entry)
    cond = body.get("condition") or {}
    # assertTrue with a `label:` — the label says what had to be true.
    if "scriptCondition" in cond:
        what = body.get("label") or "a required condition"
        return f"This check was not true: {what}."
    wait = ""
    if body.get("timeout"):
        wait = f" (waited {int(body['timeout']) / 1000:g} s)"
    if name == "assertConditionCommand":
        cond = body.get("condition") or {}
        if "visible" in cond:
            sel = cond["visible"]
            state = state_words(sel)
            what = element_name(sel)
            if state:
                return f"Expected {what} to be on screen and {state}, but it never was{wait}."
            return f"Expected {what} to be on screen, but it did not appear{wait}."
        if "notVisible" in cond:
            return (f"Expected {element_name(cond['notVisible'])} to be gone, "
                    f"but it was still on screen{wait}.")
    if name == "tapOnElement":
        sel = body.get("selector") or {}
        state = state_words(sel)
        return (f"Tried to tap {element_name(sel)}"
                f"{' while ' + state if state else ''}, but could not find it on screen.")
    if name == "inputTextCommand":
        return f"Could not type “{body.get('text', '')}” into the focused field."
    if name == "eraseTextCommand":
        return "Could not clear the text in the focused field."
    if name == "launchAppCommand":
        return f"Could not launch the app ({body.get('appId', '')}). Is it installed on this device?"
    if name == "takeScreenshotCommand":
        return "Could not save the evidence screenshot."
    return f"The step “{name}” failed."


def context_for(commands, failing):
    """The subflow the failing step ran in, as 'while …'."""
    idx = commands.index(failing)
    depth = failing["metadata"].get("depth", 0)
    for prev in reversed(commands[:idx]):
        if prev["metadata"].get("depth", 0) < depth:
            name, body = evaluated(prev)
            if name == "runFlowCommand":
                stem = Path(body.get("sourceDescription", "")).stem
                return SUBFLOW_ACTIONS.get(stem, f"running {stem}")
            break
    return ""


def describe_action(entry):
    """Short phrase for a step that ran, as 'right after …'."""
    name, body = evaluated(entry)
    if name == "tapOnElement":
        return f"tapping {element_name(body.get('selector') or {})}"
    if name == "inputTextCommand":
        return f"typing “{body.get('text', '')}” into the field"
    if name == "eraseTextCommand":
        return "clearing the field"
    if name == "launchAppCommand":
        return "launching the app"
    if name == "assertConditionCommand":
        cond = body.get("condition") or {}
        sel = cond.get("visible") or cond.get("notVisible") or {}
        return f"checking {element_name(sel)}"
    if name == "runFlowCommand":
        stem = Path(body.get("sourceDescription", "")).stem
        return SUBFLOW_ACTIONS.get(stem, f"running {stem}")
    return ""


def previous_action(commands, failing):
    idx = commands.index(failing)
    for prev in reversed(commands[:idx]):
        # Prefer the last thing the test *did* (tap, type) over a check.
        if (prev["metadata"]["status"] == "COMPLETED"
                and "assertConditionCommand" not in prev["command"]):
            phrase = describe_action(prev)
            if phrase:
                return phrase
    return ""


def flow_info(flow_file):
    """`name:` and header comment of a test's YAML."""
    path = SUITE_DIR / f"{flow_file}.yaml"
    if not path.is_file():
        path = SUITE_DIR / "web" / f"{flow_file}.yaml"
    if not path.is_file():
        return flow_file, "", ""
    text = path.read_text()
    m = re.search(r"^name:\s*(.+)$", text, re.M)
    title = m.group(1).strip() if m else flow_file
    spec = ", ".join(sorted(set(re.findall(r"TC-[A-Z]+-\d+", text.split("\n---", 1)[0]))))
    # Preferred: an explicit one-line `# What it checks: …` in the header.
    m = re.search(r"^# What it checks:\s*(.+)$", text, re.M)
    if m:
        return title, m.group(1).strip(), spec
    lines = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        line = line.lstrip("#").strip()
        # Drop run instructions; keep what the test checks.
        if line.startswith(("maestro ", "-e ", "-e\t")) or "maestro test" in line:
            continue
        lines.append(line)
    desc = re.sub(r"\s+", " ", " ".join(lines)).strip()
    desc = re.sub(r"^SMOKE \d+ — ", "", desc)
    # Pull spec ids (TC-UI-06, TC-LMS-01 …) out of the prose into their own line.
    spec = sorted(set(re.findall(r"TC-[A-Z]+-\d+", desc)))
    desc = re.sub(r"\s*\(?TC-[A-Z]+-\d+(?:\s*\([^)]*\))?\)?\s*(/\s*)?", " ", desc)
    desc = re.sub(r"^\W+|\s+(?=[.,:;])", "", re.sub(r"\s+", " ", desc)).strip()
    desc = re.sub(r"\s*Covers\s*\.", ".", desc)
    return title, desc[:1].upper() + desc[1:], ", ".join(spec)


def test_result(test_dir):
    commands = json.loads((test_dir / "commands.json").read_text())
    flow_file = test_dir.name
    config_name = ""
    for c in commands:
        name, body = evaluated(c)
        if name == "defineVariablesCommand":
            flow_file = body.get("env", {}).get("MAESTRO_FILENAME", flow_file)
        if name == "applyConfigurationCommand" and not config_name:
            config_name = (body.get("config") or {}).get("name", "")
    title, desc, spec = flow_info(flow_file)
    # Flows outside this suite (e.g. a Studio workspace) still get their `name:`.
    if title == flow_file and config_name:
        title = config_name
    # Studio runs keep videos next to artifacts/.
    videos = sorted(test_dir.glob("videos/*.mp4")) + sorted(test_dir.parent.glob("videos/*.mp4"))
    failed = [c for c in commands if c["metadata"]["status"] == "FAILED"]
    # The deepest failed entry is the step that broke; its parent runFlow
    # steps fail with it.
    failing = max(failed, key=lambda c: c["metadata"].get("depth", 0)) if failed else None
    result = {
        "file": flow_file,
        "title": title,
        "description": desc,
        "spec": spec,
        "passed": not failed,
        "steps": len(commands),
        "started": (datetime.fromtimestamp(commands[0]["metadata"]["timestamp"] / 1000)
                    .strftime("%d %b %H:%M") if commands and commands[0]["metadata"].get("timestamp") else ""),
        "duration_s": sum(c["metadata"].get("duration", 0) for c in commands
                          if c["metadata"].get("depth", 0) == 0) / 1000,
        # screenshots/ = Maestro's shot at a failed step; anything else =
        # the test's own takeScreenshot (CLI: takeScreenshot/, Studio: varies).
        "failure_shots": sorted((test_dir / "screenshots").glob("*.png")) if failed else [],
        "evidence_shots": sorted(p for p in test_dir.rglob("*.png") if "screenshots" not in p.parts),
        "videos": videos,
        "dir": test_dir,
    }
    if failing:
        err = failing["metadata"].get("error") or {}
        result.update(
            what_went_wrong=describe_failure(failing),
            while_doing=context_for(commands, failing),
            right_after=previous_action(commands, failing),
            step_no=commands.index(failing) + 1,
            error=(err.get("message", "") if isinstance(err, dict) else str(err)),
            debug=(err.get("debugMessage", "") if isinstance(err, dict) else ""),
        )
    return result


def img(path, caption):
    data = base64.b64encode(path.read_bytes()).decode()
    return (f'<figure><img src="data:image/png;base64,{data}" loading="lazy" alt="{html.escape(caption)}">'
            f"<figcaption>{html.escape(caption)}</figcaption></figure>")


def card(r, run_dir):
    e = html.escape
    rel = quote(str(r["dir"].relative_to(run_dir)))
    links = (f'<a href="{e(rel)}/commands.json">all steps (JSON)</a> · '
             f'<a href="{e(rel)}/logs/maestro.log">Maestro log</a> · '
             f'file <code>{e(r["file"])}.yaml</code>')
    for i, v in enumerate(r["videos"], 1):
        label = "screen recording" if len(r["videos"]) == 1 else f"screen recording {i}"
        links = f'<a href="{e(quote(str(v.relative_to(run_dir))))}">▶ {label}</a> · ' + links
    meta = f'{r["steps"]} steps · {r["duration_s"]:.1f} s'
    if r["started"]:
        meta = f'started {r["started"]} · ' + meta
    if r["spec"]:
        meta += f' · spec cases {r["spec"]}'
    desc = f'<p><b>What this test checks:</b> {e(r["description"])}</p>' if r["description"] else ""
    if r["passed"]:
        shots = "".join(img(p, "Evidence: last checked state") for p in r["evidence_shots"])
        return (f'<section class="card pass"><h2><span class="badge">PASS</span>{e(r["title"])}</h2>'
                f'<p class="muted">{meta}</p>{desc}'
                f'<div class="shots">{shots or "<p class=muted>No screenshot captured.</p>"}</div>'
                f'<p class="muted small">{links}</p></section>')
    where = f'Step {r["step_no"]} of {r["steps"]}'
    if r["while_doing"]:
        where += f', while {r["while_doing"]}'
    if r["right_after"]:
        where += f', right after {r["right_after"]}'
    shots = "".join(img(p, "Screen at the moment it failed") for p in r["failure_shots"])
    shots += "".join(img(p, "Last evidence shot before the failure") for p in r["evidence_shots"])
    tech = e(r["error"] + ("\n\n" + r["debug"] if r["debug"] else ""))
    return (f'<section class="card fail"><h2><span class="badge">FAIL</span>{e(r["title"])}</h2>'
            f'<p class="muted">{meta}</p>{desc}'
            f'<div class="problem"><p><b>What went wrong:</b> {e(r["what_went_wrong"])}</p>'
            f'<p><b>Where:</b> {e(where)}.</p></div>'
            f'<div class="shots">{shots or "<p class=muted>No screenshot captured.</p>"}</div>'
            f'<details><summary>Technical details</summary><pre>{tech or "No error message recorded."}</pre></details>'
            f'<p class="muted small">{links}</p></section>')


def render(run_dir, results):
    passed = sum(r["passed"] for r in results)
    failed = len(results) - passed
    ordered = sorted(results, key=lambda r: (r["passed"], r["file"]))
    failed_list = "".join(f'<li>{html.escape(r["title"])} — {html.escape(r["what_went_wrong"])}</li>'
                          for r in ordered if not r["passed"])
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Maestro Evidence Report</title>
<style>
:root{{--bg:#f6f7f9;--fg:#1d2129;--card:#fff;--muted:#6b7280;--pass:#15803d;--fail:#b91c1c;--failbg:#fef2f2;--line:#e5e7eb}}
@media (prefers-color-scheme:dark){{:root{{--bg:#111318;--fg:#e8eaed;--card:#1b1e25;--muted:#9aa0a6;--pass:#4ade80;--fail:#f87171;--failbg:#2a1517;--line:#2c3038}}}}
body{{margin:0;padding:24px 16px;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,system-ui,sans-serif}}
main{{max-width:1100px;margin:auto}} h1{{margin:0 0 4px}} .muted{{color:var(--muted)}} .small{{font-size:13px}}
.summary{{font-size:18px;margin:0 0 8px}} .failed-list{{margin:0 0 20px}}
.card{{background:var(--card);border:1px solid var(--line);border-left:6px solid var(--pass);border-radius:10px;padding:14px 18px;margin:0 0 14px}}
.card.fail{{border-left-color:var(--fail)}} .card h2{{font-size:18px;margin:0;display:flex;gap:10px;align-items:center}}
.badge{{font-size:12px;font-weight:700;padding:2px 8px;border-radius:999px;color:#fff;background:var(--pass)}}
.fail .badge{{background:var(--fail)}}
.problem{{background:var(--failbg);border-radius:8px;padding:2px 12px;margin:10px 0}}
pre{{white-space:pre-wrap;background:var(--bg);padding:10px;border-radius:6px;overflow:auto;font-size:13px}}
.shots{{display:flex;gap:12px;flex-wrap:wrap}} figure{{margin:0;width:200px}}
img{{width:100%;border:1px solid var(--line);border-radius:8px}} figcaption{{font-size:12px;color:var(--muted)}}
a{{color:inherit}} summary{{cursor:pointer;color:var(--muted)}}
</style></head><body><main>
<h1>Maestro Evidence Report</h1>
<p class="summary"><b>{passed}/{len(results)} passed</b> · {failed} failed · run {html.escape(run_dir.name)} ·
{'<a href="report.html">Maestro step-by-step report</a>' if (run_dir / "report.html").is_file() else "from Maestro Studio runs"}</p>
{f'<ul class="failed-list">{failed_list}</ul>' if failed else ''}
{"".join(card(r, run_dir) for r in ordered)}
</main></body></html>"""


def main():
    run_dir = Path(sys.argv[1]).resolve()
    # run_report.sh: evidence/<test>/commands.json
    # studio_report.sh: evidence/<studio run>/artifacts/commands.json
    tests = sorted(p.parent for p in (run_dir / "evidence").rglob("commands.json"))
    results = [test_result(d) for d in tests]
    out = run_dir / "evidence.html"
    out.write_text(render(run_dir, results))
    print(f"Evidence: {out}")


if __name__ == "__main__":
    main()
