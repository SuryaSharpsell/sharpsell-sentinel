"""Admin settings an app test case needs, set in the admin panel before the app starts and put back afterwards.

A case names them in its preconditions, one per line:

    Admin: set source | SOURCE=lms | ENABLED=on | MODE=locked

Each name is an admin action: a small Maestro flow with parameters in the admin suite's actions/ folder, whose header
says what it does and which values it takes (read_actions). Step 6 copies the lines into the flow file as comments
(sync_lines), so a run knows what its flows need from the files alone, on the Runs tab and the Suite page too.

For a run of an app job with an admin web app URL (runner.RunManager):
1. Runs of the same admin URL wait for each other: its settings belong to the whole company.
2. plan() compares what the flows need with what Test Pilot has set so far, and apply() runs the actions that are
   missing in one headless browser session. A setting this run doesn't need goes back to its normal value.
3. The app is closed, then the flows run. When nobody else is using the URL, what was changed is put back.

Test Pilot never guesses what "back" means: a person saves the normal values once per admin URL, and a setting
without one is not changed. Kept in data/admin_settings/<url>.json:
    {"url": "...", "normal": {"set source | SOURCE=lms": {"ENABLED": "on", "MODE": "open"}},
     "set": {"set source | SOURCE=lms": {"MODE": "locked"}}}     # set by Test Pilot since the last put back
A value is written to "set" as null before it is changed, so a stop in the middle still gets it put back.
"""
from __future__ import annotations

import json
import re
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path

from app.config import STARTER_SUITE, Settings, get_settings

ADMIN_APP = "admin"
# "Admin: set source | SOURCE=lms", also as a list item ("- Admin: ...", "1. Admin: ...")
LINE = re.compile(r"^\s*(?:[-*•]\s*|\d+[.)]\s*)?admin\s*:\s*(.+?)\s*$", re.I)
COMMENT = re.compile(r"^#\s*admin\s*:\s*(.+?)\s*$", re.I)
VALUE = re.compile(r"^[a-z0-9_]{1,60}$")
Needs = dict[str, dict[str, str]]  # setting ("set source | SOURCE=lms") -> {parameter: value}
_file_lock = threading.Lock()


class AdminSetupError(Exception):
    pass


# ---------------------------------------------------------------- actions
@dataclass
class Action:
    name: str  # "set source"
    file: str  # relative to the admin suite: actions/set_source.yaml
    does: str = ""
    warning: str = ""
    keys: list[str] = field(default_factory=list)  # parameters that say which setting (SOURCE)
    key_help: str = ""
    values: dict[str, list[str]] = field(default_factory=dict)  # the other parameters and their allowed values
    never: list[dict[str, str]] = field(default_factory=list)  # combinations the panel doesn't offer

    def setting(self, params: dict[str, str]) -> str:
        return " | ".join([self.name, *(f"{k}={params[k]}" for k in self.keys)])

    def example(self) -> str:
        return " | ".join([f"Admin: {self.name}", *(f"{k}=<{k.lower()}>" for k in self.keys),
                           *(f"{k}={'|'.join(v)}".replace("|", "/") for k, v in self.values.items())])

    def to_dict(self) -> dict:
        return {"name": self.name, "does": self.does, "warning": self.warning, "keys": self.keys,
                "key_help": self.key_help, "values": self.values, "example": self.example()}


def suite(settings: Settings | None = None) -> Path:
    """The admin suite the actions run from: the admin repo's own once it has actions, else Test Pilot's starter."""
    st = settings or get_settings()
    own = st.for_app(ADMIN_APP).maestro_dir if st.is_web_app(ADMIN_APP) else None
    return own if own and (own / "actions").is_dir() else STARTER_SUITE


def _norm_name(s: str) -> str:
    return re.sub(r"[\s_]+", " ", s.strip().lower())


def _norm_value(s: str) -> str:
    """Values are lower case with underscores: "Existing - Only" -> existing_only, "L2" -> l2."""
    return re.sub(r"[^a-z0-9]+", "_", s.strip().strip("\"'").lower()).strip("_")


