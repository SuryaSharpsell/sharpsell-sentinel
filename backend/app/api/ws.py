from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlmodel import select

from app.db import session
from app.db.models import Event, Job
from app.events import bus, event_to_dict

router = APIRouter()


@router.websocket("/ws/jobs/{job_id}")
async def job_events(ws: WebSocket, job_id: str, after: int = 0):
    await ws.accept()
    with session() as s:
        if not s.get(Job, job_id):
            await ws.close(code=4404)
            return
    # Subscribe first, then replay, so nothing emitted in between is lost (duplicates are skipped by id).
    q = bus.subscribe(job_id)
    last = after
    try:
        with session() as s:
            missed = s.exec(select(Event).where(Event.job_id == job_id, Event.id > after).order_by(Event.id)).all()
        for e in missed:
            await ws.send_json(event_to_dict(e))
            last = e.id
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=20)
            except asyncio.TimeoutError:
                await ws.send_json({"type": "ping"})
                continue
            if ev["id"] <= last:
                continue
            await ws.send_json(ev)
            last = ev["id"]
    except WebSocketDisconnect:
        pass
    finally:
        bus.unsubscribe(job_id, q)
