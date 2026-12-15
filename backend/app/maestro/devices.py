"""Devices for runs: booted iOS simulators (xcrun simctl), Android devices and emulators (adb), and
Maestro's Chrome for web. Shut-down simulators and AVDs are listed so the UI can offer Boot buttons.

Builds are installed with `xcrun simctl install` / `adb install -r`, and only when the build changed or the
app is gone from the device: the sha256 of the last install per device and app is kept in data/installs.json.
Steps 7-8 start a device themselves when none is running (`start_one`). `screen` is the live picture the Flows
tab shows next to a run (adb screencap / simctl io screenshot, shrunk to a JPEG with sips).
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from app.config import get_settings
from app.parsers.builds import find_android_tool


class DeviceError(Exception):
    pass


@dataclass
class Device:
    id: str  # simulator UDID, adb serial, AVD name (when off), or "chromium"
    name: str
    platform: str  # ios | android | web
    state: str  # booted | booting | off
    os: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _run(cmd: list[str], timeout: int = 30) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise DeviceError(f"{cmd[0]} is not installed") from e
    except subprocess.TimeoutExpired as e:
        raise DeviceError(f"{' '.join(cmd[:3])} timed out") from e
    if r.returncode != 0:
        raise DeviceError((r.stderr or r.stdout).strip()[:300] or f"{cmd[0]} failed")
    return r.stdout


def ios_devices() -> list[Device]:
    try:
        data = json.loads(_run(["xcrun", "simctl", "list", "devices", "available", "-j"]))
    except (DeviceError, json.JSONDecodeError):
        return []
    out = []
    for runtime, devs in data.get("devices", {}).items():
        os_name = runtime.rsplit(".", 1)[-1].replace("iOS-", "iOS ").replace("-", ".")
        if not os_name.startswith("iOS"):
            continue
        for d in devs:
            out.append(Device(d["udid"], d["name"], "ios", "booted" if d.get("state") == "Booted" else "off", os_name))
    # booted first, then iPhones before iPads, newest iOS first
    return sorted(out, key=lambda d: (d.state != "booted", "iPhone" not in d.name,
                                      [-int(x) for x in d.os.split()[-1].split(".") if x.isdigit()], d.name))


def android_devices() -> list[Device]:
    out: list[Device] = []
    adb = find_android_tool("adb")
    running_avds: set[str] = set()
    if adb:
        try:
            lines = _run([adb, "devices", "-l"]).splitlines()[1:]
        except DeviceError:
            lines = []
        for line in lines:
            parts = line.split()
            if len(parts) < 2 or parts[1] != "device":
                continue
            serial = parts[0]
            info = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
            name = info.get("model", serial).replace("_", " ")
            if serial.startswith("emulator-"):
                try:
                    avd = _run([adb, "-s", serial, "emu", "avd", "name"], timeout=10).splitlines()[0].strip()
                    running_avds.add(avd)
                    name = avd.replace("_", " ")
                except (DeviceError, IndexError):
                    pass
            try:  # adb lists an emulator before Android has finished starting
                ready = _run([adb, "-s", serial, "shell", "getprop", "sys.boot_completed"], timeout=10).strip() == "1"
            except DeviceError:
                ready = False
            out.append(Device(serial, name, "android", "booted" if ready else "booting"))
    emulator = find_android_tool("emulator")
    if emulator:
        try:
            avds = [a.strip() for a in _run([emulator, "-list-avds"]).splitlines() if a.strip() and not a.startswith("INFO")]
        except DeviceError:
            avds = []
        out += [Device(a, a.replace("_", " "), "android", "off") for a in avds if a not in running_avds]
    return out


def list_devices() -> list[dict]:
    web = Device("chromium", "Chrome (Maestro)", "web", "booted")
    return [d.to_dict() for d in ios_devices() + android_devices() + [web]]


def boot(platform: str, device_id: str) -> str:
    """Starts a simulator or emulator with its normal window, so the user can watch the run."""
    if platform == "ios":
        try:
            _run(["xcrun", "simctl", "boot", device_id], timeout=120)
        except DeviceError as e:
            if "current state: Booted" not in str(e):
                raise
        subprocess.Popen(["open", "-a", "Simulator", "--args", "-CurrentDeviceUDID", device_id])
        return "Simulator is starting"
    if platform == "android":
        emulator = find_android_tool("emulator")
        if not emulator:
            raise DeviceError("The Android emulator is not installed (Android Studio > SDK Manager > Android Emulator)")
        if not SAFE_ID.match(device_id):
            raise DeviceError("No such emulator")
        # started through a shell that exits at once, so the emulator isn't Test Pilot's child: restarting or
        # closing Test Pilot leaves it running
        subprocess.run(["/bin/sh", "-c", 'nohup "$0" -avd "$1" >/dev/null 2>&1 &', emulator, device_id],
                       stdin=subprocess.DEVNULL, start_new_session=True, timeout=10)
        return "Emulator is starting; it shows up as booted in about a minute"
    raise DeviceError(f"Can't boot a {platform} device")


def start_one(platform: str, timeout: int = 240) -> dict | None:
    """A booted device for the platform: one already running, else the first shut-down simulator / AVD, booted and
    waited for. None when the Mac has none to start."""
    ds = [d for d in list_devices() if d["platform"] == platform]
    if not any(d["state"] in ("booted", "booting") for d in ds):
        off = [d for d in ds if d["state"] == "off"]
        if not off:
            return None
        boot(platform, off[0]["id"])
        name = off[0]["name"]
    else:
        name = next(d["name"] for d in ds if d["state"] in ("booted", "booting"))
    deadline = time.monotonic() + timeout
    while True:
        dev = next((d for d in list_devices() if d["platform"] == platform and d["state"] == "booted"), None)
        if dev:
            return dev
        if time.monotonic() > deadline:
            raise DeviceError(f"{name} didn't finish starting in {timeout}s")
        time.sleep(5)


def grant_notifications(device_id: str, app_id: str) -> bool:
    """Grants Android 13+'s notification permission, so its prompt doesn't cover the app. False when it can't."""
    adb = find_android_tool("adb")
    if not adb:
        return False
    try:
        _run([adb, "-s", device_id, "shell", "pm", "grant", app_id, "android.permission.POST_NOTIFICATIONS"], timeout=15)
        return True
    except DeviceError:  # older Android, or the app doesn't ask for it
        return False


