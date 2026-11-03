"""Semantics IDs in the app code, for step 5. Read-only: the app repo is only searched, never changed.

Two sources, as the CommWiz share flow uses them:
- IDs files: `abstract final class XSemanticsIds { static const String _p = 'commwiz_share'; ... }` with
  constants (`static const String close = '${_p}_close';`) and functions for repeated rows
  (`static String recentRecipient(int index) => '${_p}_recent_recipient_$index';`, a pattern here).
  A function over an enum (`step(CommwizShareStep step) => '${_p}_step_${_snake(step.name)}'`) is expanded
  to one ID per enum value, read from the enum in the app code, so a made-up step name counts as missing.
- Literal `Semantics(identifier: 'some_id', ...)` in widgets.
Flutter reports the identifier as resource-id (Android) / accessibilityIdentifier (iOS), so Maestro's `id:`
selects it. A constant no widget uses is still invisible to Maestro, so usage is checked too.
"""
from __future__ import annotations

import difflib
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

IDS_FILE_GLOBS = ("*semantics_ids*.dart", "*SemanticsIds*.dart")


@dataclass
class SemanticsId:
    id: str  # the ID string; patterns hold {name} for the variable part
    constant: str  # Dart reference, e.g. CommwizShareSemanticsIds.close, or "" for a literal
    file: str  # repo-relative
    line: int
    pattern: bool = False
    used: bool = False
    doc: str = ""
    enum_type: str = ""  # function over an enum: its type, expanded by scan()
    snake: bool = False  # the enum value goes through _snake (camelCase -> snake_case)

    def matches(self, value: str) -> bool:
        if not self.pattern:
            return value == self.id
        rx = "^" + re.sub(r"\\\{[a-zA-Z_]+\\\}", r"[A-Za-z0-9_]+", re.escape(self.id)) + "$"
        return re.match(rx, value) is not None


@dataclass
class IdsFile:
    path: str  # repo-relative
    class_name: str
    prefix: str  # value of the _p const, or ""
    prefix_const: str  # name of the prefix const, e.g. _p
    ids: list[SemanticsId] = field(default_factory=list)