def read_actions(settings: Settings | None = None) -> dict[str, Action]:
    out: dict[str, Action] = {}
    root = suite(settings)
    for p in sorted((root / "actions").glob("*.yaml")):
        head: dict[str, str] = {}
        for line in p.read_text(errors="replace").splitlines():
            if not line.startswith("#"):
                break
            if m := re.match(r"^#\s*(Action|Does|Key|Values|Never|Warning)\s*:\s*(.+)$", line):
                head.setdefault(m.group(1), m.group(2).strip())
        if not head.get("Action"):
            continue
        key = re.match(r"^([A-Z][A-Z0-9_]*)\s*(.*)$", head.get("Key", ""))
        a = Action(name=_norm_name(head["Action"]), file=p.relative_to(root).as_posix(), does=head.get("Does", ""),
                   warning=head.get("Warning", ""), keys=[key.group(1)] if key else [],
                   key_help=key.group(2).strip(" ()") if key else "",
                   values={k: v.split("|") for k, v in re.findall(r"([A-Z][A-Z0-9_]*)=([a-z0-9_|]+)", head.get("Values", ""))},
                   never=[dict(re.findall(r"([A-Z][A-Z0-9_]*)=([a-z0-9_]+)", head["Never"]))] if head.get("Never") else [])
        out[a.name] = a
    return out


# ---------------------------------------------------------------- the lines in a case and in a flow
def lines_in(preconditions: str) -> list[str]:
    """The case's Admin: lines, without the prefix."""
    return [m.group(1) for line in (preconditions or "").splitlines() if (m := LINE.match(line))]


def parse(lines: list[str], actions: dict[str, Action]) -> tuple[Needs, list[str]]:
    """(settings the lines ask for, problems in plain words)."""
    needs: Needs = {}
    problems: list[str] = []
    for line in lines:
        name, *rest = [p.strip() for p in line.split("|")]
        a = actions.get(_norm_name(name))
        if a is None:
            problems.append(f"“{name}” is not an admin action. Use one of: {', '.join(actions) or 'none'}")
            continue
        params: dict[str, str] = {}
        bad = False
        for part in filter(None, rest):
            k, eq, v = part.partition("=")
            k, v = k.strip().upper(), _norm_value(v)
            allowed = a.values.get(k)
            if not eq or (allowed is None and k not in a.keys):
                problems.append(f"{a.name}: “{part}” is not one of its parameters ({', '.join([*a.keys, *a.values])})")
            elif allowed is not None and v not in allowed:
                problems.append(f"{a.name}: {k} must be {' or '.join(allowed)}, not “{part.partition('=')[2].strip()}”")
            elif not VALUE.match(v):
                problems.append(f"{a.name}: {k} has no value")
            else:
                params[k] = v
                continue
            bad = True
        if missing := [k for k in a.keys if k not in params]:
            problems.append(f"{a.name}: {', '.join(missing)} is missing ({a.key_help})")
            continue
        if bad:
            continue
        asked = {k: v for k, v in params.items() if k not in a.keys}
        if not asked:
            problems.append(f"{a.name}: says what to change but not to what ({', '.join(a.values)})")
            continue
        for combo in a.never:
            if combo.items() <= params.items():
                problems.append(f"{a.name}: {' with '.join(f'{k}={v}' for k, v in combo.items())} can't be set in the panel")
        have = needs.setdefault(a.setting(params), {})
        for k, v in asked.items():
            if have.get(k, v) != v:
                problems.append(f"{a.setting(params)}: asks for both {k}={have[k]} and {k}={v}")
            have[k] = v
    return needs, problems


def problems_in(preconditions: str, actions: dict[str, Action] | None = None) -> list[str]:
    lines = lines_in(preconditions)
    return parse(lines, actions if actions is not None else read_actions())[1] if lines else []


