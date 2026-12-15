"""Test data for flows: the values behind ${R_PHONE}, ${SELLER_A}, ${SOURCE_LINK}... per environment (uat, dev).

Kept by Test Pilot in data/testdata/<env>.json (data/ is gitignored; nothing goes into the app repo):
    {"values": {"SELLER_A": "seller.a@...", ...},          # the same for every flow and run
     "lists":  {"R_PHONE": ["9000000101", ...]},            # one unused entry per flow per run, never reused
     "cases":  {"Commwiz_Sanity_02": {"R_PHONE": "9000000050"}},  # one case's own value: wins over both
     "used":   {"R_PHONE": [{"value": "9000000101", "flow": "add-recipient/commwiz_sanity_16.yaml", "run": 186, "at": "..."}]}}

Each run gets its own copy of the suite with every flow's values written into that flow's config `env:` (Maestro's
-e is one value for the whole run, but in a suite run each case needs its own R_PHONE). A variable a flow needs
with no value (and no `|| default` in the flow) is reported as missing, so the flow isn't run typing "undefined".
"""
from __future__ import annotations

import json
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path

import yaml

from app.config import Settings, get_settings

# ${NAME} or ${NAME || 'default'}: names in capitals; one followed by || has a default and is never missing
VAR = re.compile(r"\$\{\s*([A-Z][A-Z0-9_]*)\s*(\|\|)?")
# A value that is made fresh for each flow in each run (recorded under "used" with the flow and run)
GENERATORS = {
    "@random_phone": lambda: "9" + "".join(secrets.choice("0123456789") for _ in range(9)),  # 10 digits, new each run
}
BUILTIN = {"APP_ID", "WEB_URL", "LOGIN_EMAIL", "LOGIN_OTP", "TC_ID"}  # Test Pilot or the runner sets these
RUN_SKIP = shutil.ignore_patterns("reports", ".maestro", "__pycache__", ".DS_Store", "runs")


def path(env: str, settings: Settings | None = None) -> Path:
    safe = re.sub(r"[^a-z0-9_-]+", "-", (env or "default").lower()).strip("-") or "default"
    return (settings or get_settings()).data_dir / "testdata" / f"{safe}.json"


def load(env: str, settings: Settings | None = None) -> dict:
    p = path(env, settings)
    data = json.loads(p.read_text()) if p.exists() else {}
    return {"values": dict(data.get("values") or {}), "lists": {k: list(v) for k, v in (data.get("lists") or {}).items()},
            "cases": {k: dict(v) for k, v in (data.get("cases") or {}).items()},
            "used": {k: list(v) for k, v in (data.get("used") or {}).items()}}


def save(env: str, values: dict, lists: dict, settings: Settings | None = None, cases: dict | None = None) -> dict:
    """Saves the values, lists and (when given) per-case values, keeping what was used. A list entry already used
    is dropped from the list."""
    data = load(env, settings)
    if cases is not None:
        data["cases"] = {str(tc): {str(k): str(v) for k, v in vals.items() if str(v).strip() != ""}
                         for tc, vals in cases.items() if isinstance(vals, dict)}
        data["cases"] = {tc: vals for tc, vals in data["cases"].items() if vals}
    every = {u["value"] for v in data["used"].values() for u in v}  # used anywhere: not new any more
    used = {k: every for k in lists}
    data["values"] = {str(k): str(v) for k, v in values.items() if str(v).strip() != ""}
    data["lists"] = {str(k): [str(x).strip() for x in v if str(x).strip() and str(x).strip() not in used.get(str(k), set())]
                     for k, v in lists.items()}
    _write(env, data, settings)
    return data


def _write(env: str, data: dict, settings: Settings | None = None) -> None:
    p = path(env, settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2))
    p.chmod(0o600)


def _split(text: str) -> tuple[str, str]:
    m = re.search(r"^---\s*$", text, re.M)
    return (text[: m.start()], text[m.start():]) if m else ("", text)


