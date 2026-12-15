"""Flow conventions from the build spec. Step 6 must pass them before a flow is run; step 7 re-checks every fix.

1. `appId: ${APP_ID}` (an expression on APP_ID), never a literal app ID.
2. `name:` starts with the test case ID; `tags:` hold the feature key, the case ID and its requirement IDs.
3. Selectors use `id:`. Text is allowed only in assertVisible / assertNotVisible (copy checks), as a warning.
4. No fixed sleeps: waiting is `extendedWaitUntil` with a timeout.
5. The flow ends with an assertion on the end state (a trailing takeScreenshot is fine).
6. Platform differences use `runFlow` + `when: platform:`; no per-platform copies (`*_ios.yaml`).
7. No accounts or OTPs in the flow: they come from env (LOGIN_EMAIL, LOGIN_OTP) via the login subflow.
8. A flow that taps a send control carries the `sends-message` or `can-send` tag, so it stays out of default runs.
9. Every `id:` is one of the app's semantics IDs (its code, or the uploaded ID list). Test Pilot never makes one up.
10. The app is not restarted for every case: a flow starts with its group's start subflow (subflows/start.yaml), which
    keeps the running app (`launchApp: stopApp: false`) and relaunches only when the app isn't on the group's entry
    screen. Nothing else in the flow (or a subflow it always runs) restarts or clears the app, unless the case is
    tagged `fresh-app` because it really needs a fresh start.
Plus: YAML parses, and `maestro check-syntax` accepts it when the CLI is installed.
And every runFlow file exists, no runFlow chain loops back, and the feature's own subflows pass their rules.
Subflows (no test case) get rules 1, 3, 4, 7 and 9 only.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

ACTIONS = {"tapOn", "doubleTapOn", "longPressOn", "inputText", "eraseText", "swipe", "scroll", "scrollUntilVisible",
           "pressKey", "back", "launchApp", "openLink", "stopApp", "clearState", "hideKeyboard", "copyTextFrom",
           "pasteText", "inputRandomText", "inputRandomEmail", "inputRandomNumber", "inputRandomPersonName",
           "setLocation", "travel", "killApp"}
ASSERTS = {"assertVisible", "assertNotVisible", "assertTrue", "extendedWaitUntil"}
SELECTOR_CMDS = {"tapOn", "doubleTapOn", "longPressOn", "copyTextFrom", "assertVisible", "assertNotVisible"}
COPY_CHECKS = {"assertVisible", "assertNotVisible"}
NESTED = ("commands",)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
SEND_ID = re.compile(r"(^|_)send(_|$)|_send_button|send_now", re.I)
SEND_TAGS = {"sends-message", "can-send"}
FRESH_TAG = "fresh-app"
START = "start.yaml"
RELAUNCH = ("launchApp", "stopApp", "killApp", "clearState", "clearKeychain")


@dataclass
class Issue:
    rule: int  # 0 = YAML / syntax
    level: str  # error | warning
    message: str
    line: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _split(text: str) -> tuple[str, str]:
    m = re.search(r"^---\s*$", text, re.M)
    return (text[: m.start()], text[m.end():]) if m else ("", text)


def _walk(cmds, out: list[tuple[str, object]]) -> None:
    """Flatten commands, including runFlow / retry / repeat bodies."""
    for c in cmds or []:
        if isinstance(c, str):
            out.append((c, None))
            continue
        if not isinstance(c, dict):
            continue
        for name, arg in c.items():
            out.append((name, arg))
            if isinstance(arg, dict):
                for key in NESTED:
                    if isinstance(arg.get(key), list):
                        _walk(arg[key], out)


def _selector_kind(arg) -> str | None:
    """'text' when the selector matches by text, 'id' for id, None for points / no selector."""
    if isinstance(arg, str):
        return "text"
    if isinstance(arg, dict):
        if "id" in arg:
            return "id"
        if "text" in arg:
            return "text"
        if "point" in arg:
            return None
    return None


def _line_of(text: str, needle: str) -> int | None:
    i = text.find(needle)
    return text.count("\n", 0, i) + 1 if i >= 0 else None


CASE_ID_LIKE = re.compile(r"(?i)^TC-[A-Z0-9]+-\d+\w*$")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def lint_text(text: str, *, file_name: str = "flow.yaml", tc_id: str | None = None, feature_key: str = "",
              requirement_ids: list[str] | None = None, subflow: bool = False, known_ids=None) -> list[Issue]:
    """known_ids: a semantics.IdSet of the app's IDs; None skips rule 9 (no ID list yet)."""
    issues: list[Issue] = []
    head_txt, body_txt = _split(text)
    try:
        head = yaml.safe_load(head_txt) if head_txt.strip() else {}
        body = yaml.safe_load(body_txt) if body_txt.strip() else []
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        return [Issue(0, "error", f"YAML does not parse: {getattr(e, 'problem', e)}", mark.line + 1 if mark else None)]
    head = head if isinstance(head, dict) else {}
    if not isinstance(body, list):
        return [Issue(0, "error", "The part after `---` must be a list of commands")]

    app_id = str(head.get("appId", ""))
    if not head.get("url") and "${APP_ID" not in app_id.replace(" ", ""):
        issues.append(Issue(1, "error", "appId must be ${APP_ID} (or an expression on it), not a literal app ID",
                            _line_of(text, "appId")) if head_txt.strip() else
                      Issue(1, "error", "The config section is missing: start the file with appId: ${APP_ID} and then a "
                            "`---` line (Maestro refuses a flow without it: Config Section Required)"))

    misplaced = [k for c in body if isinstance(c, dict) for k in c if k in ("name", "tags", "appId", "url", "env")]
    if misplaced:
        return [Issue(0, "error", f"{', '.join(sorted(set(misplaced)))} belong in the config section ABOVE the `---` line "
                      "(next to appId), not in the command list below it. The part after `---` is only a list of commands "
                      "like `- tapOn: ...`. Rewrite the whole file in that shape.", _line_of(text, misplaced[0] + ":"))]
    tags = [str(t) for t in head.get("tags") or []]
    if not subflow:
        name = str(head.get("name", ""))
        if tc_id and not name.startswith(tc_id):
            issues.append(Issue(2, "error", f"name must start with the test case ID ({tc_id}: ...)", _line_of(text, "name")))
        need = [t for t in [feature_key, tc_id, *(requirement_ids or [])] if t]
        missing = [t for t in need if t not in tags]
        if missing:
            issues.append(Issue(2, "error", f"tags must include {', '.join(missing)}", _line_of(text, "tags")))
        if tc_id:  # a case ID that isn't this case's (copied from an example or another flow) misleads reports
            stray = [x for x in tags if CASE_ID_LIKE.match(x) and x not in need]
            if stray:
                issues.append(Issue(2, "error", f"tags hold {', '.join(stray)}, which isn't this case's ID ({tc_id}): remove it",
                                    _line_of(text, "tags")))

    flat: list[tuple[str, object]] = []
    _walk(body, flat)
    sends = bool(SEND_TAGS & set(tags))
    if tc_id and not subflow:
        for name, arg in flat:
            shot = arg if isinstance(arg, str) else arg.get("path") if isinstance(arg, dict) else None
            if name == "takeScreenshot" and shot and "${" not in str(shot) and re.match(r"(?i)tc[_-]", str(shot)) \
                    and _slug(tc_id) not in _slug(str(shot)):
                issues.append(Issue(2, "error", f"takeScreenshot {shot} names another case: use {_slug(tc_id)}",
                                    _line_of(text, str(shot))))
    unknown: list[str] = []
    for name, arg in flat:
        if name in SELECTOR_CMDS or name == "scrollUntilVisible" or name == "extendedWaitUntil":
            sel = arg
            if name == "scrollUntilVisible" and isinstance(arg, dict):
                sel = arg.get("element")
            if name == "extendedWaitUntil" and isinstance(arg, dict):
                sel = arg.get("visible", arg.get("notVisible"))
            kind = _selector_kind(sel)
            if kind == "id" and known_ids is not None:
                sid = str(sel["id"])
                if sid not in known_ids and sid not in unknown:
                    unknown.append(sid)
                    near = known_ids.closest(sid)
                    issues.append(Issue(9, "error", f"id {sid} is not one of the app's semantics IDs. Use only IDs the app "
                                        "has" + (f" (closest: {', '.join(near)})" if near else "") + "; never make one up. "
                                        "If the element has no ID, the case can't be automated until the app team adds one.",
                                        _line_of(text, sid)))
            if kind == "text":
                shown = sel if isinstance(sel, str) else sel.get("text")
                if name in COPY_CHECKS:
                    issues.append(Issue(3, "warning", f"{name} uses text \"{shown}\"; fine for a copy check, otherwise use id:",
                                        _line_of(text, str(shown))))
                else:
                    issues.append(Issue(3, "error", f"{name} selects by text \"{shown}\"; use id: (add a semantics ID if missing)",
                                        _line_of(text, str(shown))))
        if name in ("wait", "sleep") or (name == "evalScript" and "setTimeout" in str(arg)):
            issues.append(Issue(4, "error", f"Fixed wait ({name}); use extendedWaitUntil with a timeout", _line_of(text, name)))
        if name == "extendedWaitUntil" and not (isinstance(arg, dict) and arg.get("timeout")):
            issues.append(Issue(4, "error", "extendedWaitUntil needs a timeout", _line_of(text, "extendedWaitUntil")))
        if name == "inputText" and isinstance(arg, dict) and set(arg) - {"text", "label"}:
            extra = ", ".join(sorted(set(arg) - {"text", "label"}))
            issues.append(Issue(3, "error", f"inputText has no {extra}: it types into the field that has focus, so this types "
                                "nothing. Tap the field first (- tapOn: id: ...), then - inputText: \"...\"",
                                _line_of(text, "inputText")))
        if name == "inputText" and sends:
            v = str(arg.get("text", "") if isinstance(arg, dict) else arg)
            if "${" not in v and re.fullmatch(r"\+?\d{10,13}", v.strip()):
                issues.append(Issue(8, "error", f"This flow sends a real message, so it must not type a fixed number ({v}): "
                                    "use test data: ${R_NEW_PHONE} for a number that must be new, ${R_PHONE} for an existing one", _line_of(text, v)))
        if name == "inputText" and str(arg.get("text", "") if isinstance(arg, dict) else arg) == "":
            issues.append(Issue(3, "error", "inputText \"\" types nothing (it doesn't clear the field): use - eraseText to clear it",
                                _line_of(text, "inputText")))
        if name == "inputText" and isinstance(arg, (str, int)):
            v = str(arg)
            if "${" not in v and (EMAIL.search(v) or re.fullmatch(r"\d{4,8}", v)):
                issues.append(Issue(7, "error", f"inputText \"{v}\" looks like an account or OTP; use ${{LOGIN_EMAIL}} / ${{LOGIN_OTP}} "
                                    "or the login subflow", _line_of(text, v)))
    if EMAIL.search(text):
        issues.append(Issue(7, "error", "An email address is written in the flow; accounts come from env (LOGIN_EMAIL)",
                            _line_of(text, EMAIL.search(text).group(0))))

    if not subflow:
        last = [n for n, _ in ((next(iter(c.items())) if isinstance(c, dict) and c else (c, None)) for c in body)
                if n != "takeScreenshot"]
        if not last or last[-1] not in ASSERTS:
            issues.append(Issue(5, "error", "The flow must end with an assertion on the end state (assertVisible, "
                                "assertNotVisible, assertTrue or extendedWaitUntil); a takeScreenshot after it is fine"))

    if re.search(r"_(ios|android|web)\.ya?ml$", file_name):
        issues.append(Issue(6, "error", "Don't copy a flow per platform; use runFlow with when: platform: inside one flow"))

    if not subflow:
        taps_send = any(name in ("tapOn", "longPressOn", "doubleTapOn") and isinstance(arg, dict)
                        and SEND_ID.search(str(arg.get("id", ""))) for name, arg in flat)
        if taps_send and not (SEND_TAGS & set(tags)):
            issues.append(Issue(8, "error", "This flow taps a send control: add the sends-message (or can-send) tag",
                                _line_of(text, "tags")))
    return issues


