"""The fix queue: "Fix with AI" on any failed flow in any run (a job's Runs tab, the Suite page).

One item at a time, on the device the failure happened on, in the flow's own job's draft suite (the shared suite
is rebuilt from those, so a fix reaches it on the next rebuild). Same rules as step 7's failures:
1. Run the flow on its own first. A pass means the failure didn't reproduce (flaky, or a flow before it in the
   run left the app on the wrong screen): nothing is changed.
2. Still failing: the AI fixes it (step 7's fixer, lint, end-state guard, missing-ID and give-up rules), and a
   fixed flow must pass [flows] passes runs in a row on its own.
3. If it can't be fixed, the flow file is put back as it was and the item says why (cause and reason). The
   flow's state is left alone, so a blocked fix never drops a flow from the suite unseen.
An item waits while its job's pipeline runs (step 7 may be using the same flow).
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from sqlmodel import select

from app.config import get_settings
from app.db import session
from app.db.models import Flow, FixItem, Job, now
from app.engine.context import Cancelled, StepContext, StepError
from app.events import bus

log = logging.getLogger("testpilot.fixer")
OPEN = ("queued", "running")
STEP = "fix"  # the events' step: shown in the job's activity


def save(item: FixItem, **fields) -> FixItem:
    with session() as s:
        row = s.get(FixItem, item.id)
        for k, v in fields.items():
            setattr(row, k, v)
        row.updated_at = now()
        s.add(row)
        s.commit()
        s.refresh(row)
    bus.emit(row.job_id, "fix.state", f"Fix {row.id} ({row.tc_id}, {row.platform}): {row.status}", step=STEP,
             status=row.status, data={"fix_id": row.id, "flow_id": row.flow_id, "status": row.status})
    return row


class FixQueue:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._flags: dict[int, object] = {}

    def kick(self) -> None:
        """Starts the worker if it isn't running (it stops when nothing it can do is queued)."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    def cancel(self, item_id: int) -> bool:
        with session() as s:
            item = s.get(FixItem, item_id)
        if item is None or item.status not in OPEN:
            return False
        if item.status == "queued":
            save(item, status="cancelled", reason="Cancelled before it started")
            return True
        flag = self._flags.get(item_id)
        if flag is not None:
            flag.set()
        return True

    def _next(self) -> FixItem | None:
        from app.engine.pipeline import pipeline

        with session() as s:
            queued = s.exec(select(FixItem).where(FixItem.status == "queued").order_by(FixItem.id)).all()
        return next((i for i in queued if not pipeline.is_running(i.job_id)), None)

    async def _loop(self) -> None:
        while True:
            item = self._next()
            if item is None:
                return
            try:
                await work(item, self._flags)
            except Exception as e:  # noqa: BLE001  (one bad item must not stop the queue)
                log.exception("fix %s failed", item.id)
                save(item, status="error", reason=str(e)[:500])


fixes = FixQueue()


def recover() -> None:
    """At startup: a fix that was running when the server stopped goes back in the queue (its flow file may be
    half-fixed, but a re-run on its own sorts that out the same way)."""
    with session() as s:
        for row in s.exec(select(FixItem).where(FixItem.status == "running")).all():
            row.status, row.updated_at = "queued", now()
            s.add(row)
        s.commit()


async def work(item: FixItem, flags: dict) -> None:
    import threading

    from app.engine.steps.s7_verify import Track, _ids_in_code, end_checks, settle
    from app.engine.steps.s6_write_flows import save_flow
    from app.maestro import admin_setup, devices
    from app.maestro.runner import PLATFORM_LABEL, runs
    from app.maestro.workspace import flow_cases, suite_root

    with session() as s:
        st = get_settings().for_app(s.get(Job, item.job_id).app)
    flag = threading.Event()
    flags[item.id] = flag
    item = save(item, status="running")
    ctx = StepContext(job_id=item.job_id, step_key=STEP, settings=st, cancel_flag=flag)
    with session() as s:
        f = s.get(Flow, item.flow_id)
    root = suite_root(st, item.job_id)
    c = next((x for x in flow_cases(item.job_id, latest_ok=True) if x["tc_id"] == f.tc_id), None)
    if f is None or c is None or not (root / f.path).exists():
        save(item, status="error", reason="The flow or its test case isn't in its job any more")
        return
    p = item.platform
    if p == "web":
        dev = {"id": "chromium", "name": "Chrome (Maestro)", "platform": "web"}
    else:
        dev = next((d for d in await asyncio.to_thread(devices.list_devices)
                    if d["id"] == item.device_id and d["state"] == "booted"), None)
    if dev is None:
        save(item, status="blocked", cause="environment",
             reason=f"{item.device_name or item.device_id} isn't running. Boot it, then click Fix with AI again.")
        return
    file = f.web_path if p == "web" else f.path
    if not file:
        save(item, status="error", reason=f"The flow has no {PLATFORM_LABEL.get(p, p)} version")
        return
    original = (root / f.path).read_text()
    before = {"state": f.state, "last_error": f.last_error, "blocked_reason": f.blocked_reason}
    required = {i for i in end_checks(original) if i in _ids_in_code(item.job_id)}
    t = Track(f.id, f.tc_id, p, dev, file, Path(f.path).parts[0], required)
    ctx.log(f"Fix {item.id}: {f.tc_id} failed on {PLATFORM_LABEL.get(p, p)} in run {item.source_run_id}; running it on its own first")
    try:
        with runs.admin_hold(None if st.is_web_app(ctx.job.app) else admin_setup.job_url(item.job_id)):
            await settle(ctx, root, t, c, source="fix")
    except (Cancelled, asyncio.CancelledError, StepError) as e:
        (root / f.path).write_text(original)
        save_flow(_flow(f.id), **before)
        save(item, status="cancelled", tries=t.tries, run_ids_json=json.dumps(t.run_ids),
             reason="Cancelled; the flow is as it was" if not isinstance(e, StepError) else f"Stopped: {e}; the flow is as it was")
        return
    finally:
        flags.pop(item.id, None)
    run_ids = json.dumps(t.run_ids)
    if t.result["status"] == "passed" and t.tries == 0:
        save_flow(_flow(f.id), **before)
        save(item, status="not_reproduced", run_ids_json=run_ids,
             reason="Passed on its own, so nothing was changed: flaky, or a flow before it in that run left the app "
                    "on the wrong screen")
        ctx.log(f"Fix {item.id}: {f.tc_id} passed on its own; not changed")
    elif t.result["status"] == "passed":
        save_flow(_flow(f.id), state="passed", last_error=None, blocked_reason=None)
        save(item, status="fixed", tries=t.tries, run_ids_json=run_ids,
             reason=f"Fixed in {t.tries} tr{'y' if t.tries == 1 else 'ies'}, then passed {t.passes} runs in a row on its own"
                    + ("" if len(c.get("platforms") or []) < 2 else f". Checked on {PLATFORM_LABEL.get(p, p)} only: run its other platforms too"))
        ctx.log(f"Fix {item.id}: {f.tc_id} fixed and passing on {PLATFORM_LABEL.get(p, p)}")
    else:
        (root / f.path).write_text(original)
        save_flow(_flow(f.id), **before)
        save(item, status="blocked", tries=t.tries, run_ids_json=run_ids, cause=t.result.get("cause"),
             reason=(t.result.get("reason") or "")[:600] + " The flow is as it was.")
        ctx.warn(f"Fix {item.id}: {f.tc_id} couldn't be fixed ({t.result.get('cause')}); the flow is as it was")


def _flow(flow_id: int) -> Flow:
    with session() as s:
        return s.get(Flow, flow_id)
