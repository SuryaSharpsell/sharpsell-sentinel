"""Which flow steps carry out which test-case step.

A flow written with `# Step N: ...` comments (step 6 asks for them) maps itself: each command belongs to the
last such comment above it. Older flows get a guess: an in-order alignment that scores a case step against a
flow command by shared semantics IDs, the kind of action (tap, type, check, wait, screenshot) and shared words
(the ID's parts and its element name). A case step no command matches is reported as not in the flow.
"""
from __future__ import annotations

import re

MARK = re.compile(r"^\s*(?:case\s+)?step\s+(\d+)\s*(?:[:.)\-–]\s*(.*))?$", re.I)
SKIPPED = re.compile(r"\b(not automated|can'?t automate|cannot automate|skip(?:ped|s)?)\b", re.I)

STOP = {"the", "a", "an", "is", "are", "be", "to", "of", "and", "or", "for", "on", "in", "it", "its", "with", "id",
        "that", "this", "from", "into", "at", "by", "as", "until", "r", "s", "yaml", "subflows", "flow", "steps",
        "up", "go", "away", "appear", "shown", "visible", "check", "verify", "tap", "type", "wait", "see", "not"}

# Case-step verbs, most specific first. A step may have several ("Send ... and check ...").
CASE_VERBS = [
    ("shot", r"screenshot|\bshot\b|capture"),
    ("not_see", r"\bnot_see\b|\bnot\b.{0,25}\b(visible|shown|displayed|appear|present)|\bno\b.{0,40}\b(visible|shown|displayed)|"
                r"\bhidden\b|disappear|\bis gone\b|\bgoes away\b|\babsent\b"),
    ("type", r"\btype\b|\benter\b|\binput\b|\bfill\b|\bedit\b"),
    ("wait", r"\bwait\b|\buntil\b|\bloads?\b"),
    ("tap", r"\btap\b|\bclick\b|\bpress\b|\bselect\b|\bchoose\b|\badd\b|\bpick\b|\bsearch\b|\btoggle\b|\bsend\b|\bsubmit\b|\bcontinue\b"),
    ("see", r"\bsee\b|\bverify\b|\bcheck\b|\bvisible\b|\bshown\b|\bdisplayed\b|\bappears?\b|\bprefilled\b|"
            r"\bremains?\b|\bupdated\b|\bconfirm\b|\bopens?\b"),
    ("open", r"\brun\b|\bopen\b|\blaunch\b|\bnavigate\b|\bgo to\b|\bdeeplink\b|\bstart\b"),
    ("setup", r"\bset\b|\bdelete\b|\bcreate\b|\bseed\b|\bconfigure\b|\breset\b|\bclear\b"),
]


