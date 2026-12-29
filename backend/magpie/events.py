"""
Server-Sent Events: pushes job updates to the window.

Job threads call Broker.publish() from any thread; every open /api/events
stream gets the event. SSE needs no extra dependency (WebSocket would need
uvicorn's optional websockets/wsproto), and the window reads it with fetch()
so it can send the API token header like every other API call.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Callable


class Broker:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish(self, event: dict[str, Any]) -> None:
        """Thread-safe: hand the event to the server's event loop."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._fanout, event)

    def _fanout(self, event: dict[str, Any]) -> None:
        for q in list(self._subs):
            if q.qsize() < 1000:          # a stuck reader just misses updates
                q.put_nowait(event)

    async def stream(self, first: Callable[[], list[dict[str, Any]]],
                     heartbeat: float = 15.0) -> AsyncIterator[str]:
        """SSE text for one client: the current state first, then live events."""
        if self._loop is None:
            self.bind(asyncio.get_running_loop())
        q: asyncio.Queue = asyncio.Queue()
        self._subs.add(q)
        try:
            for ev in first():
                yield _sse(ev)
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), heartbeat)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"            # keeps the connection alive
                    continue
                yield _sse(ev)
        finally:
            self._subs.discard(q)


def _sse(ev: dict[str, Any]) -> str:
    return f"data: {json.dumps(ev, ensure_ascii=True, default=str)}\n\n"