def sync_lines(text: str, lines: list[str]) -> str:
    """The flow with exactly these "# Admin: ..." comments in its header (above ---), after its first comment."""
    src = text.split("\n")
    end = next((i for i, l in enumerate(src) if l.strip() == "---"), None)
    if end is None:
        return text
    head = src[:end]
    if [m.group(1) for l in head if (m := COMMENT.match(l))] == lines:
        return text
    head = [l for l in head if not COMMENT.match(l)]
    at = next((i for i, l in enumerate(head) if not l.startswith("#")), len(head))
    return "\n".join(head[:at] + [f"# Admin: {l}" for l in lines] + head[at:] + src[end:])


def sync_file(path: Path, preconditions: str) -> bool:
    if not path.is_file():
        return False
    old = path.read_text()
    new = sync_lines(old, lines_in(preconditions))
    if new != old:
        path.write_text(new)
    return new != old


def flow_lines(root: Path, rel: str) -> list[str]:
    """A flow file's Admin lines. A web version has none of its own: they are in the flow it runs."""
    from app.maestro import lint, readable

    p = root / rel
    if not p.is_file():
        return []
    text = p.read_text(errors="replace")
    if "/web/" in f"/{rel}":
        inner = next((readable.resolve(rel, t) for t in lint._runflow_targets(text)), None)
        if inner and (root / inner).is_file():
            text = (root / inner).read_text(errors="replace")
    head = text.split("\n---", 1)[0]
    return [m.group(1) for l in head.splitlines() if (m := COMMENT.match(l))]


def flows_needs(root: Path, files: list[str], settings: Settings | None = None) -> tuple[Needs, list[str]]:
    """What these flows need together."""
    lines: list[str] = []
    for f in files:
        lines += [l for l in flow_lines(root, f) if l not in lines]
    return parse(lines, read_actions(settings)) if lines else ({}, [])


def key_of(needs: Needs) -> str:
    return json.dumps(needs, sort_keys=True) if needs else ""


def grouped(root: Path, files: list[str], settings: Settings | None = None) -> list[tuple[Needs, list[str]]]:
    """The files split by the settings they need: those on normal values first, then fewer settings before more,
    so each group changes as little as it can."""
    actions = read_actions(settings)
    groups: dict[str, tuple[Needs, list[str]]] = {}
    for f in files:
        needs, _ = parse(flow_lines(root, f), actions)
        groups.setdefault(key_of(needs), (needs, []))[1].append(f)
    return [groups[k] for k in sorted(groups, key=lambda k: (len(groups[k][0]), k))]


def describe(needs: Needs) -> str:
    return "; ".join(f"{s} | " + " | ".join(f"{k}={v}" for k, v in vals.items()) for s, vals in needs.items())


# ---------------------------------------------------------------- what is normal, and what is set now
def norm_url(url: str) -> str:
    return (url or "").strip().split("#")[0].split("?")[0].rstrip("/")


def _path(url: str, settings: Settings | None = None) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"^https?://", "", norm_url(url).lower())).strip("-")[:100] or "admin"
    return (settings or get_settings()).data_dir / "admin_settings" / f"{slug}.json"


def load(url: str, settings: Settings | None = None) -> dict:
    p = _path(url, settings)
    data = json.loads(p.read_text()) if p.exists() else {}
    return {"url": norm_url(url), "normal": dict(data.get("normal") or {}), "set": dict(data.get("set") or {})}


