from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db import session
from app.db.models import Input, Job
from app.events import bus
from sqlmodel import select


class StepError(Exception):
    """A step failed with a message meant for the user."""


class Cancelled(Exception):
    pass


@dataclass
class StepResult:
    status: str = "done"  # done | waiting | skipped
    summary: str | None = None


@dataclass
class StepContext:
    job_id: str
    step_key: str
    settings: Settings
    cancel_flag: threading.Event = field(default_factory=threading.Event)

    # --- logging -------------------------------------------------------
    def log(self, message: str, level: str = "info", data: dict[str, Any] | None = None) -> None:
        bus.emit(self.job_id, "log", message, step=self.step_key, level=level, data=data)

    def warn(self, message: str, data: dict[str, Any] | None = None) -> None:
        self.log(message, "warn", data)

    def progress(self, message: str, done: int, total: int) -> None:
        bus.emit(
            self.job_id, "step.progress", message, step=self.step_key, data={"done": done, "total": total}
        )

    def check_cancel(self) -> None:
        if self.cancel_flag.is_set():
            raise Cancelled()

    # --- data helpers ----------------------------------------------------
    @property
    def job(self) -> Job:
        with session() as s:
            job = s.get(Job, self.job_id)
            assert job is not None
            return job

    def inputs(self, kind: str | None = None) -> list[Input]:
        with session() as s:
            q = select(Input).where(Input.job_id == self.job_id)
            if kind:
                q = q.where(Input.kind == kind)
            return list(s.exec(q).all())

    @property
    def job_dir(self) -> Path:
        return self.settings.job_dir(self.job_id)

    def artifacts_dir(self, *parts: str) -> Path:
        d = self.job_dir.joinpath("artifacts", *parts)
        d.mkdir(parents=True, exist_ok=True)
        return d