def check_syntax(path: Path, maestro: str | None) -> Issue | None:
    """Maestro's own parser, which knows every command name and argument."""
    if not maestro:
        return None
    try:
        r = subprocess.run([maestro, "check-syntax", str(path)], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode == 0:
        return None
    msg = (r.stdout + r.stderr).strip().splitlines()
    detail = next((l for l in msg if l.strip()), "check-syntax failed")
    m = re.search(r":(\d+):\d+", detail)
    return Issue(0, "error", f"maestro check-syntax: {detail.replace('/syntax-checker', path.name)}",
                 int(m.group(1)) if m else None)


def _body(text: str) -> list:
    try:
        body = yaml.safe_load(_split(text)[1]) or []
    except yaml.YAMLError:
        return []
    return body if isinstance(body, list) else []


def _relaunches(name: str, arg) -> bool:
    """launchApp restarts the app unless stopApp: false (and clearState isn't set); the others always do."""
    if name != "launchApp":
        return name in RELAUNCH
    return not (isinstance(arg, dict) and arg.get("stopApp") is False and not arg.get("clearState"))


def relaunch_issues(path: Path, text: str, tags: list[str]) -> list[Issue]:
    """Rule 10 for a case flow: it starts with the group's start subflow, and nothing it always runs restarts the app.
    Commands inside a runFlow with `when:` are conditional and may relaunch (that's how start.yaml recovers)."""
    if FRESH_TAG in tags:
        return []
    body = _body(text)
    first = body[0] if body else None
    target = first.get("runFlow") if isinstance(first, dict) else None
    target = target.get("file") if isinstance(target, dict) else target
    if not (isinstance(target, str) and Path(target).name == START):
        return [Issue(10, "error", "Start the flow with its group's start subflow (- runFlow: subflows/start.yaml), so the "
                      "app keeps running between cases; tag the case fresh-app only if it needs a fresh start")]
    found: list[str] = []

    def walk(cmds, where: Path, seen: set[Path]) -> None:
        for c in cmds:
            if isinstance(c, str):
                c = {c: None}
            if not isinstance(c, dict):
                continue
            for name, arg in c.items():
                if _relaunches(name, arg) and where != path.parent / "subflows" / START:
                    found.append(f"{name} in {os.path.relpath(where, path.parent) if where != path else 'the flow'}")
                if name == "runFlow" and not (isinstance(arg, dict) and arg.get("when")):
                    if isinstance(arg, dict) and isinstance(arg.get("commands"), list):
                        walk(arg["commands"], where, seen)
                    file = arg if isinstance(arg, str) else arg.get("file") if isinstance(arg, dict) else None
                    if file and "${" not in str(file):
                        q = ((where.parent if where.suffix else where) / str(file)).resolve()
                        if q.is_file() and q not in seen and q.name != START:
                            walk(_body(q.read_text(errors="replace")), q, seen | {q})
                elif name in ("retry", "repeat") and isinstance(arg, dict) and isinstance(arg.get("commands"), list):
                    walk(arg["commands"], where, seen)

    walk(body[1:], path, {path.resolve()})
    if found:
        return [Issue(10, "error", f"This restarts the app ({'; '.join(found[:3])}): every case would relaunch it. Leave "
                      "getting to the start screen to subflows/start.yaml, or tag the case fresh-app if it needs a fresh start")]
    return []


def start_issues(text: str) -> list[Issue]:
    """Rule 10 for a group's start subflow: it keeps the running app and relaunches only inside a `when:`."""
    body = _body(text)
    first = body[0] if body else None
    name, arg = (next(iter(first.items())) if isinstance(first, dict) and first else (first, None))
    if name != "launchApp" or _relaunches(name, arg):
        return [Issue(10, "error", "A start subflow begins with `- launchApp: {stopApp: false}` (keep the running app), then "
                      "relaunches only inside `- runFlow: {when: {notVisible: <entry screen id>}, commands: [...]}`")]
    for c in body[1:]:
        if isinstance(c, dict):
            for n, a in c.items():
                if _relaunches(n, a):
                    return [Issue(10, "error", f"{n} outside a `when:` restarts the app every time; put it inside a "
                                  "runFlow with `when: notVisible:` the entry screen")]
    return []


def selector_ids(text: str) -> list[str]:
    """The semantics IDs a flow selects or checks (id: selectors), in order, once each."""
    _, body_txt = _split(text)
    try:
        body = yaml.safe_load(body_txt) if body_txt.strip() else []
    except yaml.YAMLError:
        return []
    flat: list[tuple[str, object]] = []
    _walk(body if isinstance(body, list) else [], flat)
    out: list[str] = []
    for name, arg in flat:
        sel = arg
        if name == "scrollUntilVisible" and isinstance(arg, dict):
            sel = arg.get("element")
        elif name == "extendedWaitUntil" and isinstance(arg, dict):
            sel = arg.get("visible", arg.get("notVisible"))
        elif name not in SELECTOR_CMDS:
            continue
        if _selector_kind(sel) == "id" and str(sel["id"]) not in out:
            out.append(str(sel["id"]))
    return out


def _runflow_targets(text: str) -> list[str]:
    _, body_txt = _split(text)
    try:
        body = yaml.safe_load(body_txt) if body_txt.strip() else []
    except yaml.YAMLError:
        return []
    flat: list[tuple[str, object]] = []
    _walk(body if isinstance(body, list) else [], flat)
    out = []
    for name, arg in flat:
        target = arg if isinstance(arg, str) else arg.get("file") if isinstance(arg, dict) else None
        if name == "runFlow" and target and "${" not in str(target):
            out.append(str(target))
    return out


def subflow_issues(path: Path, text: str | None = None, known_ids=None) -> list[Issue]:
    """runFlow files, followed down. Each must exist (paths are relative to the calling file's folder), none may
    lead back to a file already on the way (Maestro only says "Parsing Failed" when it runs), and the subflows in
    this feature's folder, which Test Pilot writes, must pass the subflow rules."""
    text = path.read_text(errors="replace") if text is None else text
    folder = path.parent
    own = folder.parent if folder.name == "subflows" else folder
    issues: list[Issue] = []
    seen: set[Path] = set()

    def rel(p: Path) -> str:
        return os.path.relpath(p, folder)

    def visit(p: Path, src: str, chain: list[Path]) -> None:
        for target in _runflow_targets(src):
            q = (p.parent / target).resolve()
            if not q.is_file():
                if p == path:
                    near = sorted((os.path.relpath(x, folder) for x in folder.parent.glob(f"**/{Path(target).name}")),
                                  key=lambda r: (r.count(os.sep), r))  # the nearest first
                    issues.append(Issue(0, "error", f"runFlow file {target} does not exist (paths are relative to this "
                                        "flow's folder)" + (f"; did you mean {near[0]}?" if near else ""), _line_of(text, target)))
                else:
                    issues.append(Issue(0, "error", f"Subflow {rel(p)} runs {target}, which does not exist (paths are "
                                        "relative to the subflow's folder)"))
                continue
            if q in chain:
                loop = " -> ".join(rel(x) for x in chain[chain.index(q):] + [q])
                issues.append(Issue(0, "error", f"runFlow loop: {loop}. Maestro can't run a flow that ends up running "
                                    "itself; make one of them do the steps instead of calling the other"))
                continue
            if q in seen:
                continue
            seen.add(q)
            sub = q.read_text(errors="replace")
            if own in q.parents:
                for e in errors(lint_text(sub, file_name=q.name, subflow=True, known_ids=known_ids)) + (
                        start_issues(sub) if q.name == START else []):
                    issues.append(Issue(e.rule, "error", f"Subflow {rel(q)}: {e.message}"))
            visit(q, sub, chain + [q])

    visit(path, text, [path.resolve()])
    return issues


def coverage_issues(text: str, case_steps: list[str]) -> list[Issue]:
    """Rule 11: every step of the test case is carried out by the flow. Each case step needs commands under its
    `# Step N: ...` comment (a runFlow counts), or a `# Step N: not automated: <why>` saying why Maestro can't do it."""
    from app.maestro import casemap, readable

    steps = [s for s in case_steps if str(s).strip()]
    if not steps:
        return []
    r = readable.read(text)
    if r["error"]:
        return []  # rule 0 reports it
    m = casemap.link(steps, r["steps"])
    if m["by"] != "comments":
        return [Issue(11, "error", f"Mark each of the case's {len(steps)} steps with a `# Step N: <the step's words>` comment "
                                   "above the commands that carry it out, so every step can be checked")]
    out = []
    for c in m["cases"]:
        words = " ".join(str(steps[c["n"] - 1]).split())[:90]
        if c["note"]:
            out.append(Issue(11, "warning", f"Case step {c['n']} is not automated: {c['note'][:160]}"))
        elif not c["lines"]:
            out.append(Issue(11, "error", f"Case step {c['n']} (\"{words}\") has no commands. Add them under "
                                          f"`# Step {c['n']}: ...`, or if Maestro truly can't do it write "
                                          f"`# Step {c['n']}: not automated: <why>`"))
    return out


def lint_file(path: Path, *, maestro: str | None = None, groups: bool = True, case_steps: list[str] | None = None,
              **kw) -> list[Issue]:
    """groups: apply rule 10 (flows in a group folder with a start subflow). case_steps: apply rule 11 (every step
    of the test case is in the flow)."""
    text = path.read_text(errors="replace")
    issues = lint_text(text, file_name=path.name, **kw) + subflow_issues(path, text, kw.get("known_ids"))
    if case_steps and not kw.get("subflow") and not any(i.level == "error" and i.rule == 0 for i in issues):
        issues += coverage_issues(text, case_steps)
    if groups and not any(i.rule == 0 for i in issues):
        if kw.get("subflow"):
            if path.name == START:
                issues += start_issues(text)
        else:
            head = yaml.safe_load(_split(text)[0] or "{}") or {}
            tags = [str(t) for t in head.get("tags") or []] if isinstance(head, dict) else []
            issues += relaunch_issues(path, text, tags)
    if not any(i.level == "error" and i.rule == 0 for i in issues):
        syntax = check_syntax(path, maestro)
        if syntax:
            issues.insert(0, syntax)
    return issues


def errors(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.level == "error"]


def format_issues(issues: list[Issue]) -> str:
    return "\n".join(f"- {i.level} (rule {i.rule}){f' line {i.line}' if i.line else ''}: {i.message}" for i in issues) or "no issues"