def _write(url: str, data: dict, settings: Settings | None = None) -> None:
    p = _path(url, settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(p)


def save_normal(url: str, normal: Needs, settings: Settings | None = None) -> dict:
    """Saves the normal values, checked against the actions. An empty value removes it."""
    actions = read_actions(settings)
    clean: Needs = {}
    for setting, vals in normal.items():
        vals = {k: v for k, v in vals.items() if str(v or "").strip()}
        if not vals:
            continue
        needs, problems = parse([setting + "".join(f" | {k}={v}" for k, v in vals.items())], actions)
        if problems:
            raise AdminSetupError(problems[0])
        for s, v in needs.items():
            clean.setdefault(s, {}).update(v)
    with _file_lock:
        data = load(url, settings)
        for setting, vals in changed(data).items():  # its normal value is needed to put it back
            if lost := [k for k in vals if k not in clean.get(setting, {})]:
                raise AdminSetupError(f"{setting}: {', '.join(lost)} is changed right now, so its normal value can't be removed")
        data["normal"] = clean
        _write(url, data, settings)
    return data


def mark(url: str, changes: Needs, unknown: bool = False) -> None:
    """Records values as set or, before changing them, as unknown (null)."""
    with _file_lock:
        data = load(url)
        for setting, vals in changes.items():
            data["set"].setdefault(setting, {}).update({k: None if unknown else v for k, v in vals.items()})
        _write(url, data)


def settled(url: str) -> None:
    """Everything is back at its normal value."""
    with _file_lock:
        data = load(url)
        data["set"] = {}
        _write(url, data)


def changed(data: dict) -> Needs:
    """Settings that are not (or not for sure) at their normal value, with the normal value to go back to."""
    out: Needs = {}
    for setting, vals in data["set"].items():
        normal = data["normal"].get(setting, {})
        if back := {k: normal.get(k, "") for k, v in vals.items() if v is None or v != normal.get(k)}:
            out[setting] = back
    return out


def plan(url: str, needs: Needs) -> Needs:
    """What to apply so the panel has what `needs` asks and everything else Test Pilot changed is normal again. A
    needed value counts as set only when Test Pilot set it: the panel may not be on its normal values. Switching
    something off comes last (the panel wants at least one source on)."""
    data = load(url)
    out: Needs = {}
    for setting, vals in needs.items():
        have = data["set"].get(setting, {})
        if todo := {k: v for k, v in vals.items() if have.get(k) != v}:
            out[setting] = todo
    for setting, vals in changed(data).items():
        for k, v in vals.items():
            if k not in needs.get(setting, {}) and v:
                out.setdefault(setting, {})[k] = v
    return dict(sorted(out.items(), key=lambda kv: "off" in kv[1].values()))


def missing_normal(url: str, needs: Needs, settings: Settings | None = None) -> list[str]:
    normal = load(url, settings)["normal"]
    return [f"{s} ({', '.join(m)})" for s, vals in needs.items() if (m := [k for k in vals if not normal.get(s, {}).get(k)])]


def blocker(url: str | None, needs: Needs, problems: list[str], settings: Settings | None = None) -> str | None:
    """Why these settings can't be set up, or None. Checked before any run."""
    if problems:
        return f"Fix the Admin line in the case's preconditions: {problems[0]}"
    if not needs:
        return None
    st = settings or get_settings()
    if not url:
        return "The case needs admin settings. Add the Admin web app URL on the Flows tab (Admin settings)."
    if missing := missing_normal(url, needs, st):
        return f"Set the normal value of {'; '.join(missing)} on the Flows tab (Admin settings), so it can be put back."
    if st.is_web_app(ADMIN_APP) and (login := st.for_app(ADMIN_APP).missing_login()):
        return f"{' and '.join(login)} not set, so the admin panel can't be opened. Add the admin test account to .env and restart Test Pilot."
    return None


def left_changed(settings: Settings | None = None) -> list[dict]:
    """Admin URLs whose settings Test Pilot changed and has not put back."""
    st = settings or get_settings()
    out = []
    for p in sorted((st.data_dir / "admin_settings").glob("*.json")):
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if back := changed({"set": data.get("set") or {}, "normal": data.get("normal") or {}}):
            out.append({"url": data["url"], "back": back, "text": describe(back)})
    return out


def job_url(job_id: str) -> str | None:
    """The admin panel an app job sets its settings in (its optional Admin web app URL)."""
    from sqlmodel import select

    from app.db import session
    from app.db.models import Input

    with session() as s:
        return next((i.url for i in s.exec(select(Input).where(Input.job_id == job_id, Input.kind == "admin_url"))), None)


def check_files(job_id: str, root: Path, files: list[str], settings: Settings | None = None, url: str | None = None) -> str | None:
    """Why the admin settings of these flows can't be set up, or None."""
    needs, problems = flows_needs(root, files, settings)
    return blocker(url or job_url(job_id), needs, problems, settings) if needs or problems else None


# ---------------------------------------------------------------- the Maestro flow that applies them
SETUP = "setup.yaml"


def build_suite(dst: Path, changes: Needs, url: str, title: str, settings: Settings | None = None) -> Path:
    """A copy of the admin suite with one flow that logs in once and applies every change."""
    from app.maestro.workspace import SKIP, panel_url

    src, actions = suite(settings), read_actions(settings)
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True)
    for item in src.iterdir():
        if item.name in ("actions", "subflows"):
            shutil.copytree(item, dst / item.name, ignore=SKIP)
        elif item.is_file() and item.suffix in (".py", ".yaml"):
            shutil.copy2(item, dst / item.name)
    q = json.dumps  # JSON strings are YAML strings: "on" stays text
    start = panel_url(norm_url(url))  # no trailing slash: the subflows add /<page> to it
    body = [f"# {title}. Written by Test Pilot for this run.", f"url: {q(start)}", f"name: {q(title)}",
            "env:", f"  APP_ID: {q(start)}", "---", "- runFlow: subflows/open_admin.yaml"]
    for setting, vals in changes.items():
        name, *keys = [p.strip() for p in setting.split("|")]
        a = actions.get(name)
        if a is None:
            raise AdminSetupError(f"“{name}” is not an admin action any more")
        env = {**{k: "" for k in a.values}, **dict(k.split("=", 1) for k in keys), **vals}
        body += ["- runFlow:", f"    file: {a.file}", f"    label: {q(describe({setting: vals}))}", "    env:",
                 *(f"      {k}: {q(v)}" for k, v in env.items())]
    (dst / SETUP).write_text("\n".join(body) + "\n")
    return dst