def _own_env(text: str) -> set[str]:
    try:
        head = yaml.safe_load(_split(text)[0]) or {}
    except yaml.YAMLError:
        return set()
    env = head.get("env") if isinstance(head, dict) else None
    return set(env) if isinstance(env, dict) else set()


def needs(root: Path, rel: str, _seen: set[str] | None = None) -> set[str]:
    """Variables this flow (and the subflows it runs) uses without a default, other than the built-in ones."""
    from app.maestro import lint, readable

    seen = _seen if _seen is not None else set()
    if rel in seen or not (root / rel).is_file():
        return set()
    seen.add(rel)
    text = (root / rel).read_text(errors="replace")
    out = {name for name, default in VAR.findall(text) if not default} - BUILTIN - _own_env(text)
    for target in lint._runflow_targets(text):
        out |= needs(root, readable.resolve(rel, target), seen)
    return out


STEP_NOTE = re.compile(r"^\s*#\s*(?:case\s+)?step\s+(\d+)\s*[:.)\-–]?\s*(.*)$", re.I)
TAP_ID = re.compile(r"^\s*(?:-\s*)?(?:tapOn:\s*)?id:\s*[\"']?([A-Za-z0-9_.\-]+)")


def usage(root: Path, rel: str, _seen: set[str] | None = None) -> dict[str, list[str]]:
    """How the flow (and its subflows) uses each variable, in words for a person filling it in: the case step it
    belongs to ("Step 2: Search and pick recipient with phone number ${R_PHONE}"), else what is done with it
    ("typed into commwiz_share_search_field", "checked on screen")."""
    from app.maestro import lint, readable

    seen = _seen if _seen is not None else set()
    out: dict[str, list[str]] = {}
    if rel in seen or not (root / rel).is_file():
        return out
    seen.add(rel)
    text = (root / rel).read_text(errors="replace")

    def add(name: str, why: str) -> None:
        if why and why not in out.setdefault(name, []) and len(out[name]) < 3:
            out[name].append(why)

    step, last_id = "", ""
    for line in text.splitlines():
        m = STEP_NOTE.match(line)
        if m:
            step = f"Step {m.group(1)}: {m.group(2).strip()}".rstrip(": ")
            for name, _ in VAR.findall(line):
                add(name, step)
            continue
        t = TAP_ID.match(line)
        if t:
            last_id = t.group(1)
        for name, default in VAR.findall(line):
            if default or name in BUILTIN:
                continue
            s = line.strip().lstrip("- ")
            if s.startswith("inputText"):
                why = f"typed into {last_id}" if last_id else "typed"
            elif "assert" in s or "visible" in s or s.startswith("text:"):
                why = "checked on screen"
            elif s.startswith("openLink") or s.startswith("link"):
                why = "opened as a link"
            else:
                why = s[:80]
            add(name, f"{step} ({why})" if step and step not in out.get(name, []) else why)
    for target in lint._runflow_targets(text):
        for name, whys in usage(root, readable.resolve(rel, target), seen).items():
            for w in whys:
                add(name, w)
    return out


def tc_id_of(text: str) -> str:
    """The case ID from the flow's name ("Commwiz_Sanity_16: ..."), for ${TC_ID}."""
    m = re.search(r"^name:\s*[\"']?([^:\"'\n]+):", _split(text)[0], re.M)
    return m.group(1).strip() if m else ""


def case_of(root: Path, rel: str) -> str:
    """The case a flow file belongs to: its name's case ID (a web wrapper names its case the same way)."""
    p = root / rel
    return tc_id_of(p.read_text(errors="replace")) if p.is_file() else ""


