"""The live screen for steps 6 and 7, through Maestro's own MCP server (`maestro mcp`, stdio JSON-RPC).

While writing or fixing a flow the AI may look at the booted device (look_at_screen: the real IDs and texts on
screen) and move the app there (try_steps: a few Maestro commands, never a send, never another app). That way
it writes IDs it has seen instead of guessing them, and checks a screen is reachable before writing the flow.

The device is shared with runs: the tools refuse while a run is using it, and each call is short. The
`maestro mcp` process starts on the first tool call and stops when the step is done with it.
Config: [maestro] live_screen = true (default).
"""
from __future__ import annotations

import json
import re
import select
import subprocess
import textwrap
import threading
import time
from pathlib import Path

import yaml

from app.agents.claude import Tool, ToolError
from app.maestro import lint

# Commands try_steps may run: moving around the app and waiting, nothing that leaves it or wipes it
ALLOWED = {"tapOn", "doubleTapOn", "longPressOn", "inputText", "eraseText", "scroll", "scrollUntilVisible", "swipe",
           "back", "hideKeyboard", "pressKey", "waitForAnimationToEnd", "extendedWaitUntil", "assertVisible",
           "assertNotVisible", "launchApp", "runFlow", "copyTextFrom", "pasteText"}
SEND_TEXT = re.compile(r"\bsend\b", re.I)
VIEWER_NOTE = re.compile(r"^Important: Maestro Viewer.*$", re.M)
CALL_TIMEOUT = 180  # seconds for one MCP call (a JVM start plus a few commands)
_device_use: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def device_lock(device_id: str) -> threading.Lock:
    """Held while a live-screen call uses the device, so two steps don't drive it at once."""
    with _guard:
        return _device_use.setdefault(device_id, threading.Lock())