def _norm(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _words(text: str) -> set[str]:
    return {_norm(w) for w in re.findall(r"[a-z0-9]+", text.lower().replace("_", " ")) if w not in STOP and len(w) > 1}


def case_features(step: str) -> dict:
    s = step.lower()
    verbs = {v for v, rx in CASE_VERBS if re.search(rx, s)}
    if re.match(r"\s*run\s*\[", s):  # RUN [subflow]: a bundle of steps, any kind
        verbs |= {"open", "tap", "type", "wait", "see"}
    ids = set(re.findall(r"id:\s*([a-z0-9_]+)", s))
    return {"verbs": verbs, "ids": ids, "texts": _quoted(step),
            "words": _words(re.sub(r"id:\s*[a-z0-9_]+", " ", s)) | set().union(set(), *map(_words, ids))}


def _quoted(text: str) -> set[str]:
    """Literal values a step types or checks: "9", '${EDIT}'."""
    return {a or b for a, b in re.findall(r'"([^"]+)"|\'([^\']+)\'', text)}


def _flow_verbs(st: dict) -> set[str]:
    c, t = st["cmd"], st["text"]
    if c in ("tapOn", "doubleTapOn", "longPressOn", "back", "pressKey", "hideKeyboard"):
        return {"tap"}
    if c in ("inputText", "eraseText", "pasteText", "copyTextFrom") or c.startswith("inputRandom"):
        return {"type"}
    if c == "assertVisible":
        return {"see"}
    if c == "assertNotVisible":
        return {"not_see"}
    if c == "extendedWaitUntil":
        return {"wait", "not_see"} if "go away" in t else {"wait", "see"}
    if c == "waitForAnimationToEnd":
        return {"wait"}
    if c in ("assertTrue", "assertWithAI"):
        return {"see"}
    if c in ("takeScreenshot", "startRecording", "stopRecording"):
        return {"shot"}
    if c in ("runFlow", "launchApp", "openLink", "retry"):
        return {"open"}
    if c in ("scroll", "scrollUntilVisible", "swipe"):
        return {"tap", "see"}
    if c in ("evalScript", "runScript", "clearState", "clearKeychain", "stopApp", "killApp"):
        return {"setup"}
    return set()


_SPLIT = re.compile(r"(?=\b(?:case\s+)?step\s+\d+\s*[:.)\-–])", re.I)


def _marks(note: str) -> list[tuple[int, str]]:
    """The `Step N: ...` marks in a note (consecutive comment lines arrive joined into one note)."""
    out = []
    for part in _SPLIT.split(note):
        m = MARK.match(part.strip())
        if m:
            out.append((int(m.group(1)), (m.group(2) or "").strip()))
    return out


def units(steps: list[dict]) -> list[dict]:
    """The flow's commands in order, flattened: a command with a body counts through its body's commands
    (notes included, so `# Step N` comments inside bodies still apply)."""
    out = []
    for s in steps:
        if s["children"]:
            out.append({**s, "container": True})
            out += units(s["children"])
        else:
            out.append(s)
    return out


def link(case_steps: list[str], steps: list[dict], labels: dict[str, str] | None = None,
         subflow_words=None) -> dict:
    """{"by": "comments"|"guess"|None, "flow": {line: case step no.}, "cases": [{n, lines, skipped_note}]}.
    `subflow_words(path)` returns extra words for a runFlow target (what the subflow does)."""
    labels = labels or {}
    us = units(steps)
    n = len(case_steps)
    cases = [{"n": i + 1, "lines": [], "note": None} for i in range(n)]
    flow: dict[int, int] = {}
    if not n or not us:
        return {"by": None, "flow": flow, "helps": {}, "cases": cases}

    # 1. The flow says which case step each command is for.
    if any(_marks(u["text"]) for u in us if u["cmd"] == "#"):
        # Consecutive `# Step N` comments (no command between) share the commands under them: "# Step 6: see the
        # checkbox" / "# Step 7: see Continue enabled" above one block that checks both.
        cur: list[int] = []
        fresh = False  # the last thing seen was a comment, so another mark joins the current steps
        for u in us:
            if u["cmd"] == "#":
                for k, rest in _marks(u["text"]):
                    if not 1 <= k <= n:
                        continue
                    if SKIPPED.search(rest):
                        cases[k - 1]["note"] = re.sub(r"^\s*not automated\s*[:\-–]\s*", "", rest, flags=re.I)
                        cur = [x for x in cur if x != k] if fresh else []
                    else:
                        cur = (cur if fresh else []) + ([k] if k not in cur or not fresh else [])
                    fresh = True
                continue
            fresh = False
            if cur and not u.get("container"):
                flow[u["line"]] = cur[0]
                for k in cur:
                    cases[k - 1]["lines"].append(u["line"])
                    if len(cur) > 1:
                        cases[k - 1]["shared"] = True
                        cases[k - 1].setdefault("said", []).append(f'{u["text"]} {u.get("file") or ""}')
        # A step sharing a block with others counts only if the block touches what the step names (its ID or
        # quoted text); else an empty `# Step 2` right above `# Step 3` would borrow step 3's commands.
        for c in cases:
            if c.pop("shared", False):
                said = " ".join(c.pop("said", []))
                f = case_features(case_steps[c["n"] - 1])
                step = case_steps[c["n"] - 1]
                names = f["ids"] | f["texts"] | set(re.findall(r"\brun\s*\[\s*([\w\-]+)", step, re.I)) \
                    | set(re.findall(r"\$\{\s*([A-Z][A-Z0-9_]*)", step))
                if names and not any(x in said for x in names):
                    c["lines"] = []
        return {"by": "comments", "flow": flow, "helps": {}, "cases": cases}

    # 2. A guess.
    cmds = [u for u in us if u["cmd"] != "#" and not (u.get("container") and u["cmd"] != "runFlow")]
    feats = []
    for u in cmds:
        ids = set(re.findall(r"\[\[([^\]]+)\]\]", u["text"]))
        words = _words(re.sub(r"\[\[[^\]]+\]\]", " ", u["text"])) | set().union(set(), *(_words(i) for i in ids))
        words |= set().union(set(), *(_words(labels.get(i, "").split("·")[0]) for i in ids))
        if u.get("file"):
            words |= _words(u["file"].rsplit("/", 1)[-1].rsplit(".", 1)[0])
            if subflow_words:
                words |= subflow_words(u["file"])
        feats.append({"verbs": _flow_verbs(u), "ids": ids, "words": words, "texts": _quoted(u["text"])})
    # Words on most commands (the feature's prefix: commwiz, share...) say nothing.
    common = {w for w in set().union(*(f["words"] for f in feats)) if sum(w in f["words"] for f in feats) > max(2, len(feats) * 0.6)}
    all_ids = [i.split("_") for f in feats for i in f["ids"]]
    if all_ids:  # the IDs' shared prefix (commwiz_share_...) too
        k = 0
        while all(len(i) > k + 1 and i[k] == all_ids[0][k] for i in all_ids):
            k += 1
        common |= {_norm(w) for w in all_ids[0][:k]}
    cf = [case_features(c) for c in case_steps]
    df: dict[str, int] = {}
    for c in cf:
        for w in c["words"]:
            df[w] = df.get(w, 0) + 1
    fdf: dict[str, int] = {}
    for f in feats:
        for w in f["words"]:
            fdf[w] = fdf.get(w, 0) + 1

    def score(j: int, i: int) -> int:
        c, f = cf[j], feats[i]
        same_ids = len(c["ids"] & f["ids"])
        shared = (c["words"] & f["words"]) - common
        # A word only this case step and one or two commands use says more than one they all share.
        overlap = sum(3 if df.get(w, 0) == 1 and fdf.get(w, 0) <= 2 else 1 for w in shared)
        verb = bool(c["verbs"] & f["verbs"])
        same_text = bool(c["texts"] & f["texts"])
        if same_text and verb:
            return 20 + overlap
        if same_ids:
            return 20 * same_ids + (4 if verb else 0) + overlap
        if overlap and verb:
            return 6 + 2 * overlap
        if verb and (c["verbs"] & f["verbs"]) <= {"shot", "open"}:
            return 5
        if len(shared) >= 2:
            return 3
        return 0

    m = len(cmds)
    # F[i][j]: best total over the first i commands, every matched one tied to a case step <= j (in order).
    F = [[0] * (n + 1) for _ in range(m + 1)]
    back: dict[tuple[int, int], tuple[str, int]] = {}
    for i in range(m):
        for j in range(1, n + 1):
            best, how = F[i + 1][j - 1], ("left", 0)
            if F[i][j] > best:
                best, how = F[i][j], ("skip", 0)
            s = score(j - 1, i)
            if s and F[i][j] + s > best:
                best, how = F[i][j] + s, ("take", s)
            F[i + 1][j], back[(i + 1, j)] = best, how
    i, j = m, n
    while i > 0 and j > 0:
        how = back[(i, j)][0]
        if how == "left":
            j -= 1
        else:
            if how == "take":
                flow[cmds[i - 1]["line"]] = j
            i -= 1
    # A command nothing matched helps the case step before it (filling a form between "Add recipient" and the
    # next check), or the first one if it comes before any.
    helps: dict[int, int] = {}
    cur = None
    for u in cmds:
        if u["line"] in flow:
            cur = flow[u["line"]]
        elif cur:
            helps[u["line"]] = cur
    first = min(flow.values(), default=None)
    for u in cmds:
        if u["line"] in flow:
            break
        if first:
            helps[u["line"]] = first
    for line, k in sorted(flow.items()):
        cases[k - 1]["lines"].append(line)
    return {"by": "guess", "flow": flow, "helps": helps, "cases": cases}
