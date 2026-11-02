"""Live steps from Maestro's own log.

When its output is piped, `maestro test` prints only one `[Passed]/[Failed] <flow> (12s) (error)` line per flow.
The debug-output folder's maestro.log, though, is written as the run goes, with one line per step:

    ... TestSuiteInteractor.runFlow:  Running flow Probe Settings opens
    ... CliConsoleListener.onCommandStart: Tap on "General" RUNNING
    ... CliConsoleListener.onCommandFinished: Tap on "General" COMPLETED   (or FAILED, WARNED, SKIPPED)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

FLOW_START = re.compile(r"runFlow:\s+Running flow (.+?)\s*$")
CMD = re.compile(r"CliConsoleListener\.onCommand(Start|Finished):\s+(.*)\s+(RUNNING|COMPLETED|FAILED|WARNED|SKIPPED)\s*$")
FAIL_MSG = re.compile(r"CommandFailed:\s+(.*)$")
# Durations come as (24s), (77ms) or (1m 5s)
SUMMARY = re.compile(r"^\[(Passed|Failed|Skipped|Stopped)\]\s+(.+?)\s+\(((?:\d+m\s*)?(?:\d+(?:\.\d+)?(?:ms|s))?)\)(?:\s+\((.*)\))?\s*$")
# Bookkeeping steps that would only clutter the live view
QUIET = ("Define variables", "Apply configuration")


@dataclass
class LogEvent:
    kind: str  # flow | step
    flow: str
    text: str = ""
    status: str = ""  # running | completed | failed | warned | skipped
    depth: int = 0
    error: str = ""


class LogFollower:
    """Reads new lines from a growing maestro.log and turns them into LogEvents."""

    def __init__(self, path: Path):
        self.path = path
        self.pos = 0
        self.flow = ""
        self.depth = 0
        self.last_error = ""
        self._partial = ""

    def poll(self) -> list[LogEvent]:
        if not self.path.exists():
            return []
        with self.path.open("r", errors="replace") as f:
            f.seek(self.pos)
            chunk = f.read()
            self.pos = f.tell()
        data = self._partial + chunk
        lines = data.split("\n")
        self._partial = lines.pop()  # keep an unfinished last line for the next poll
        events: list[LogEvent] = []
        for line in lines:
            events.extend(self._line(line))
        return events

    def _line(self, line: str) -> list[LogEvent]:
        m = FLOW_START.search(line)
        if m:
            self.flow, self.depth = m.group(1), 0
            return [LogEvent("flow", self.flow, status="running")]
        m = FAIL_MSG.search(line)
        if m:
            self.last_error = m.group(1).strip()
            return []
        m = CMD.search(line)
        if not m:
            return []
        phase, text, status = m.group(1), m.group(2).strip(), m.group(3).lower()
        if phase == "Start":
            depth = self.depth
            self.depth += 1
        else:
            self.depth = max(self.depth - 1, 0)
            depth = self.depth
        if text.startswith(QUIET):
            return []
        err = self.last_error if status == "failed" else ""
        if status == "failed":
            self.last_error = ""
        return [LogEvent("step", self.flow, text, status, depth, err)]


def parse_summary(line: str) -> dict | None:
    """`[Failed] Flow name (24s) (error)` -> {status, name, seconds, error}. Also (77ms) and (1m 5s)."""
    m = SUMMARY.match(line.strip())
    if not m or not m.group(3):
        return None
    dur = m.group(3)
    mins = re.search(r"(\d+)m(?!s)", dur)
    secs = re.search(r"(\d+(?:\.\d+)?)(ms|s)$", dur)
    seconds = (int(mins.group(1)) * 60 if mins else 0) + (
        (float(secs.group(1)) / 1000 if secs.group(2) == "ms" else float(secs.group(1))) if secs else 0)
    return {"status": m.group(1).lower(), "name": m.group(2), "seconds": round(seconds, 1), "error": m.group(4) or ""}
