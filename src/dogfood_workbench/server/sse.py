"""Server-Sent Events (SSE) real-time stream backed by SQLite events.seq.

Because CLI commands run in separate processes from `dogfood serve`, tailing
SQLite WAL `events` by monotonic `seq` reliably streams both CLI and Web events
to every connected browser across macOS, Windows, and Linux.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import Request

from dogfood_workbench.services.context import WorkbenchContext


async def event_stream_generator(
    ctx: WorkbenchContext,
    request: Request,
    *,
    run_id: str | None = None,
    last_event_id: int | None = None,
    poll_interval: float = 0.35,
) -> AsyncIterator[str]:
    cursor = last_event_id if last_event_id is not None else ctx.repo.latest_event_seq()
    heartbeat_ticks = 0

    # Send initial connected frame immediately
    yield f"event: connected\ndata: {json.dumps({'cursor': cursor, 'run_id': run_id})}\n\n"

    while True:
        if await request.is_disconnected():
            break

        events = ctx.repo.list_events(run_id=run_id, after_seq=cursor, limit=100)
        if events:
            for ev in events:
                cursor = ev.seq or cursor
                data_json = json.dumps(ev.model_dump(mode="json"), ensure_ascii=False)
                yield f"id: {cursor}\nevent: {ev.event_type.value}\ndata: {data_json}\n\n"
            heartbeat_ticks = 0
        else:
            heartbeat_ticks += 1
            if heartbeat_ticks >= 40:  # ~14s keepalive comment
                yield ": keepalive\n\n"
                heartbeat_ticks = 0

        await asyncio.sleep(poll_interval)