def stop_app(platform: str, device_id: str, app_id: str) -> bool:
    """Closes the app and keeps its data (the login stays), so its next start reads the company's settings again."""
    adb = find_android_tool("adb") if platform == "android" else None
    cmd = ([adb, "-s", device_id, "shell", "am", "force-stop", app_id] if adb
           else ["xcrun", "simctl", "terminate", device_id, app_id] if platform == "ios" else None)
    if not cmd or not app_id:
        return False
    try:
        _run(cmd, timeout=20)
        return True
    except DeviceError:  # iOS says this when the app wasn't running
        return False


def app_installed(platform: str, device_id: str, app_id: str) -> bool | None:
    """Is the app on the device? None when it can't be checked."""
    if platform == "android":
        adb = find_android_tool("adb")
        if not adb:
            return None
        try:
            return _run([adb, "-s", device_id, "shell", "pm", "path", app_id], timeout=15).strip().startswith("package:")
        except DeviceError:
            return False
    if platform == "ios":
        try:
            _run(["xcrun", "simctl", "get_app_container", device_id, app_id], timeout=15)
            return True
        except DeviceError:
            return False
    return None


_screen_lock = threading.Lock()
_screens: dict[str, tuple[float, bytes, str]] = {}
SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")


def screen(platform: str, device_id: str, width: int = 720) -> tuple[bytes, str]:
    """A current picture of a booted simulator / emulator: (bytes, media type). Kept for half a second, so two
    viewers don't capture twice."""
    if platform not in ("ios", "android") or not SAFE_ID.match(device_id):
        raise DeviceError("No such device")
    key = f"{platform}:{device_id}"
    with _screen_lock:
        hit = _screens.get(key)
        if hit and time.monotonic() - hit[0] < 0.5:
            return hit[1], hit[2]
        folder = get_settings().data_dir / "screens"
        folder.mkdir(parents=True, exist_ok=True)
        png = folder / f"{re.sub(r'[^A-Za-z0-9]', '_', key)}.png"
        if platform == "android":
            adb = find_android_tool("adb")
            if not adb:
                raise DeviceError("adb is not installed")
            try:
                r = subprocess.run([adb, "-s", device_id, "exec-out", "screencap", "-p"], capture_output=True, timeout=10)
            except subprocess.TimeoutExpired as e:
                raise DeviceError("screencap timed out") from e
            if r.returncode != 0 or not r.stdout.startswith(b"\x89PNG"):
                raise DeviceError((r.stderr or b"").decode(errors="replace").strip()[:200] or "The emulator gave no picture")
            png.write_bytes(r.stdout)
        else:
            _run(["xcrun", "simctl", "io", device_id, "screenshot", "--type=png", str(png)], timeout=10)
        jpg = png.with_suffix(".jpg")
        try:
            _run(["sips", "-Z", str(width), "-s", "format", "jpeg", "-s", "formatOptions", "70", str(png), "--out", str(jpg)],
                 timeout=10)
            out = (jpg.read_bytes(), "image/jpeg")
        except DeviceError:  # sips is macOS-only; send the PNG as it is
            out = (png.read_bytes(), "image/png")
        _screens[key] = (time.monotonic(), *out)
        return out


