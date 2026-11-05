"""Keeps the Mac awake while a job step or a Maestro run is working: `caffeinate -ims` while anything holds it.

A sleeping Mac pauses the simulator / emulator and the local model, and a run in progress fails or stalls.
caffeinate gets `-w <this pid>`, so it ends with the server even if the server is killed. macOS still sleeps
when the lid closes on battery; caffeinate can't stop that.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
from contextlib import contextmanager

from app.config import get_settings

log = logging.getLogger("testpilot.keepawake")
_lock = threading.Lock()
_holders = 0
_proc: subprocess.Popen | None = None


def _start() -> None:
    global _proc
    exe = shutil.which("caffeinate")
    if not exe or not get_settings().keep_awake:
        return
    try:
        _proc = subprocess.Popen([exe, "-ims", "-w", str(os.getpid())],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        log.warning("caffeinate did not start: %s", e)


def _stop() -> None:
    global _proc
    if _proc and _proc.poll() is None:
        _proc.terminate()
    _proc = None


@contextmanager
def held():
    """The Mac stays awake until the last holder leaves."""
    global _holders
    with _lock:
        _holders += 1
        if _holders == 1:
            _start()
    try:
        yield
    finally:
        with _lock:
            _holders -= 1
            if _holders == 0:
                _stop()


def active() -> bool:
    return _proc is not None and _proc.poll() is None
