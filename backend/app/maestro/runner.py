"""Runs `maestro test` the way the app repo's run_report.sh does, one run at a time per device.

- Command line as run_report.sh: -e APP_ID, --format HTML-DETAILED, --debug-output <run>/evidence,
  --flatten-debug-output; run from the suite folder so config.yaml and subflows/ apply.
- Live steps: follows <run>/evidence/maestro.log (see output_parser) and emits run.step events.
- After the run: make_evidence_report.py builds evidence.html, and commands.json fills run_results.
- An app job with an admin web app URL: the admin settings its flows need are set first, in a headless browser, and
  put back when no run uses that URL any more (admin_setup.py has the rules). If that fails, the flows don't run.
Output goes to data/jobs/<job>/runs/<run_id>/, so nothing new is written into the app repo.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from sqlmodel import select

from app.config import Settings, get_settings
from app.db import session
from app.db.models import Input, Job, Run, RunResult, now
from app.events import bus
from app.keepawake import held
from app.maestro import admin_setup, devices
from app.maestro.output_parser import LogFollower, parse_summary
from app.maestro.results import parse_run
from app.maestro.workspace import panel_url

PLATFORM_LABEL = {"ios": "iOS", "android": "Android", "web": "web"}
POLL_S = 0.4
ADMIN_LIMIT_S = (240, 60)  # admin setup may take this long, plus this per setting: a stuck browser must not hold the run
DRIVER_RETRIES = 1  # Maestro's driver often dies on its first start (or when Studio holds the device): retry once


def maestro_bin() -> str | None:
    if os.environ.get("TESTPILOT_MAESTRO"):  # tests point this at a fake maestro
        return os.environ["TESTPILOT_MAESTRO"]
    return shutil.which("maestro") or next(
        (str(p) for p in [Path.home() / ".maestro" / "bin" / "maestro"] if p.is_file()), None)


def maestro_version() -> str | None:
    exe = maestro_bin()
    if not exe:
        return None
    import subprocess

    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.splitlines()[-1].strip() if out else None


def run_dir(run: Run) -> Path:
    d = get_settings().job_dir(run.job_id) / "runs" / str(run.id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _builds(job_id: str) -> dict[str, dict]:
    p = get_settings().job_dir(job_id) / "artifacts" / "builds.json"
    try:
        return {b["platform"]: b for b in json.loads(p.read_text())}
    except (OSError, json.JSONDecodeError, KeyError):
        return {}


def app_id_for(job: Job, platform: str) -> str:
    """Nothing for a web app (it has a URL). Else the build's own app ID wins; else config apps.<app>.run_app_ids; else the flows' default."""
    b = _builds(job.id).get(platform) or {}
    if b.get("app_id"):
        return b["app_id"]
    keys = ["common", "standalone"] if job.app == "both" else [job.app]
    for k in keys:
        a = get_settings().apps.get(k)
        if a and a.run_app_ids.get(platform):
            return a.run_app_ids[platform]
    return ""


def build_for(job_id: str, platform: str) -> tuple[Path, str] | None:
    """(path to install, sha256) of the job's build for this platform."""
    kind = {"ios": "ios_app", "android": "apk"}.get(platform)
    if not kind:
        return None
    with session() as s:
        inp = s.exec(select(Input).where(Input.job_id == job_id, Input.kind == kind)).first()
    if not inp or not inp.path:
        return None
    if platform == "android":
        return Path(inp.path), inp.sha256 or ""
    apps = sorted((get_settings().job_dir(job_id) / "artifacts" / "ios_app").rglob("*.app"))
    return (apps[0], inp.sha256 or "") if apps else None


def suite_for(run: Run) -> Path:
    """Folder the run starts in: Test Pilot's draft suite for its own flows, else the app repo's suite."""
    return Path(run.suite_dir) if run.suite_dir else _settings_for(run).maestro_dir


def _settings_for(run: Run) -> Settings:
    with session() as s:
        job = s.get(Job, run.job_id)
    st = get_settings()
    return st.for_app(job.app) if job else st