def build_command(exe: str, out: Path, settings: Settings | None = None) -> list[str]:
    st = (settings or get_settings()).for_app(ADMIN_APP)
    cmd = [exe, "test"]
    for name, value in st.flow_env().items():
        cmd += ["-e", f"{name}={value}"]
    cmd += ["--format", "HTML-DETAILED", "--output", str(out / "report.html"), "--debug-output", str(out / "evidence"),
            "--flatten-debug-output", "-p", "web", "--headless"]
    if st.maestro_web_screen_size:
        cmd += ["--screen-size", st.maestro_web_screen_size]
    return cmd + [SETUP]


# ---------------------------------------------------------------- what the AI is told (step 3)
def prompt_note(settings: Settings | None = None) -> str:
    actions = read_actions(settings)
    if not actions:
        return ""
    lines = [f"- {a.example()}\n  {a.does}" + (f" {a.key_help[0].upper()}{a.key_help[1:]}." if a.key_help else "")
             + (f" Never {' '.join(f'{k}={v}' for k, v in a.never[0].items())}." if a.never else "") for a in actions.values()]
    return ("Admin settings. Test Pilot can change these settings in the admin panel BEFORE the app starts, and puts them back "
            "after the test:\n" + "\n".join(lines) +
            "\nWhen a case depends on one of them (a source is locked, a consent level, masked numbers), write one line per "
            "setting in `preconditions`, each on its own line in exactly this form, next to the other preconditions:\n"
            "Admin: set source | SOURCE=lms | ENABLED=on | MODE=locked\n"
            "Rules: use only the actions, parameters and values above, one value each, and only for settings the case depends on. "
            "A case needing only these settings is automatable (don't make it manual because of them); the settings are not test "
            "steps, so don't open the admin panel in `steps`. They can't change in the middle of a test: when a case changes a "
            "setting while the app is open and then checks the app, rewrite it to start with the new setting if that tests the same "
            "thing, otherwise make it `manual_assisted` and say so in `reason`. A case that needs another admin change (not in the "
            "list) keeps it as a plain precondition, without `Admin:`.")
