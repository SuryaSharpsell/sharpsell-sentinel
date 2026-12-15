"""Offline stand-in for Claude, for tests and demos: TESTPILOT_FAKE_AI=1 ./testpilot ui

Replies are built from the prompt's input with simple rules, so a whole job runs without an API key.
The content is placeholder text, not a real test plan.
"""
from __future__ import annotations

import json
import re

TYPES_CYCLE = ["auto_e2e", "auto_lower", "auto_stubbed", "manual_assisted", "auto_e2e", "manual_exploratory"]


def respond(prompt: str, user: str) -> str:
    if prompt == "s2_requirements":
        return json.dumps(_requirements(user))
    if prompt == "s2_merge":
        return json.dumps({"requirement_groups": [], "gap_groups": [], "drop_gaps": []})
    if prompt == "s3_plan":
        return json.dumps(_plan(user))
    if prompt == "s3_classify":
        return json.dumps(_classify(user))
    if prompt == "s3_uploaded":
        return json.dumps(_uploaded(user))
    if prompt == "s3_cases":
        return json.dumps(_cases_as_plan(user))
    if prompt == "s3_missing":
        return json.dumps({"cases": [{**_case("Empty recipient list shows the empty state", [], 0),
                                      "group": "Share flow", "notes": "Missing: Figma shows an empty state no case checks"}],
                           "dropped_uploaded": []})
    if prompt == "testcase_columns":
        return json.dumps({"mapping": {}})
    if prompt == "s5_ids":
        return json.dumps(_ids(user))
    if prompt == "s7_label":
        return json.dumps({"cause": "environment", "reason": "Placeholder label from the offline fake AI"})
    raise ValueError(f"fake AI has no reply for prompt {prompt}")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text)) if len(s.strip()) > 12]


def _requirements(user: str) -> dict:
    reqs, gaps = [], []
    for m in re.finditer(r"\[Section reference: ([^\]]+)\]\n(.*?)(?=\n\[Section reference:|\Z)", user, re.S):
        ref, body = m.group(1), m.group(2)
        body = re.sub(r"<!--.*?-->|^#+ .*$", "", body, flags=re.M)
        sents = _sentences(body)
        if not sents:
            continue
        heading = ref.split("§")[-1].strip() or sents[0][:60]
        for j in range(0, min(len(sents), 4), 2):
            reqs.append({
                "title": f"{heading}: {sents[j][:70].rstrip('.')}",
                "text": sents[j], "acceptance_criteria": sents[j : j + 2], "source_ref": ref, "screens": [],
            })
        gaps.append({"question": f"What should happen in “{heading}” when the network is offline?",
                     "why": "Needed for the error-state test", "severity": "medium", "source_ref": ref})
    return {"requirements": reqs, "gaps": gaps[:3]}


def _uploaded_in(user: str) -> list[tuple[str, str]]:
    return re.findall(r"^- \[([^\]]+)\] (.+?)(?: \(requirement:.*)?$", user, re.M)


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{5,}", s.lower())}


def _case(title, reqs, i, from_uploaded=None):
    t = TYPES_CYCLE[i % len(TYPES_CYCLE)]
    manual = t.startswith("manual_")
    return {
        "title": title, "requirement_ids": reqs, "priority": ["P0", "P1", "P2", "P1", "P3"][i % 5], "type": t,
        "reason": {"auto_e2e": "Rule 5: repeatable UI flow with data we control",
                   "auto_lower": "Rule 4: data rule with many combinations; one E2E covers the main case",
                   "auto_stubbed": "Rule 2: depends on an outside system; stub the share intent",
                   "manual_assisted": "Rule 1: needs a visual match to Figma",
                   "manual_exploratory": "Rule 6: new feature with an unclear spec"}[t],
        "platforms": ["android", "ios"] if i % 3 == 2 else ["android", "ios", "web"],
        "preconditions": "Logged in as the QA user",
        "steps": ["Open the feature from the home screen", f"Do: {title.lower()}", "Look at the result"],
        "expected": f"The app shows the result described for “{title}”",
        "test_data": "Seeded QA account" if i % 2 else "",
        "fixtures": "Seeded recipient list" if t == "auto_stubbed" else "",
        "automation_path": "Needs screenshot comparison against Figma" if manual else "",
        "notes": "Evidence: screenshot of the final screen. Device: Pixel 7 emulator" if manual else "",
        "from_uploaded": from_uploaded,
    }


