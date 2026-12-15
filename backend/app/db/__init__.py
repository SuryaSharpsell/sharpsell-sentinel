from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import event, inspect, text
from sqlmodel import Session, SQLModel, create_engine

from app.config import get_settings
from app.db import models  # noqa: F401  (registers tables)

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        s = get_settings()
        _engine = create_engine(
            f"sqlite:///{s.db_path}", connect_args={"check_same_thread": False}
        )

        @event.listens_for(_engine, "connect")
        def _pragmas(conn, _):  # WAL so the UI can read while the pipeline writes
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        SQLModel.metadata.create_all(_engine)
        _add_missing_columns(_engine)
        _retire_steps(_engine)
    return _engine


def _retire_steps(engine) -> None:
    """Step 8 (Run suite) became part of step 7: drop older jobs' rows for it and renumber the report step."""
    with engine.begin() as conn:
        if "jobstep" not in inspect(engine).get_table_names():
            return
        conn.execute(text("DELETE FROM jobstep WHERE step_key = 's8_run'"))
        conn.execute(text('UPDATE jobstep SET "order" = 8 WHERE step_key = \'s9_report\''))
        if "job" in inspect(engine).get_table_names():
            conn.execute(text("UPDATE job SET current_step = 's9_report' WHERE current_step = 's8_run'"))


def _add_missing_columns(engine) -> None:
    """create_all makes new tables but leaves old ones alone: add columns that newer versions defined, so an
    existing database (data/sentinel.db, or testpilot.db from before the rename) keeps working. Only adds; never drops or changes a column."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = col.type.compile(engine.dialect)
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                clause = f" DEFAULT {int(default) if isinstance(default, bool) else repr(default)}" if default is not None else ""
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}{clause}'))


def reset_engine() -> None:
    """Used by tests to point at a fresh database."""
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None


@contextmanager
def session() -> Iterator[Session]:
    with Session(get_engine(), expire_on_commit=False) as s:
        yield s
