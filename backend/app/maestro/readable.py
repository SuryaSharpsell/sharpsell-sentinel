"""A Maestro flow as plain steps a reviewer can read: one row per command, in order, with its YAML line,
the semantics IDs it touches, nested bodies (runFlow commands, retry, repeat) and the YAML's comments as notes.

Each step's `text` marks IDs as [[id]]; the page shows them as chips (green when the app has the ID).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ID_MARK = "[[{}]]"

KIND = {
    "launchApp": "setup", "stopApp": "setup", "killApp": "setup", "clearState": "setup", "clearKeychain": "setup",
    "runFlow": "flow", "retry": "flow", "repeat": "flow",
    "tapOn": "action", "doubleTapOn": "action", "longPressOn": "action", "inputText": "action", "eraseText": "action",
    "inputRandomText": "action", "inputRandomNumber": "action", "inputRandomEmail": "action", "inputRandomPersonName": "action",
    "pasteText": "action", "copyTextFrom": "action", "back": "action", "hideKeyboard": "action", "pressKey": "action",
    "scroll": "action", "scrollUntilVisible": "action", "swipe": "action", "openLink": "action", "setLocation": "action",
    "assertVisible": "check", "assertNotVisible": "check", "assertTrue": "check", "assertWithAI": "check",
    "extendedWaitUntil": "wait", "waitForAnimationToEnd": "wait",
    "takeScreenshot": "evidence", "startRecording": "evidence", "stopRecording": "evidence",
    "evalScript": "script", "runScript": "script",
}


def split(text: str) -> tuple[str, str, int]:
    """(header, body, line number of the body's first line)."""
    m = re.search(r"^---\s*$", text, re.M)
    if not m:
        return "", text, 1
    return text[: m.start()], text[m.end():], text.count("\n", 0, m.end()) + 1


def header(text: str) -> dict:
    head, _, _ = split(text)
    try:
        data = yaml.safe_load(head) if head.strip() else {}
    except yaml.YAMLError:
        data = {}
    data = data if isinstance(data, dict) else {}
    about = [ln.strip()[1:].strip() for ln in head.splitlines() if ln.strip().startswith("#")]
    return {
        "name": str(data.get("name") or ""), "tags": [str(t) for t in data.get("tags") or []],
        "app_id": str(data.get("appId") or ""), "url": str(data.get("url") or ""),
        "env": {str(k): str(v) for k, v in (data.get("env") or {}).items()} if isinstance(data.get("env"), dict) else {},
        "about": " ".join(about),
    }


def _sel(sel) -> str:
    """A selector in words; IDs as [[id]]."""
    if sel is None:
        return "the screen"
    if isinstance(sel, (str, int, float)):
        return f'text "{sel}"'
    if not isinstance(sel, dict):
        return json.dumps(sel)
    parts = []
    if "id" in sel:
        parts.append(ID_MARK.format(sel["id"]))
    if "text" in sel:
        parts.append(f'text "{sel["text"]}"')
    if "point" in sel:
        parts.append(f"the point {sel['point']}")
    if "index" in sel:
        parts.append(f"(match #{int(sel['index']) + 1 if str(sel['index']).isdigit() else sel['index']})")
    for rel, word in (("childOf", "inside"), ("below", "below"), ("above", "above"), ("leftOf", "left of"),
                      ("rightOf", "right of"), ("containsChild", "containing")):
        if rel in sel:
            parts.append(f"{word} {_sel(sel[rel])}")
    for flag in ("enabled", "checked", "selected", "focused"):
        if flag in sel:
            parts.append(f"({'' if sel[flag] else 'not '}{flag})")
    return " ".join(parts) or json.dumps(sel)


def _cond(c) -> str:
    if not isinstance(c, dict):
        return str(c)
    out = []
    if "visible" in c:
        out.append(f"{_sel(c['visible'])} is shown")
    if "notVisible" in c:
        out.append(f"{_sel(c['notVisible'])} is not shown")
    if "platform" in c:
        out.append(f"on {c['platform']}")
    expr = c.get("true", c.get(True))
    if expr is not None:
        e = str(expr).strip()
        e = e[2:-1].strip() if e.startswith("${") and e.endswith("}") else e
        plat = re.fullmatch(r"maestro\.platform\s*(==|!=)\s*'(\w+)'", e)
        out.append(f"{'on' if plat.group(1) == '==' else 'not on'} {plat.group(2)}" if plat else f"{e} is true")
    return " and ".join(out) or json.dumps(c)


def _secs(ms) -> str:
    try:
        return f"{int(ms) / 1000:g}s"
    except (TypeError, ValueError):
        return str(ms)


def describe(cmd: str, arg) -> tuple[str, str | None]:
    """(text, file) for one command; file is a runFlow target, relative to the flow."""
    a = arg if isinstance(arg, dict) else {}
    opt = " (optional)" if a.get("optional") else ""
    file = None
    if cmd == "launchApp":
        bits = []
        if a.get("clearState"):
            bits.append("with its data cleared")
        if a.get("stopApp") is False:
            bits.append("keeping it as it is if it's already open")
        elif a.get("stopApp", True) and isinstance(arg, dict):
            bits.append("restarting it")
        if a.get("permissions"):
            bits.append("permissions " + ", ".join(f"{k}: {v}" for k, v in a["permissions"].items()))
        return "Launch the app" + (" " + ", ".join(bits) if bits else ""), None
    if cmd in ("stopApp", "killApp"):
        return "Close the app", None
    if cmd == "clearState":
        return "Clear the app's data", None
    if cmd == "clearKeychain":
        return "Clear the keychain", None
    if cmd == "runFlow":
        if isinstance(arg, str):
            return "Run the steps in", arg
        file = a.get("file")
        when = f"If {_cond(a['when'])}: " if a.get("when") else ""
        env = f" with {', '.join(f'{k}={v}' for k, v in a['env'].items())}" if isinstance(a.get("env"), dict) else ""
        if file:
            return f"{when}run the steps in", file
        return (f"{when[:-2]}, do these steps{env}" if when else f"Do these steps{env}"), None
    if cmd == "retry":
        return f"Try these steps, up to {a.get('maxRetries', 1)} more time(s) if they fail", a.get("file")
    if cmd == "repeat":
        if "times" in a:
            return f"Repeat {a['times']} times", None
        return f"Repeat while {_cond(a.get('while'))}", None
    if cmd == "tapOn":
        return f"Tap {_sel(arg)}{opt}", None
    if cmd == "doubleTapOn":
        return f"Double-tap {_sel(arg)}{opt}", None
    if cmd == "longPressOn":
        return f"Long-press {_sel(arg)}{opt}", None
    if cmd == "assertVisible":
        return f"Check {_sel(arg)} is shown{opt}", None
    if cmd == "assertNotVisible":
        return f"Check {_sel(arg)} is NOT shown{opt}", None
    if cmd == "assertTrue":
        return f"Check that {arg.get('condition') if isinstance(arg, dict) else arg}", None
    if cmd == "assertWithAI":
        return f"Ask AI to check: {a.get('assertion', arg)}", None
    if cmd == "extendedWaitUntil":
        t = _secs(a.get("timeout", 10000))
        if "visible" in a:
            return f"Wait up to {t} for {_sel(a['visible'])} to appear", None
        if "notVisible" in a:
            return f"Wait up to {t} for {_sel(a['notVisible'])} to go away", None
        return f"Wait up to {t}", None
    if cmd == "waitForAnimationToEnd":
        return "Wait for animations to finish", None
    if cmd == "inputText":
        return f'Type "{arg if not isinstance(arg, dict) else a.get("text")}"', None
    if cmd.startswith("inputRandom"):
        return f"Type a random {cmd[len('inputRandom'):].lower() or 'text'}", None
    if cmd == "eraseText":
        n = arg if isinstance(arg, int) else a.get("charactersToErase")
        return (f"Erase {n} characters" if n else "Erase the text in the field"), None
    if cmd == "pasteText":
        return "Paste the copied text", None
    if cmd == "copyTextFrom":
        return f"Copy the text of {_sel(arg)}", None
    if cmd == "back":
        return "Press Back", None
    if cmd == "hideKeyboard":
        return "Hide the keyboard", None
    if cmd == "pressKey":
        return f"Press the {arg} key", None
    if cmd == "scrollUntilVisible":
        return f"Scroll {str(a.get('direction', 'down')).lower()} until {_sel(a.get('element'))} is shown", None
    if cmd == "scroll":
        return "Scroll down", None
    if cmd == "swipe":
        if a.get("direction"):
            return f"Swipe {str(a['direction']).lower()}" + (f" on {_sel({k: v for k, v in a.items() if k != 'direction'})}" if len(a) > 1 else ""), None
        return f"Swipe from {a.get('start')} to {a.get('end')}", None
    if cmd == "openLink":
        return f"Open the link {arg if isinstance(arg, str) else a.get('link')}", None
    if cmd == "takeScreenshot":
        return f"Take a screenshot ({arg if isinstance(arg, str) else a.get('path', '')})", None
    if cmd == "startRecording":
        return "Start recording the screen", None
    if cmd == "stopRecording":
        return "Stop recording", None
    if cmd == "evalScript":
        return f"Run script {arg}", None
    if cmd == "runScript":
        return "Run the script in", arg if isinstance(arg, str) else a.get("file")
    if cmd == "setLocation":
        return f"Set the location to {a.get('latitude')}, {a.get('longitude')}", None
    return f"{cmd}: {json.dumps(arg, default=str) if arg is not None else ''}".rstrip(": "), None


def _comments(lines: list[str], first: int) -> tuple[list[tuple[int, str]], dict[int, str]]:
    """Whole-line comments [(line, text)] and trailing comments {line: text} in the body."""
    whole, trailing = [], {}
    for i, ln in enumerate(lines):
        n = first + i
        s = ln.strip()
        if s.startswith("#"):
            whole.append((n, s[1:].strip()))
            continue
        m = re.search(r"\s#\s(.*)$", ln)
        if m and ln[: m.start()].count("'") % 2 == 0 and ln[: m.start()].count('"') % 2 == 0:
            trailing[n] = m.group(1).strip()
    return whole, trailing


def _steps(node, first: int, trailing: dict[int, str]) -> list[dict]:
    out = []
    if not isinstance(node, yaml.SequenceNode):
        return out
    for item in node.value:
        line, end = item.start_mark.line + first, item.end_mark.line + first
        if isinstance(item, yaml.ScalarNode):
            cmd, arg_node = item.value, None
        elif isinstance(item, yaml.MappingNode) and item.value:
            key, arg_node = item.value[0]
            cmd = key.value
        else:
            continue
        arg = yaml.safe_load(yaml.serialize(arg_node)) if arg_node is not None else None
        text, file = describe(cmd, arg)
        step = {"line": line, "end": end, "cmd": cmd, "kind": KIND.get(cmd, "other"), "text": text, "file": file,
                "note": trailing.get(line), "children": []}
        if isinstance(arg_node, yaml.MappingNode):
            for k, v in arg_node.value:
                if k.value == "commands":
                    step["children"] = _steps(v, first, trailing)
        out.append(step)
    return out


def _place(steps: list[dict], line: int, text: str) -> None:
    """Puts a comment into the deepest body that holds its line, else beside its neighbours."""
    for s in steps:
        if s["children"] and s["line"] < line <= s["end"]:
            _place(s["children"], line, text)
            return
    steps.append({"line": line, "end": line, "cmd": "#", "kind": "note", "text": text, "file": None, "note": None, "children": []})
    steps.sort(key=lambda s: s["line"])


def ids_in(steps: list[dict]) -> list[str]:
    out: list[str] = []
    for s in steps:
        for m in re.findall(r"\[\[([^\]]+)\]\]", s["text"]):
            if m not in out:
                out.append(m)
        out += [i for i in ids_in(s["children"]) if i not in out]
    return out


def read(text: str) -> dict:
    """{header, steps, error}: the flow as readable steps."""
    _, body, first = split(text)
    whole, trailing = _comments(body.splitlines(), first)
    try:
        node = yaml.compose(body) if body.strip() else None
    except yaml.YAMLError as e:
        return {"header": header(text), "steps": [], "error": f"The YAML doesn't parse: {e}"}
    steps = _steps(node, first, trailing)
    blocks: list[tuple[int, str]] = []  # consecutive comment lines read as one note
    for line, t in whole:
        if blocks and blocks[-1][0] + blocks[-1][1].count("\n") + 1 == line:
            blocks[-1] = (blocks[-1][0], blocks[-1][1] + "\n" + t)
        else:
            blocks.append((line, t))
    for line, t in blocks:
        t = " ".join(x for x in t.split("\n") if x).strip()
        if t:
            _place(steps, line, t)
    return {"header": header(text), "steps": steps, "error": None}


def resolve(flow_rel: str, target: str) -> str:
    """A runFlow target as a suite-relative path."""
    p = (Path(flow_rel).parent / target)
    parts: list[str] = []
    for part in p.parts:
        if part == "..":
            if parts:
                parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts)