def _plan(user: str) -> dict:
    uploaded = _uploaded_in(user.split("Requirements to cover")[0].split("These requirements still")[0])
    used: set[str] = set()
    cases = []
    part = user.split("Requirements to cover")[-1].split("These requirements still have no test case")[-1]
    for i, m in enumerate(re.finditer(r"^(REQ-[A-Z0-9]+-\d+): (.+)$", part, re.M)):
        rid, title = m.group(1), m.group(2).strip()
        src = next((u for u, ut in uploaded if u not in used and _words(ut) & _words(title)), None)
        if src:
            used.add(src)
        cases.append(_case(f"{title[:80]} works", [rid], 2 * i, src))
        cases.append(_case(f"{title[:60]} shows an error when offline", [rid], 2 * i + 1))
    return {"cases": cases, "dropped_uploaded": []}


def _uploaded(user: str) -> dict:
    part = user.split("Uploaded test cases to place:")[-1]
    return {"cases": [_case(t, [], i, u) for i, (u, t) in enumerate(_uploaded_in(part))], "dropped_uploaded": []}


def _cases_as_plan(user: str) -> dict:
    """Test-case jobs: every uploaded case comes back with its group (its Feature column, else "Share flow")."""
    part = user.split("Test cases to prepare:")[-1]
    out = []
    for i, m in enumerate(re.finditer(r"^- \[([^\]]+)\] (.+?)(?: \(requirement:.*)?$\n(?:  Feature: (.+)$)?", part, re.M)):
        out.append({**_case(m.group(2), [], i, m.group(1)), "type": "auto_e2e" if i % 3 else "manual_assisted",
                    "automation_path": "" if i % 3 else "Needs a seeded account", "group": m.group(3) or "Share flow"})
    return {"cases": out, "dropped_uploaded": []}


def _classify(user: str) -> dict:
    """Review pass: webhooks/delivery -> outside system, consent -> backend rule, one exploratory per open question."""
    cases = []
    for m in re.finditer(r"^Case (\d+): (.+?)(?=^Case \d+:|^Open questions|\Z)", user, re.M | re.S):
        text = m.group(2).lower()
        cases.append({"case": int(m.group(1)), "priority": "P0" if m.group(1) == "1" else "P2",
                      "outside_system": "Meta webhooks" if "webhook" in text or "deliver" in text else "",
                      "backend_or_logic_only": "consent" in text, "reason": f"Rule 5: placeholder reason {m.group(1)}"})
    qs = re.findall(r"^- (.+\?)$", user.split("Open questions about these requirements:")[-1], re.M)
    rid = (re.search(r"^  (REQ-[A-Z0-9]+-\d+):", user, re.M) or [None, ""])[1]
    explore = [{"title": f"Explore: {qs[0][:60]}", "requirement_ids": [rid], "focus": ["Try it"], "open_questions": qs[:1]}] if qs else []
    return {"cases": cases, "exploratory": explore}


def flaky(title: str) -> bool:
    """Cases the fake treats as hard: their first flow fails."""
    return "offline" in title.lower() or "template" in title.lower()


def needs_new_id(title: str) -> bool:
    """Cases whose element the app has no ID for: they get no flow."""
    return "offline" in title.lower()