def reset_maestro_driver(platform: str, device_id: str) -> None:
    """Stops Maestro's on-device driver (Android) so the next `maestro test` starts a fresh one.
    Maestro Studio uses the same driver, so an open Studio session on this device loses its connection."""
    adb = find_android_tool("adb") if platform == "android" else None
    if not adb:
        return
    for pkg in ("dev.mobile.maestro", "dev.mobile.maestro.test"):
        try:
            _run([adb, "-s", device_id, "shell", "am", "force-stop", pkg], timeout=15)
        except DeviceError:
            pass


# ---------------------------------------------------------------- installing builds
def _installs_file() -> Path:
    return get_settings().data_dir / "installs.json"


def _load_installs() -> dict:
    try:
        return json.loads(_installs_file().read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def install_build(platform: str, device_id: str, build: Path, sha256: str, app_id: str | None) -> bool:
    """Installs the build unless this device already has this exact build. Returns True if it installed."""
    key = f"{platform}:{device_id}:{app_id or build.name}"
    installs = _load_installs()
    # the record alone isn't enough: an emulator wiped or the app uninstalled since still has an entry
    if installs.get(key) == sha256 and (not app_id or app_installed(platform, device_id, app_id) is not False):
        return False
    if platform == "ios":
        _run(["xcrun", "simctl", "install", device_id, str(build)], timeout=300)
    elif platform == "android":
        adb = find_android_tool("adb")
        if not adb:
            raise DeviceError("adb is not installed (Android Studio > SDK Manager > Platform tools)")
        try:
            _run([adb, "-s", device_id, "install", "-r", str(build)], timeout=600)
        except DeviceError as e:
            if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in str(e) or "signatures do not match" in str(e):
                raise DeviceError(
                    f"The device already has {app_id or 'this app'} signed with a different key (for example a debug build), "
                    f"so Android won't update it with this build. Uninstall it first (adb -s {device_id} uninstall {app_id or '<app id>'}; "
                    "this clears its data), or untick 'Install this job's build' to test the app already on the device."
                ) from e
            raise
    else:
        raise DeviceError(f"Nothing to install on {platform}")
    installs[key] = sha256
    _installs_file().write_text(json.dumps(installs, indent=1))
    return True