def plan(env: str, root: Path, files: list[str], settings: Settings | None = None) -> tuple[dict[str, dict], dict[str, list[str]]]:
    """Without using anything up: each file's values, and each file's missing variables. A variable's value is the
    case's own value, else the shared value, else the next unused list entry."""
    data = load(env, settings)
    # a list never hands out a value any earlier run used, under any name or way it was given (a number a case
    # once had as its own value isn't new any more)
    seen = {u["value"] for v in data["used"].values() for u in v}
    left = {k: [x for x in v if x not in seen] for k, v in data["lists"].items()}
    per, missing = {}, {}
    for f in files:
        vals, miss = {}, []
        own = data["cases"].get(case_of(root, f), {})
        for name in sorted(needs(root, f)):
            if name in own:
                vals[name] = own[name]
            elif name in data["values"]:
                vals[name] = data["values"][name]
            elif left.get(name):
                vals[name] = left[name].pop(0)
            else:
                miss.append(name)
        per[f], missing[f] = {k: GENERATORS[v]() if v in GENERATORS else v for k, v in vals.items()}, miss
    return per, missing


def take(env: str, root: Path, files: list[str], run_id: int, settings: Settings | None = None) -> tuple[dict[str, dict], dict[str, list[str]]]:
    """Like plan(), but list entries handed out are used up (recorded with the flow and run)."""
    per, missing = plan(env, root, files, settings)
    data = load(env, settings)
    at = datetime.now(timezone.utc).isoformat()
    changed = False
    for f, vals in per.items():
        own = data["cases"].get(case_of(root, f), {})
        for name, value in vals.items():
            if own.get(name) in GENERATORS or data["values"].get(name) in GENERATORS:  # a made-up value: note it
                data["used"].setdefault(name, []).append({"value": value, "flow": f, "run": run_id, "at": at, "generated": True})
                changed = True
                continue
            if name not in data["lists"] or name in own or name in data["values"]:  # a fixed value: note it was used
                data["used"].setdefault(name, []).append({"value": value, "flow": f, "run": run_id, "at": at, "fixed": True})
                changed = True
                continue
            if value in data["lists"][name]:
                data["lists"][name].remove(value)
                data["used"].setdefault(name, []).append({"value": value, "flow": f, "run": run_id, "at": at})
                changed = True
    if changed:
        _write(env, data, settings)
    return per, missing


def with_env(text: str, values: dict[str, str], tc_id: str = "") -> str:
    """The flow with these values (and TC_ID) in its config `env:`; the rest of the file is left as it is."""
    values = {**({"TC_ID": tc_id} if tc_id else {}), **values}
    if not values:
        return text
    head, body = _split(text)
    try:
        cfg = yaml.safe_load(head) or {}
    except yaml.YAMLError:
        return text
    if not isinstance(cfg, dict):
        return text
    if "env" not in cfg:  # add a block, keeping the header's comments and layout
        block = "env:\n" + "".join(f"  {k}: {json.dumps(str(v))}\n" for k, v in values.items())
        return head.rstrip("\n") + "\n" + block + body
    env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
    cfg["env"] = {**env, **{k: str(v) for k, v in values.items()}}
    comments = "".join(l + "\n" for l in head.splitlines() if l.lstrip().startswith("#"))
    return comments + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True) + body


def run_copy(src: Path, dst: Path, per_file: dict[str, dict]) -> Path:
    """A copy of the suite for one run, each listed flow with its values written in."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=RUN_SKIP)
    for rel, values in per_file.items():
        p = dst / rel
        if p.is_file():
            text = p.read_text(errors="replace")
            tc = tc_id_of(text)
            if not tc and "/web/" in f"/{rel}":  # a web wrapper: its case ID is the flow's it runs
                tc = tc_id_of((src / rel).read_text(errors="replace"))
            p.write_text(with_env(text, values, tc))
            if "/web/" in f"/{rel}":  # the wrapper runs the case's flow: give that flow the same values
                from app.maestro import lint, readable

                for target in lint._runflow_targets(text):
                    inner = readable.resolve(rel, target)
                    q = dst / inner
                    if q.is_file() and "/subflows/" not in f"/{inner}":
                        q.write_text(with_env(q.read_text(errors="replace"), values, tc))
    return dst