class MaestroMCP:
    """A `maestro mcp` process: call(tool, args) -> text. Starts on first use; close() stops it."""

    def __init__(self, maestro: str, cwd: Path | None = None):
        self.maestro, self.cwd = maestro, cwd
        self._p: subprocess.Popen | None = None
        self._id = 0

    def _start(self) -> None:
        self._p = subprocess.Popen([self.maestro, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, cwd=self.cwd)
        self._rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                 "clientInfo": {"name": "testpilot", "version": "1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, msg: dict) -> None:
        assert self._p and self._p.stdin
        self._p.stdin.write(json.dumps(msg) + "\n")
        self._p.stdin.flush()

    def _rpc(self, method: str, params: dict) -> dict:
        self._id += 1
        self._send({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        out = self._p.stdout
        end = time.monotonic() + CALL_TIMEOUT
        while time.monotonic() < end:
            if self._p.poll() is not None:
                raise ToolError("Maestro's MCP server stopped")
            ready, _, _ = select.select([out], [], [], 1)
            if not ready:
                continue
            line = out.readline().strip()
            if not line.startswith("{"):
                continue
            msg = json.loads(line)
            if msg.get("id") != self._id:
                continue  # a notification
            if "error" in msg:
                raise ToolError(f"Maestro: {msg['error'].get('message', msg['error'])}")
            return msg.get("result") or {}
        self.close()
        raise ToolError(f"Maestro did not answer within {CALL_TIMEOUT} s")

    def call(self, tool: str, args: dict) -> str:
        if self._p is None or self._p.poll() is not None:
            self._start()
        res = self._rpc("tools/call", {"name": tool, "arguments": args})
        text = "\n".join(c.get("text", "") for c in res.get("content") or [] if c.get("type") == "text")
        text = VIEWER_NOTE.sub("", text).strip()  # Maestro's note for chat clients: not for the flow writer
        if res.get("isError"):
            raise ToolError(f"Maestro: {text[:3000] or 'the command failed'}")
        return text

    def close(self) -> None:
        if self._p and self._p.poll() is None:
            self._p.terminate()
            try:
                self._p.wait(5)
            except subprocess.TimeoutExpired:
                self._p.kill()
        self._p = None


# ---------------------------------------------------------------- screen as text


def compact(payload: str, limit: int = 300) -> str:
    """Maestro's inspect_screen JSON as one line per element with an ID or text: `id=... text='...' [bounds]`."""
    start = payload.find("{")  # Maestro puts a note for chat clients before the JSON: not for the flow writer
    try:
        data = json.loads(payload[start:]) if start >= 0 else {}
    except ValueError:
        return "(Maestro's screen data could not be read)"
    out: list[str] = []

    def walk(node, depth=0):
        if len(out) >= limit or not isinstance(node, dict):
            return
        rid = str(node.get("rid") or node.get("resource-id") or node.get("id") or "")
        txt = str(node.get("txt") or node.get("text") or node.get("a11y") or node.get("accessibilityText") or "").strip()
        if rid.startswith(("flt-semantic-node", "com.android.systemui", "android:id/")):
            rid = ""  # Flutter's internal node names and Android's own system bars, not app IDs
        if "systemui" in str(node.get("rid", "")):
            return
        if rid or txt:
            bits = ([f"id={rid}"] if rid else []) + ([f"text={txt[:80]!r}"] if txt else [])
            if node.get("enabled") is False:
                bits.append("disabled")
            if node.get("b"):
                bits.append(str(node["b"]))
            out.append("  " * min(depth, 8) + " ".join(bits))
        for ch in node.get("c") or node.get("children") or []:
            walk(ch, depth + 1)

    for el in data.get("elements") if isinstance(data.get("elements"), list) else [data.get("elements", data)]:
        walk(el)
    return textwrap.dedent("\n".join(out)) or "(no element on screen has an ID or text)"


# ---------------------------------------------------------------- what try_steps may run


def check_steps(text: str, root: Path, base: Path) -> list[dict]:
    """The parsed commands, or ToolError: only ALLOWED commands, no send, no other app, runFlow only in the suite."""
    try:
        cmds = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ToolError(f"Not valid YAML: {e}") from e
    if isinstance(cmds, dict):
        cmds = [cmds]
    if not isinstance(cmds, list) or not cmds:
        raise ToolError("Give a YAML list of Maestro commands, e.g. '- tapOn:\\n    id: home_tab'")
    flat: list[tuple[str, object]] = []
    lint._walk(cmds, flat)
    for name, arg in flat:
        if name not in ALLOWED:
            raise ToolError(f"try_steps can't run {name}: only {', '.join(sorted(ALLOWED))}")
        if name == "launchApp" and isinstance(arg, dict) and (arg.get("appId") or arg.get("clearState")):
            raise ToolError("try_steps launches only the app under test, without clearState")
        if name in ("tapOn", "doubleTapOn", "longPressOn"):
            target = json.dumps(arg) if isinstance(arg, (dict, list)) else str(arg)
            if lint.SEND_ID.search(target) or SEND_TEXT.search(target):
                raise ToolError("try_steps never taps a send control: a real message would go out")
    for rel in lint._runflow_targets(text):
        p = (base / rel).resolve()
        if not p.is_relative_to(root.resolve()) or not p.is_file():
            raise ToolError(f"runFlow {rel}: no such subflow in the suite")
        sub = lint._split(p.read_text(errors="replace"))[1]
        if sub.strip():
            check_steps(sub, root, p.parent)
    return cmds


# ---------------------------------------------------------------- the AI's tools


class LiveScreen:
    """look_at_screen and try_steps on one booted device, for one agent run. Use as a context manager."""

    def __init__(self, maestro: str, root: Path, slug: str, device: dict, app_id: str, busy=None):
        self.root, self.slug, self.device, self.app_id = root, slug, device, app_id
        self.busy = busy or (lambda _id: False)
        self.mcp = MaestroMCP(maestro, cwd=root)
        self.calls = 0

    def __enter__(self) -> "LiveScreen":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self.mcp.close()

    def _use(self, fn):
        if self.busy(self.device["id"]):
            raise ToolError(f"A run is using {self.device['name']} right now: write from what you know, or try later")
        lock = device_lock(self.device["id"])
        if not lock.acquire(timeout=CALL_TIMEOUT):
            raise ToolError(f"{self.device['name']} is busy with another step")
        try:
            self.calls += 1
            return fn()
        finally:
            lock.release()

    def look(self, _a: dict) -> str:
        text = self._use(lambda: self.mcp.call("inspect_screen", {"device_id": self.device["id"]}))
        return f"On {self.device['name']} now:\n" + compact(text)

    def try_steps(self, a: dict) -> str:
        body = a["steps"]
        base = self.root / self.slug
        check_steps(body, self.root, base)
        probe = base / ".testpilot_probe.yaml"  # a file next to the flows, so runFlow: subflows/... resolves
        head = f"appId: {self.app_id}\n---\n" if self.app_id else "---\n"

        def go():
            probe.parent.mkdir(parents=True, exist_ok=True)
            probe.write_text(head + body.rstrip() + "\n")
            try:
                return self.mcp.call("run", {"device_id": self.device["id"], "files": [str(probe)]})
            finally:
                probe.unlink(missing_ok=True)

        out = self._use(go)
        try:
            res = json.loads(out)
            out = "They ran." if res.get("success") else "They failed: " + "; ".join(
                str(r.get("message", "")) for r in res.get("results") or [] if not r.get("success"))[:1500]
        except ValueError:
            out = out[:1500]
        screen = self._use(lambda: self.mcp.call("inspect_screen", {"device_id": self.device["id"]}))
        return f"{out}\n\nOn {self.device['name']} now:\n" + compact(screen)

    def tools(self) -> list[Tool]:
        return [
            Tool("look_at_screen", f"See what is on {self.device['name']} right now: every element with its ID and text. "
                 "Use the IDs you see here (and in the app's ID list) in the flow.", {}, self.look),
            Tool("try_steps", "Run a few Maestro commands on the device to reach a screen, then see it. A YAML list "
                 "(tapOn, inputText, scroll, back, launchApp, runFlow of a suite subflow, waits and asserts). "
                 "Never sends a message or opens another app. It does not write the flow: write_file does.",
                 {"steps": {"type": "string", "description": "YAML list of Maestro commands, e.g. '- tapOn:\\n    id: home_tab'"}},
                 self.try_steps),
        ]


def note(device: dict | None) -> str:
    """The prompt line telling the AI whether it has the live screen."""
    if device is None:
        return ("\nLive screen: none (no booted device, or [maestro] live_screen is off). Write from the IDs above.\n")
    return (f"\nLive screen: {device['name']} is booted. look_at_screen shows what is on it now, with the real IDs; "
            "try_steps moves the app (say, to this case's first screen) and shows the screen it reaches. "
            "Use them to check an ID or a screen you aren't sure of; a few calls, not one per step.\n")


def open_for(settings, job, case: dict, root: Path, slug: str, device: dict | None = None) -> LiveScreen | None:
    """The live screen for this case: `device`, else a booted iOS / Android device on one of its platforms.
    None when live_screen is off, Maestro is missing, or nothing is booted."""
    from app.maestro import devices
    from app.maestro.runner import app_id_for, maestro_bin, runs

    maestro = maestro_bin()
    if not settings.live_screen or not maestro:
        return None
    if device is None:
        try:
            booted = [d for d in devices.list_devices() if d["state"] == "booted" and d["platform"] in ("ios", "android")]
        except Exception:  # noqa: BLE001  no simulator tools: write without the live screen
            return None
        order = [p for p in case.get("platforms") or ["android", "ios"] if p in ("android", "ios")]
        device = next((d for p in order for d in booted if d["platform"] == p), None)
    if device is None or device["platform"] not in ("ios", "android"):
        return None
    return LiveScreen(maestro, root, slug, device, app_id_for(job, device["platform"]), busy=runs.device_busy)