def _ids(user: str) -> dict:
    """One element per case: the first existing ID, plus a proposed one for cases that need a new ID."""
    existing = re.findall(r"^- ([a-z0-9_]+(?:\{[a-z_]+\})?)\s+\(", user, re.M)
    first = next((i for i in existing if "{" not in i), None)
    key = (re.search(r"\(key ([A-Z0-9]+)\)", user) or [None, "feat"])[1].lower()
    cases = []
    for m in re.finditer(r"^(TC-[A-Z0-9]+-\d+): (.+)$", user, re.M):
        els = [{"screen": "Main", "element": "Share button", "semantics_id": first or f"{key}_share_button", "existing": bool(first)}]
        if needs_new_id(m.group(2)):
            els.append({"screen": "Main", "element": "Offline banner", "semantics_id": f"{key}_offline_banner", "existing": False})
        cases.append({"tc_id": m.group(1), "elements": els})
    return {"cases": cases}


def agent(prompt: str, user: str, call_tool) -> str:
    """Offline stand-in for the flow writer (s6) and fixer (s7): writes a valid flow through the tools.
    A flaky case gets a FAKE_FAIL marker the fake Maestro fails on; the fixer removes it."""
    if prompt == "s6_write_flow":
        rel = re.search(r"^Write the flow at: (\S+)", user, re.M).group(1)
        key = re.search(r"^Feature key: ([A-Z0-9]+)", user, re.M).group(1)
        tc = re.search(r"^(TC-[A-Z0-9]+-\d+): (.+)$", user, re.M)
        reqs = re.search(r"Requirements: ([^·\n]*)", user).group(1).strip()
        ids = re.findall(r"-> id: ([a-z0-9_]+)", user) or ["placeholder_id"]
        call_tool("read_file", {"path": "README.md"})
        start = rel.rsplit("/", 1)[0] + "/subflows/start.yaml"
        if "has no start subflow yet" in user:
            call_tool("write_file", {"path": start, "content": (
                "# Start of the group's cases (placeholder from the offline fake AI)\nappId: ${APP_ID}\n---\n"
                f"- launchApp:\n    stopApp: false\n- runFlow:\n    when:\n      notVisible:\n        id: {ids[0]}\n"
                "    commands:\n      - launchApp\n")})
        tags = "".join(f"  - {t}\n" for t in [key, tc.group(1), *[r.strip() for r in reqs.split(",") if r.strip()]])
        marker = "# FAKE_FAIL\n" if flaky(tc.group(2)) else ""
        block = user.split("\nSteps:\n", 1)[1].split("\nExpected:", 1)[0] if "\nSteps:\n" in user else ""
        steps = re.findall(r"^\d+\. (.*)$", block, re.M)
        mark = lambda n: f"# Step {n}: {steps[n - 1]}\n" if n <= len(steps) else ""  # rule 11
        flow = (f"# What it checks: {tc.group(2)} (placeholder flow from the offline fake AI)\n{marker}"
                f"appId: ${{APP_ID}}\nname: \"{tc.group(1)}: {tc.group(2)[:60]}\"\ntags:\n{tags}---\n"
                f"{mark(1)}- runFlow: subflows/start.yaml\n{mark(2)}- tapOn:\n    id: {ids[0]}\n"
                f"{mark(3)}- extendedWaitUntil:\n    visible:\n      id: {ids[-1]}\n"
                f"    timeout: 10000\n- assertVisible:\n    id: {ids[-1]}\n"
                + "".join(f"# Step {n}: not automated: placeholder from the offline fake AI\n" for n in range(4, len(steps) + 1)))
        call_tool("write_file", {"path": rel, "content": flow})
        return call_tool("lint_flow", {"path": rel}).splitlines()[0] + f": wrote {rel}"
    if prompt == "s7_fix_flow":
        rel = re.search(r"^Flow file: (\S+)", user, re.M).group(1)
        text = call_tool("read_file", {"path": rel})
        if "FAKE_GIVE_UP" in text:
            call_tool("give_up", {"cause": "app_bug", "reason": "The app shows another screen (fake)"})
            return "Gave up"
        call_tool("write_file", {"path": rel, "content": text.replace("# FAKE_FAIL\n", "")})
        call_tool("lint_flow", {"path": rel})
        return "Removed the failing step"
    raise ValueError(f"fake agent has no behaviour for prompt {prompt}")
