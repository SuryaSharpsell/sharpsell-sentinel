"""Read the app ID from an APK or an iOS simulator .app (zipped)."""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path


class BuildError(Exception):
    pass


@dataclass
class BuildInfo:
    platform: str  # android | ios
    app_id: str | None
    version: str | None
    note: str | None = None  # e.g. "IPA: device build"


def android_sdk() -> Path | None:
    for env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(env) and Path(os.environ[env]).is_dir():
            return Path(os.environ[env])
    default = Path.home() / "Library" / "Android" / "sdk"
    return default if default.is_dir() else None


def find_android_tool(name: str) -> str | None:
    """adb, emulator, aapt2, aapt or apkanalyzer: from PATH, else from the Android SDK folder."""
    exe = shutil.which(name)
    if exe:
        return exe
    sdk = android_sdk()
    if not sdk:
        return None
    candidates = [sdk / "platform-tools" / name, sdk / "emulator" / name, sdk / "cmdline-tools" / "latest" / "bin" / name]
    build_tools = sorted((sdk / "build-tools").glob("*"), key=lambda p: [int(x) if x.isdigit() else 0 for x in p.name.split(".")])
    candidates += [bt / name for bt in reversed(build_tools)]
    return next((str(c) for c in candidates if c.is_file() and os.access(c, os.X_OK)), None)


def read_apk(path: Path) -> BuildInfo:
    if not zipfile.is_zipfile(path):
        raise BuildError(f"{path.name} is not a valid APK")
    for tool, args in (
        ("apkanalyzer", ["manifest", "application-id", str(path)]),
        ("aapt2", ["dump", "badging", str(path)]),
        ("aapt", ["dump", "badging", str(path)]),
    ):
        exe = find_android_tool(tool)
        if not exe:
            continue
        try:
            out = subprocess.run([exe, *args], capture_output=True, text=True, timeout=60).stdout
        except (OSError, subprocess.TimeoutExpired):
            continue
        if tool == "apkanalyzer" and out.strip():
            return BuildInfo("android", out.strip().splitlines()[0], None)
        for line in out.splitlines():
            if line.startswith("package:"):
                parts = dict(p.split("=", 1) for p in line[len("package:") :].split() if "=" in p)
                return BuildInfo("android", parts.get("name", "").strip("'") or None, parts.get("versionName", "").strip("'") or None)
    return BuildInfo(
        "android", None, None,
        note="Couldn't read the app ID: install Android Studio's SDK build-tools (aapt2) or command-line tools (apkanalyzer).",
    )


def read_ios_app(path: Path, extract_to: Path) -> BuildInfo:
    """Accepts a zipped simulator `.app`, or an `.ipa` (device build, noted)."""
    if not zipfile.is_zipfile(path):
        raise BuildError(f"{path.name} is not a zip. Zip the .app folder (right-click > Compress) and upload that.")
    is_ipa = path.suffix.lower() == ".ipa"
    with zipfile.ZipFile(path) as z:
        plists = [
            n for n in z.namelist()
            if n.endswith(".app/Info.plist") and n.count(".app/") == 1
        ]
        if not plists:
            raise BuildError("No .app/Info.plist inside the zip. Upload the simulator build's .app folder, zipped.")
        info = plistlib.loads(z.read(plists[0]))
        if not is_ipa:
            extract_to.mkdir(parents=True, exist_ok=True)
            z.extractall(extract_to)
    platforms = info.get("CFBundleSupportedPlatforms") or []
    note = None
    if is_ipa or "iPhoneOS" in platforms:
        note = "This is a device build (IPA). It can't run on the iOS Simulator; upload a simulator .app for local runs."
    return BuildInfo("ios", info.get("CFBundleIdentifier"), info.get("CFBundleShortVersionString"), note)
