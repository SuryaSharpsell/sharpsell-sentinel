"""Event bus: every event is saved to the `events` table, then pushed to live WebSocket subscribers.

Safe to call `emit` from the event loop or from worker threads (steps run blocking work in threads).
"""
from __future__ import annotations

import asyncio
import json
import threading
from collections import defaultdict
from typing import Any

from app.db import session
from app.db.models import Event


def event_to_dict(e: Event) -> dict[str, Any]:
    return {
        "id": e.id,
        "job_id": e.job_id,
        "type": e.type,
        "step": e.step,
        "status": e.status,
        "level": e.level,
        "message": e.message,
        "data": json.loads(e.data_json) if e.data_json else None,
        "at": e.created_at.isoformat(),
    }


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, job_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        with self._lock:
            self._subs[job_id].add(q)
        return q

    def unsubscribe(self, job_id: str, q: asyncio.Queue) -> None:
        with self._lock:
            self._subs[job_id].discard(q)

    def emit(
        self,
        job_id: str,
        type: str,
        message: str = "",
        *,
        step: str | None = None,
        status: str | None = None,
        level: str = "info",
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with session() as s:
            ev = Event(
                job_id=job_id,
                type=type,
                step=step,
                status=status,
                level=level,
                message=message,
                data_json=json.dumps(data) if data is not None else None,
            )
            s.add(ev)
            s.commit()
            s.refresh(ev)
            payload = event_to_dict(ev)
        self._publish(job_id, payload)
        return payload

    def _publish(self, job_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            queues = list(self._subs.get(job_id, ()))
        if not queues:
            return
        loop = self._loop
        for q in queues:
            if loop is None:
                continue
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                _put(q, payload)
            else:
                loop.call_soon_threadsafe(_put, q, payload)


def _put(q: asyncio.Queue, payload: dict[str, Any]) -> None:
    try:
        q.put_nowait(payload)
    except asyncio.QueueFull:  # slow client: drop; it will catch up via replay on reconnect
        pass


bus = EventBus()