def build_command(run: Run, out: Path, web_url: str | None) -> list[str]:
    st = _settings_for(run)
    cmd = [maestro_bin() or "maestro"]
    if run.platform != "web":
        cmd += ["--device", run.device_id]
    cmd += ["test"]
    if run.app_id:
        cmd += ["-e", f"APP_ID={run.app_id}"]
    if run.platform == "web" and web_url:
        cmd += ["-e", f"WEB_URL={web_url}"]
    for name, value in st.flow_env().items():
        cmd += ["-e", f"{name}={value}"]
    cmd += ["--format", "HTML-DETAILED", "--output", str(out / "report.html"),
            "--debug-output", str(out / "evidence"), "--flatten-debug-output"]
    if run.include_tags:
        cmd += [f"--include-tags={run.include_tags}"]
    if run.exclude_tags:
        cmd += [f"--exclude-tags={run.exclude_tags}"]
    if run.platform == "web":
        cmd += ["-p", "web"] + (["--headless"] if run.headless else [])
        if st.maestro_web_screen_size:
            cmd += ["--screen-size", st.maestro_web_screen_size]
    flows = json.loads(run.flows_json or "[]")
    # Nothing picked: the default suite (config.yaml), or the web/ wrappers on web, as the suite README does
    cmd += flows or (["web"] if run.platform == "web" else ["."])
    return cmd


def _update(run_id: int, **fields) -> Run:
    with session() as s:
        r = s.get(Run, run_id)
        for k, v in fields.items():
            setattr(r, k, v)
        s.add(r)
        s.commit()
        s.refresh(r)
        return r


def _emit(run: Run, type: str, message: str = "", level: str = "info", **data) -> None:
    bus.emit(run.job_id, type, message, step=run.source if run.source != "manual" else None, level=level,
             status=data.get("status"), data={"run_id": run.id, **data})


def maestro_log_error(log: Path) -> str | None:
    """First error Maestro logged (e.g. its device driver failing to start), with a hint for known ones."""
    try:
        lines = log.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for i, line in enumerate(lines):
        if "[ERROR]" in line:
            detail = next((l.strip() for l in lines[i + 1 : i + 4] if l.strip() and not l.strip().startswith("at ")), "")
            msg = (detail or line.split("[ERROR]", 1)[1]).strip()
            if "Device server died" in msg or "UNAVAILABLE" in msg:
                msg += ("\n\nMaestro's driver could not start on the device (Test Pilot already retried once). Close Maestro Studio "
                        "if it is connected to this device (both use the same driver), then run again; if it keeps failing, "
                        "restart the emulator, and check that the Mac isn't out of local "
                        "ports (netstat -an -p tcp | grep -c TIME_WAIT should be in the hundreds, not ~16000).")
            return msg[:1500]
    return None


BROWSER_LOST = ("browser has closed the connection", "not connected to DevTools", "chrome not reachable")


def browser_lost(log: Path) -> bool:
    """Headless Chrome went away mid-run. Admin actions change only what differs, so running them again is safe."""
    try:
        text = log.read_text(errors="replace")
    except OSError:
        return False
    return any(s in text for s in BROWSER_LOST)


def driver_died_before_start(log: Path) -> bool:
    """Maestro's device driver died before any command ran, so a retry is safe (nothing happened in the app)."""
    try:
        text = log.read_text(errors="replace")
    except OSError:
        return False
    died = "DeviceServerDiedException" in text or "Device server died" in text
    return died and "onCommandFinished" not in text and "onCommandStart" not in text


