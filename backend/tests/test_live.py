"""The live screen (Maestro MCP) tools for steps 6-7: what try_steps may run, the screen as text, device sharing."""
import json

import pytest

from app.agents.claude import ToolError
from app.maestro import live


def test_compact_drops_system_bars_and_chat_note():
    payload = "Important: open the Maestro Viewer first.\n" + json.dumps({"elements": [{"c": [
        {"rid": "com.android.systemui:id/clock", "txt": "8:46"},
        {"rid": "share_button", "txt": "Share", "b": "[0,0][10,10]"},
        {"txt": "Hello", "enabled": False},
    ]}]})
    out = live.compact(payload)
    assert "Maestro Viewer" not in out and "8:46" not in out
    assert "id=share_button text='Share' [0,0][10,10]" in out
    assert "text='Hello' disabled" in out


def test_check_steps_allows_moving_around(tmp_path):
    (tmp_path / "share" / "subflows").mkdir(parents=True)
    (tmp_path / "share" / "subflows" / "start.yaml").write_text("appId: x\n---\n- launchApp:\n    stopApp: false\n")
    cmds = live.check_steps("- runFlow: subflows/start.yaml\n- tapOn:\n    id: home_tab\n- back\n", tmp_path, tmp_path / "share")
    assert len(cmds) == 3


@pytest.mark.parametrize("steps,why", [
    ("- tapOn:\n    id: wa_send_button\n", "send"),
    ("- tapOn: Send\n", "send"),
    ("- openLink: https://wa.me/1\n", "openLink"),
    ("- launchApp:\n    appId: com.whatsapp\n", "only the app"),
    ("- launchApp:\n    clearState: true\n", "only the app"),
    ("- runFlow: ../../etc/x.yaml\n", "no such subflow"),
    ("- runScript: x.js\n", "runScript"),
])
def test_check_steps_refuses(tmp_path, steps, why):
    with pytest.raises(ToolError, match=why):
        live.check_steps(steps, tmp_path, tmp_path)


def test_check_steps_follows_subflows(tmp_path):
    (tmp_path / "subflows").mkdir()
    (tmp_path / "subflows" / "send.yaml").write_text("appId: x\n---\n- tapOn:\n    id: send_now\n")
    with pytest.raises(ToolError, match="send"):
        live.check_steps("- runFlow: subflows/send.yaml\n", tmp_path, tmp_path)


class FakeMCP:
    def __init__(self):
        self.calls = []

    def call(self, tool, args):
        self.calls.append((tool, args))
        return json.dumps({"elements": [{"rid": "home_tab", "txt": "Home"}]})

    def close(self):
        pass


def test_live_screen_tools(tmp_path):
    dev = {"id": "emulator-5554", "name": "Pixel 7", "platform": "android"}
    ls = live.LiveScreen("maestro", tmp_path, "share", dev, "com.app")
    ls.mcp = FakeMCP()
    assert "id=home_tab" in ls.look({})
    out = ls.try_steps({"steps": "- tapOn:\n    id: home_tab\n"})
    assert "id=home_tab" in out and ls.calls == 3
    tool, args = ls.mcp.calls[1]
    assert tool == "run" and args["files"][0].endswith(".testpilot_probe.yaml")
    assert not (tmp_path / "share" / ".testpilot_probe.yaml").exists()  # the probe file never stays in the suite


def test_live_screen_waits_for_runs(tmp_path):
    dev = {"id": "emulator-5554", "name": "Pixel 7", "platform": "android"}
    ls = live.LiveScreen("maestro", tmp_path, "share", dev, "com.app", busy=lambda _id: True)
    ls.mcp = FakeMCP()
    with pytest.raises(ToolError, match="A run is using"):
        ls.look({})
    assert ls.mcp.calls == []


def test_off_means_no_tools(tmp_path):
    from app.config import get_settings
    assert live.open_for(get_settings(), None, {"platforms": ["android"]}, tmp_path, "share") is None
    assert "none" in live.note(None)
