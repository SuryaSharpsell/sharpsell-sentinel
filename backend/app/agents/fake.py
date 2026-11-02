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
    if prompt == "s3_uploaded":
        return json.dumps(_uploaded(user))
    if prompt == "testcase_columns":
        return json.dumps({"mapping": {}})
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