async def _evidence_report(suite: Path, out: Path) -> None:
    script = suite / "make_evidence_report.py"
    if not script.exists() or not (out / "evidence").exists():
        return
    rep = await asyncio.create_subprocess_exec(
        shutil.which("python3") or sys.executable, "-I", str(script), str(out),
        cwd=str(suite), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    rep_out, _ = await rep.communicate()
    (out / "evidence-report.txt").write_bytes(rep_out or b"")


class RunManager:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._procs: dict[int, asyncio.subprocess.Process] = {}
        self._tasks: dict[int, asyncio.Task] = {}
        self._cancelled: set[int] = set()
        self._admin_users: dict[str, int] = defaultdict(int)  # admin URL -> runs and steps that still need its settings
        self._admin_back: dict[str, asyncio.Task] = {}  # admin URL -> putting its settings back

    def _bind_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if getattr(self, "_loop", None) is not loop:  # locks belong to one event loop (tests start several)
            self._loop, self._locks = loop, defaultdict(asyncio.Lock)
            self._tasks.clear(), self._procs.clear(), self._cancelled.clear()
            self._admin_users.clear(), self._admin_back.clear()

    def start(self, run_id: int) -> asyncio.Task:
        self._bind_loop()
        t = asyncio.create_task(self._run(run_id))
        self._tasks[run_id] = t
        return t

    def cancel(self, run_id: int) -> bool:
        self._cancelled.add(run_id)
        proc = self._procs.get(run_id)
        if proc and proc.returncode is None:
            proc.terminate()
            return True
        t = self._tasks.get(run_id)
        return bool(t and not t.done())

    def device_busy(self, device_id: str) -> bool:
        """A run is using (or waiting for) this device."""
        lock = self._locks.get(device_id)
        return bool(lock and lock.locked())

    def is_active(self, run_id: int) -> bool:
        t = self._tasks.get(run_id)
        return bool(t and not t.done())

    async def _run(self, run_id: int) -> Run:
        with session() as s:
            run = s.get(Run, run_id)
            job = s.get(Job, run.job_id)
            web_url = next((i.url for i in s.exec(select(Input).where(Input.job_id == run.job_id, Input.kind == "web_url"))), None)
        if web_url and get_settings().is_web_app(job.app):
            url, web_url = web_url, panel_url(web_url)  # tests the panel itself: only waits its turn for it
        else:
            url = run.admin_url or admin_setup.job_url(run.job_id)
        with self.admin_hold(url, run):
            return await self._run_locked(run_id, run, job, web_url, url)

    async def _run_locked(self, run_id: int, run: Run, job: Job, web_url: str | None, url: str | None) -> Run:
        label = f"{PLATFORM_LABEL.get(run.platform, run.platform)} ({run.device_name or run.device_id})"
        lock = self._locks[run.device_id]
        if lock.locked():
            _emit(run, "run.status", f"Run {run.id} queued: another run is using {label}", status="queued")
        admin_lock = self._locks[f"admin:{admin_setup.norm_url(url)}"] if url else contextlib.nullcontext()
        if url and admin_lock.locked():
            _emit(run, "run.status", f"Run {run.id} queued: another run is using this admin panel's settings", status="queued")
        try:
            async with admin_lock, lock:
                if run_id in self._cancelled:
                    return _update(run_id, status="cancelled", ended_at=now())
                with held():
                    return await self._execute(run_id, job, web_url, label, url)
        except Exception as e:  # noqa: BLE001  keep the server up; the run shows the error
            run = _update(run_id, status="error", error=f"{type(e).__name__}: {e}", ended_at=now())
            _emit(run, "run.finished", f"Run {run.id} on {label} could not run: {e}", level="error", status="error")
            return run
        finally:
            self._procs.pop(run_id, None)
            self._cancelled.discard(run_id)

    async def _execute(self, run_id: int, job: Job, web_url: str | None, label: str, url: str | None = None) -> Run:
        from app.maestro.live import device_lock
        with session() as s:
            device_id = s.get(Run, run_id).device_id
        while device_lock(device_id).locked():  # the AI is looking at this device (steps 6-7): a few seconds
            await asyncio.sleep(1)
        run = _update(run_id, status="running", started_at=now())
        out = run_dir(run)
        _update(run_id, report_dir=str(out))
        if not maestro_bin():
            raise RuntimeError("Maestro CLI not found. Install it: curl -Ls https://get.maestro.mobile.dev | bash")

        if run.install_build and run.platform in ("ios", "android"):
            b = build_for(run.job_id, run.platform)
            if b:
                _emit(run, "log", f"Checking the {PLATFORM_LABEL[run.platform]} build on {label}")
                installed = await asyncio.to_thread(devices.install_build, run.platform, run.device_id, b[0], b[1], run.app_id)
                _emit(run, "log", f"Installed {b[0].name} on {label}" if installed else f"{label} already has this build")
        if run.platform == "android" and run.app_id:
            # Android 13+ asks for notifications on first launch; the prompt covers the login and home screens
            await asyncio.to_thread(devices.grant_notifications, run.device_id, run.app_id)

        cwd = suite_for(run)
        files = json.loads(run.flows_json or "[]")
        if not get_settings().is_web_app(job.app):
            err = await self._admin_setup(run, cwd, files, url, out)
            cancelled = run_id in self._cancelled
            if err or cancelled:
                run = _update(run_id, status="cancelled" if cancelled else "error", ended_at=now(), error=None if cancelled else err)
                _emit(run, "run.finished", f"Run {run.id} on {label}: " + ("cancelled" if cancelled else err),
                      level="warn" if cancelled else "error", status=run.status, passed=0, failed=0)
                return run
        if run.suite_dir and files:  # Test Pilot's flows: each gets its own test data, in a copy of the suite
            from app.maestro import testdata

            per, missing = testdata.take(job.environment, cwd, files, run.id)
            for f, miss in missing.items():
                if miss:
                    _emit(run, "log", f"{f} needs {', '.join(miss)}, which {'has' if len(miss) == 1 else 'have'} no "
                          f"test data for {job.environment}: Maestro types 'undefined'. Set it on the Runs tab (Test data).",
                          level="warn")
            cwd = await asyncio.to_thread(testdata.run_copy, cwd, out / "suite", per)
            (out / "testdata.json").write_text(json.dumps(per, indent=2))
        cmd = build_command(run, out, web_url)
        (out / "command.txt").write_text(" ".join(c if " " not in c else f"'{c}'" for c in cmd) + "\n")
        n_flows = len(json.loads(run.flows_json or "[]")) or None
        _emit(run, "run.status", f"Run {run.id} started on {label}" + (f": {n_flows} flow(s)" if n_flows else ": default suite"),
              status="running", platform=run.platform, device=run.device_name)

        for attempt in range(DRIVER_RETRIES + 1):
            returncode, stdout_tail = await self._maestro(run_id, run, cmd, out, n_flows, cwd)
            log = out / "evidence" / "maestro.log"
            if run_id in self._cancelled or attempt == DRIVER_RETRIES or not driver_died_before_start(log):
                break
            _emit(run, "log", f"Maestro's driver didn't start on {label}; restarting it and trying again", level="warn")
            shutil.rmtree(out / "evidence.attempt1", ignore_errors=True)
            (out / "evidence").rename(out / "evidence.attempt1")
            for f in ("report.html", "maestro-output.txt"):
                (out / f).unlink(missing_ok=True)
            await asyncio.to_thread(devices.reset_maestro_driver, run.platform, run.device_id)

        cancelled = run_id in self._cancelled
        # evidence.html with the suite's own script (unchanged), then results from commands.json
        await _evidence_report(suite_for(run), out)
        results = parse_run(out)
        with session() as s:
            for r in results:
                s.add(RunResult(run_id=run_id, **r))
            s.commit()
        passed = sum(1 for r in results if r["status"] == "passed")
        failed = len(results) - passed
        if cancelled:
            status, err = "cancelled", None
        elif results:
            status, err = ("passed" if failed == 0 and returncode == 0 else "failed"), None
        else:
            status = "error"
            err = maestro_log_error(out / "evidence" / "maestro.log") or (
                "\n".join(l for l in stdout_tail if l.strip())[-1500:] or f"maestro exited with code {returncode}")
        run = _update(run_id, status=status, passed=passed, failed=failed, exit_code=returncode, error=err, ended_at=now())
        summary = (f"Run {run.id} on {label}: " +
                   ("cancelled" if cancelled else f"{passed} passed, {failed} failed" if results else "Maestro did not run any flow"))
        _emit(run, "run.finished", summary, level="info" if status == "passed" else "warn" if status in ("failed", "cancelled") else "error",
              status=status, passed=passed, failed=failed, has_evidence=(out / "evidence.html").exists())
        return run

    # ------------------------------------------------------------ admin settings
    @contextlib.contextmanager
    def admin_hold(self, url: str | None, run: Run | None = None):
        """Keeps the settings of this admin panel as they are while held (a run; step 7 between its runs). When the
        last holder leaves, what was changed is put back, on its own so nobody waits for it."""
        if not url:
            yield
            return
        self._bind_loop()  # before counting: a first run on a new loop would clear the count
        key = admin_setup.norm_url(url)
        self._admin_users[key] += 1
        try:
            yield
        finally:
            self._admin_users[key] -= 1
            if not self._admin_users[key] and admin_setup.changed(admin_setup.load(key)):
                out = run_dir(run) / "admin-back" if run else None
                self._admin_back[key] = asyncio.create_task(self.admin_put_back(key, out, run))

    def admin_busy(self, url: str) -> bool:
        key = admin_setup.norm_url(url)
        back = self._admin_back.get(key)
        return bool(self._admin_users.get(key) or (back and not back.done()))

    async def put_back_now(self, url: str) -> str | None:
        """The Put back button."""
        self._bind_loop()
        key = admin_setup.norm_url(url)
        self._admin_back[key] = asyncio.create_task(self.admin_put_back(key))
        return await asyncio.shield(self._admin_back[key])

    async def admin_put_back(self, url: str, out: Path | None = None, run: Run | None = None) -> str | None:
        """Sets everything Test Pilot changed in this panel to its normal value. Returns why it couldn't, or None."""
        key = admin_setup.norm_url(url)
        out = out or get_settings().data_dir / "admin_settings" / "put-back" / datetime.now().strftime("%Y%m%d-%H%M%S")
        async with self._locks[f"admin:{key}"]:
            if self._admin_users[key]:  # a run came in meanwhile: it sets what it needs, and puts back after
                return None
            if not (back := admin_setup.plan(key, {})):
                return None
            with held():
                err, _ = await self._admin_apply(key, back, out, "Put admin settings back")
            if not err:
                admin_setup.settled(key)
            if run:
                _emit(run, "log", f"Admin settings back to normal: {admin_setup.describe(back)}" if not err else
                      f"The admin settings could not be put back ({err}). They are still changed: {admin_setup.describe(back)} "
                      "is normal. Use Put back on the Flows tab, or set them by hand.", level="info" if not err else "error")
            return err

    async def _admin_setup(self, run: Run, root: Path, files: list[str], url: str | None, out: Path) -> str | None:
        """Sets what the run's flows need, then closes the app so it starts with it. Returns why it couldn't, or None."""
        needs, problems = admin_setup.flows_needs(root, files) if files else ({}, [])
        why = admin_setup.blocker(url, needs, problems)
        if why:
            _update(run.id, admin_json=json.dumps({"status": "failed", "needs": admin_setup.describe(needs), "error": why}))
            return f"Admin settings not ready, so the app test did not run. {why}"
        if not url:
            return None
        todo = admin_setup.plan(url, needs)
        info = {"status": "ready", "needs": admin_setup.describe(needs), "applied": admin_setup.describe(todo)}
        if todo:
            _update(run.id, admin_json=json.dumps({**info, "status": "running"}))
            _emit(run, "run.status", f"Run {run.id}: admin setup in a browser first: {info['applied']}", status="running")
            t0 = time.monotonic()
            err, shot = await self._admin_apply(url, todo, out / "admin", "Admin setup", run.id)
            info["seconds"] = round(time.monotonic() - t0)
            if err:
                info.update(status="failed", error=err, shot=shot.relative_to(out).as_posix() if shot else None)
                _update(run.id, admin_json=json.dumps(info))
                return f"Admin setup failed, so the app test did not run. {err}"
            _emit(run, "log", f"Admin settings set in {info['seconds']}s: {info['applied']}")
        if needs or todo:
            _update(run.id, admin_json=json.dumps(info))
        if run.platform != "web" and run.app_id:  # the app reads the settings when it starts (web: a fresh browser)
            await asyncio.to_thread(devices.stop_app, run.platform, run.device_id, run.app_id)
        return None

    async def _admin_apply(self, url: str, changes: admin_setup.Needs, out: Path, title: str,
                           run_id: int | None = None) -> tuple[str | None, Path | None]:
        """One headless browser session that logs in and applies the changes. Returns (what failed, its screenshot)."""
        exe = maestro_bin()
        if not exe:
            return "Maestro CLI not found", None
        shutil.rmtree(out, ignore_errors=True)
        suite = await asyncio.to_thread(admin_setup.build_suite, out / "suite", changes, url, title)
        env = {**os.environ, "PATH": f"{Path.home() / '.maestro' / 'bin'}:{os.environ.get('PATH', '')}"}
        limit = ADMIN_LIMIT_S[0] + ADMIN_LIMIT_S[1] * len(changes)
        admin_setup.mark(url, changes, unknown=True)
        for attempt in range(DRIVER_RETRIES + 1):
            with (out / "maestro-output.txt").open("wb") as log:
                proc = await asyncio.create_subprocess_exec(*admin_setup.build_command(exe, out), cwd=str(suite), env=env,
                                                            stdout=log, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
                if run_id is not None:
                    self._procs[run_id] = proc
                try:
                    code = await asyncio.wait_for(proc.wait(), limit)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)  # its own group: the browser goes too
                    await proc.wait()
                    return f"The browser did not finish in {limit // 60} minutes", None
            if run_id in self._cancelled or attempt == DRIVER_RETRIES or not (
                    driver_died_before_start(out / "evidence" / "maestro.log") or browser_lost(out / "evidence" / "maestro.log")):
                break
            shutil.rmtree(out / "evidence", ignore_errors=True)
        await _evidence_report(suite, out)
        res = next(iter(parse_run(out)), None)
        if code == 0 and res and res["status"] == "passed":
            admin_setup.mark(url, changes)
            return None, None
        if run_id in self._cancelled:
            return "Cancelled", None
        if not res:
            tail = (out / "maestro-output.txt").read_text(errors="replace").strip()[-400:]
            return maestro_log_error(out / "evidence" / "maestro.log") or tail or f"maestro exited with code {code}", None
        shot = Path(res["screenshot_path"]) if res["screenshot_path"] else None
        return f"{res['error'] or 'A step failed'} ({res['failed_step'] or 'unknown step'})"[:600], shot

    async def _maestro(self, run_id: int, run: Run, cmd: list[str], out: Path, n_flows: int | None, cwd: Path | None = None) -> tuple[int | None, list[str]]:
        """One `maestro test` process: streams flow results and live steps as events. Returns (exit code, last output lines)."""
        env = {**os.environ, "PATH": f"{Path.home() / '.maestro' / 'bin'}:{os.environ.get('PATH', '')}"}
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=str(cwd or suite_for(run)), env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        self._procs[run_id] = proc
        follower = LogFollower(out / "evidence" / "maestro.log")
        done_flows = {"passed": 0, "failed": 0}
        stdout_tail: list[str] = []

        async def read_stdout():
            with (out / "maestro-output.txt").open("w") as log:
                assert proc.stdout
                async for raw in proc.stdout:
                    line = raw.decode(errors="replace").rstrip()
                    log.write(line + "\n")
                    log.flush()
                    stdout_tail.append(line)
                    del stdout_tail[:-40]
                    summary = parse_summary(line)
                    if summary and summary["status"] in done_flows:
                        done_flows[summary["status"]] += 1
                        n = sum(done_flows.values())
                        of = f" of {n_flows}" if n_flows else ""
                        _emit(run, "run.flow", f"Flow {n}{of} {summary['status']} on {PLATFORM_LABEL.get(run.platform)}: {summary['name']}",
                              level="info" if summary["status"] == "passed" else "warn", status=summary["status"],
                              flow=summary["name"], seconds=summary["seconds"], error=summary["error"])

        def push(events):
            for ev in events:
                if ev.kind == "flow":
                    _emit(run, "run.step", "", flow=ev.flow, kind="flow", status="running")
                else:
                    _emit(run, "run.step", "", flow=ev.flow, kind="step", text=ev.text, status=ev.status,
                          depth=ev.depth, error=ev.error)

        reader = asyncio.create_task(read_stdout())
        while proc.returncode is None:
            push(follower.poll())
            try:
                await asyncio.wait_for(proc.wait(), POLL_S)
            except asyncio.TimeoutError:
                pass
        await reader
        push(follower.poll())

        return proc.returncode, stdout_tail


runs = RunManager()


def recover_interrupted_runs() -> None:
    with session() as s:
        for r in s.exec(select(Run).where(Run.status.in_(["queued", "running"]))).all():
            r.status, r.error, r.ended_at = "error", "Test Pilot was stopped during this run", now()
            s.add(r)
        s.commit()