def _git_files(repo: Path, folder: str, globs: tuple[str, ...]) -> list[str]:
    base = folder.strip("/")
    specs = [f"{base}/{g}" if base else g for g in globs]  # git pathspec: * also matches "/", so any depth
    try:
        out = subprocess.run(["git", "-C", str(repo), "ls-files", "--", *specs], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return sorted({l for l in out.stdout.splitlines() if l})


def _resolve(expr: str, consts: dict[str, str]) -> tuple[str, bool]:
    """A Dart string body with ${_p} / $_p / ${other} interpolations -> (value, has variable parts)."""
    variable = False

    def sub(m: re.Match) -> str:
        nonlocal variable
        name = m.group(1) or m.group(2)
        if name in consts:
            return consts[name]
        variable = True
        inner = re.sub(r"[^A-Za-z0-9_]", "", name.split("(")[-1].split(".")[0]) or "value"
        return "{" + inner + "}"

    value = re.sub(r"\$\{([^}]+)\}|\$([A-Za-z_][A-Za-z0-9_]*)", sub, expr)
    return value, variable


def parse_ids_file(text: str, rel: str) -> IdsFile | None:
    m = re.search(r"class\s+(\w+)\s*\{", text)
    if not m:
        return None
    consts: dict[str, str] = {}
    prefix_const, prefix = "", ""
    for pm in re.finditer(r"static\s+const\s+String\s+(_\w+)\s*=\s*'([^']*)'\s*;", text):
        consts[pm.group(1)] = pm.group(2)
        if not prefix_const:
            prefix_const, prefix = pm.group(1), pm.group(2)
    f = IdsFile(rel, m.group(1), prefix, prefix_const)
    lines = text.splitlines()
    doc: list[str] = []
    for i, line in enumerate(lines, start=1):
        s = line.strip()
        if s.startswith("///"):
            doc.append(s[3:].strip())
            continue
        cm = re.match(r"static\s+const\s+String\s+([a-zA-Z]\w*)\s*=\s*'([^']*)'\s*;", s)
        fm = re.match(r"static\s+String\s+([a-zA-Z]\w*)\s*\([^)]*\)\s*=>\s*'([^']*)'\s*;", s)
        if cm or fm:
            name, body = (cm or fm).group(1), (cm or fm).group(2)
            value, variable = _resolve(body, consts)
            sid = SemanticsId(value, f"{f.class_name}.{name}", rel, i, pattern=variable or bool(fm), doc=" ".join(doc)[:200])
            if fm:
                param = re.search(r"\(\s*([A-Z]\w*)\s+(\w+)\s*\)", s)
                if param and param.group(1) not in ("String", "int", "double", "num", "Object"):
                    sid.enum_type = param.group(1)
                    sid.snake = bool(re.search(rf"_snake\(\s*{param.group(2)}\.name\s*\)", body))
            f.ids.append(sid)
        if s and not s.startswith("///"):
            doc = []
    return f


def scan(repo: Path, folder: str = "") -> tuple[list[IdsFile], list[SemanticsId]]:
    """IDs files and every ID found under `folder` (repo-relative; "" = whole repo), with usage marked."""
    files: list[IdsFile] = []
    for rel in _git_files(repo, folder, IDS_FILE_GLOBS):
        try:
            parsed = parse_ids_file((repo / rel).read_text(errors="replace"), rel)
        except OSError:
            continue
        if parsed and parsed.ids:
            files.append(parsed)
    ids = _expand_enums(repo, [i for f in files for i in f.ids])
    code_folder = folder or (str(Path(files[0].path).parents[1]) if files else "")
    dart = [d for d in _git_files(repo, code_folder, ("*.dart",)) if d not in {f.path for f in files}]
    sources = {}
    for rel in dart:
        try:
            sources[rel] = (repo / rel).read_text(errors="replace")
        except OSError:
            pass
    for i in ids:
        member = i.constant.split(".", 1)[1].split("(", 1)[0]
        cls = i.constant.split(".", 1)[0]
        i.used = any(re.search(rf"\b{re.escape(cls)}\.{re.escape(member)}\b", t) for t in sources.values())
    for rel, t in sources.items():
        for m in re.finditer(r"Semantics\s*\([^)]*?identifier\s*:\s*'([^'$]+)'", t, re.S):
            line = t.count("\n", 0, m.start()) + 1
            ids.append(SemanticsId(m.group(1), "", rel, line, used=True))
    return files, ids


def enum_values(repo: Path, enum_type: str) -> list[str] | None:
    """Values of `enum <enum_type> { a, b(...), c; ... }` anywhere in the repo's Dart code, or None if not found."""
    try:
        out = subprocess.run(["git", "-C", str(repo), "grep", "-l", "-E", rf"enum[[:space:]]+{enum_type}([^A-Za-z0-9_]|$)", "--", "*.dart"],
                             capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for rel in out.stdout.splitlines():
        try:
            text = (repo / rel).read_text(errors="replace")
        except OSError:
            continue
        m = re.search(rf"enum\s+{enum_type}\b[^{{]*\{{", text)
        if not m:
            continue
        body = re.sub(r"//[^\n]*|/\*.*?\*/", "", text[m.end():], flags=re.S)
        body = re.split(r"[;}]", body, maxsplit=1)[0]
        body = re.sub(r"\([^()]*\)", "", body)  # enhanced enums: value(args)
        body = re.sub(r"@\w+(\.\w+)*", "", body)  # annotations
        names = [v.strip() for v in body.split(",") if re.fullmatch(r"\s*[a-zA-Z_]\w*\s*", v)]
        if names:
            return names
    return None


def _snake(name: str) -> str:
    return re.sub(r"[A-Z]", lambda m: "_" + m.group(0).lower(), name)


def _expand_enums(repo: Path, ids: list[SemanticsId]) -> list[SemanticsId]:
    """Replace each ID function over an enum by one concrete ID per value; keep the pattern if the enum isn't found."""
    out: list[SemanticsId] = []
    for i in ids:
        values = enum_values(repo, i.enum_type) if i.enum_type else None
        if not values:
            out.append(i)
            continue
        slot = re.search(r"\{[a-zA-Z_]+\}", i.id)
        for v in values:
            concrete = i.id[: slot.start()] + (_snake(v) if i.snake else v) + i.id[slot.end():] if slot else i.id
            out.append(SemanticsId(concrete, f"{i.constant}({i.enum_type}.{v})", i.file, i.line, pattern=False,
                                   doc=i.doc))
    return out


def find(ids: list[SemanticsId], value: str) -> SemanticsId | None:
    return next((i for i in ids if not i.pattern and i.id == value), None) or next((i for i in ids if i.matches(value)), None)


def constant_name(semantics_id: str, prefix: str) -> str:
    rest = semantics_id[len(prefix) + 1:] if prefix and semantics_id.startswith(prefix + "_") else semantics_id
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", rest) if p]
    name = (parts[0].lower() + "".join(p.capitalize() for p in parts[1:])) if parts else "element"
    return name if not name[0].isdigit() else f"id{name}"


def _class_end(text: str, class_name: str) -> int:
    """Index of the closing brace of `class_name` (the file may hold more classes or extensions after it)."""
    m = re.search(rf"class\s+{re.escape(class_name)}\b[^{{]*\{{", text)
    if not m:
        return text.rstrip().rfind("}")
    depth, i = 1, m.end()
    in_str: str | None = None
    while i < len(text) and depth:
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == in_str:
                in_str = None
        elif c in "'\"":
            in_str = c
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                break
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if not depth:
                return i
        i += 1
    return text.rstrip().rfind("}")


def proposed_patch(repo: Path, ids_file: IdsFile | None, missing: list[dict], new_file: str | None = None) -> str:
    """A git-style patch adding the missing IDs (each {semantics_id, screen, element, constant}) to the IDs file,
    or creating `new_file` when the feature has none. For review; Test Pilot never applies it."""
    if not missing:
        return ""
    if ids_file:
        old = (repo / ids_file.path).read_text()
        lines = ["", "  // ── Proposed by Test Pilot (needed by generated flows) ──"]
        for m in missing:
            value = (f"${{{ids_file.prefix_const}}}" + m["semantics_id"][len(ids_file.prefix):]
                     if ids_file.prefix and m["semantics_id"].startswith(ids_file.prefix + "_") else m["semantics_id"])
            lines += [f"  /// {m['screen']}: {m['element']}".rstrip(": "), f"  static const String {m['constant']} = '{value}';"]
        close = _class_end(old, ids_file.class_name)
        new = old[:close].rstrip("\n") + "\n" + "\n".join(lines) + "\n" + old[close:]
        rel = ids_file.path
        diff = difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{rel}", f"b/{rel}")
        return f"diff --git a/{rel} b/{rel}\n" + "".join(diff)
    rel = new_file or "lib/semantics_ids.dart"
    body = ["/// Stable [Semantics.identifier] values for UI automation (Maestro). Proposed by Test Pilot.",
            "abstract final class FeatureSemanticsIds {"]
    for m in missing:
        body += [f"  /// {m['screen']}: {m['element']}".rstrip(": "), f"  static const String {m['constant']} = '{m['semantics_id']}';"]
    body.append("}")
    added = "".join(f"+{l}\n" for l in body)
    return (f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n"
            f"@@ -0,0 +1,{len(body)} @@\n{added}")
