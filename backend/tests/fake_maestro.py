"""Stands in for the `maestro` CLI in tests. Writes what the real one writes for a run: maestro.log lines as
it goes, evidence/<flow>/commands.json, the report file and `[Passed]/[Failed] name (Ns)` lines on stdout.
A flow whose file name contains "fail" fails at its second step. FAKE_MAESTRO_SLEEP slows each step.
FAKE_MAESTRO_FAIL=<name>: the flow with that name fails too. FAKE_MAESTRO_DRIVER_DIES=N: the device driver dies before any step on the first N runs (counted in that env's file)."""
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("2.11.0")
    sys.exit(0)
if args[:1] == ["check-syntax"]:  # accepts any flow whose commands are known names
    import yaml
    body = Path(args[1]).read_text().split("\n---", 1)[-1]
    bad = [k for c in (yaml.safe_load(body) or []) if isinstance(c, dict) for k in c if k.endswith("Typo")]
    print(f"Invalid Command: {bad[0]} at /syntax-checker:3:1" if bad else "OK")
    sys.exit(1 if bad else 0)
opts, env, flows = {}, {}, []
i = 0
while i < len(args):
    a = args[i]
    if a in ("--device", "--format", "--output", "--debug-output", "-p", "--screen-size"):
        opts[a] = args[i + 1]
        i += 2
        continue
    if a == "-e":
        k, v = args[i + 1].split("=", 1)
        env[k] = v
        i += 2
        continue
    if a.startswith("--include-tags=") or a.startswith("--exclude-tags="):
        k, v = a.split("=", 1)
        opts[k] = v
    elif a in ("test", "--flatten-debug-output", "--headless"):
        opts[a] = True
    else:
        flows.append(a)
    i += 1

cfg = Path("config.yaml").read_text() if Path("config.yaml").exists() else ""
excluded = re.findall(r"^\s+-\s+(\S+)", cfg.split("excludeTags:", 1)[1], re.M) if "excludeTags:" in cfg else []
files = []
for f in flows:
    if f == ".":
        files += [p for p in sorted(Path(".").glob("smoke_*.yaml")) + sorted(Path(".").glob("unit_*.yaml"))
                  if not any(f"- {t}" in p.read_text() for t in excluded)]
    elif Path(f).is_dir():
        files += sorted(Path(f).glob("*.yaml"))
    else:
        files.append(Path(f))
debug = Path(opts["--debug-output"])
debug.mkdir(parents=True, exist_ok=True)
(debug / "args.json").write_text(json.dumps({"argv": args, "env": env, "opts": opts, "cwd": os.getcwd()}))
log = (debug / "maestro.log").open("a")
pause = float(os.environ.get("FAKE_MAESTRO_SLEEP", "0.02"))

dies = os.environ.get("FAKE_MAESTRO_DRIVER_DIES")
if dies:
    n, counter = dies.split(":", 1)
    seen = int(Path(counter).read_text()) if Path(counter).exists() else 0
    Path(counter).write_text(str(seen + 1))
    if seen < int(n):
        for f in files:
            log.write("16:21:55.817 [ERROR] maestro.cli.runner.TestSuiteInteractor.runFlow: Failed to complete flow\n"
                      "maestro.android.DeviceServerDiedException: Device server died during 'deviceInfo' on emulator-5554\n")
            print(f"[Failed] {f.stem} (0s) (Device server died)", flush=True)
        log.close()
        Path(opts["--output"]).write_text("<html>maestro report</html>")
        sys.exit(1)


def say(text):
    log.write(f"{datetime.now():%H:%M:%S.%f} [ INFO] {text}\n")
    log.flush()
    time.sleep(pause)


any_failed = False
for f in files:
    m = re.search(r"^name:\s*(.+)$", f.read_text(), re.M)
    name = m.group(1).strip().strip("\"'") if m else f.stem
    fails = "fail" in f.stem or name == os.environ.get("FAKE_MAESTRO_FAIL") or "FAKE_FAIL" in f.read_text() or any(
        "FAKE_FAIL" in (f.parent / r).read_text() for r in re.findall(r"runFlow: (\S+\.yaml)", f.read_text())
        if (f.parent / r).exists())
    say(f"maestro.cli.runner.TestSuiteInteractor.runFlow:  Running flow {name}")
    steps = [("tapOnElement", 'Tap on id: share_button', "COMPLETED"),
             ("assertCondition", 'Assert that id: sheet is visible', "FAILED" if fails else "COMPLETED")]
    commands = [
        {"command": {"defineVariablesCommand": {"env": {"MAESTRO_FILENAME": f.stem, **env}}},
         "metadata": {"status": "COMPLETED", "timestamp": 1793512062082, "duration": 2, "depth": 0}},
        {"command": {"applyConfigurationCommand": {"config": {"name": name}}},
         "metadata": {"status": "COMPLETED", "timestamp": 1793512062090, "duration": 1, "depth": 0}},
    ]
    for cmd, text, status in steps:
        say(f"maestro.cli.runner.CliConsoleListener.onCommandStart: {text} RUNNING")
        if status == "FAILED":
            say("maestro.orchestra.Orchestra.executeCommands: [Command execution] CommandFailed: Element not found: id: sheet")
        say(f"maestro.cli.runner.CliConsoleListener.onCommandFinished: {text} {status}")
        md = {"status": status, "timestamp": 1793512062100, "duration": 500, "depth": 0}
        if status == "FAILED":
            md["error"] = {"message": "Element not found: id: sheet"}
        commands.append({"command": {f"{cmd}Command": {"selector": {"idRegex": "sheet"}}}, "metadata": md})
    d = debug / name
    (d / "screenshots").mkdir(parents=True, exist_ok=True)
    (d / "commands.json").write_text(json.dumps(commands))
    if fails:
        (d / "screenshots" / "step-004-fail.png").write_bytes(b"\x89PNG fake")
        print(f"[Failed] {name} (1s) (Element not found: id: sheet)", flush=True)
        any_failed = True
    else:
        print(f"[Passed] {name} (1s)", flush=True)
Path(opts["--output"]).write_text("<html>maestro report</html>")
print(f"\n{len(files)} Flows {'Failed' if any_failed else 'Passed'}", flush=True)
sys.exit(1 if any_failed else 0)
