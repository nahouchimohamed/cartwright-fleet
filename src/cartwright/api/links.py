"""The WebSocket connections the service pushes to: robots and live dashboards."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Iterable
from typing import Any

from fastapi import WebSocket

from cartwright.events import Event, event_to_dict
from cartwright.fleet import Outbound
from cartwright.logging import get_logger

log = get_logger("api")

SEND_TIMEOUT_S = 2.0
"""A client that cannot take a message in this time is dropped, so one slow link cannot stall
the tick loop."""


async def send_json(ws: WebSocket, data: Any) -> bool:
    """Send ``data``; False when the socket is closed, broken or too slow."""
    try:
        await asyncio.wait_for(ws.send_json(data), SEND_TIMEOUT_S)
    except Exception:
        return False
    return True


async def close_quietly(ws: WebSocket, code: int, reason: str = "") -> None:
    with contextlib.suppress(Exception):
        await ws.close(code=code, reason=reason)


class RobotLinks:
    """One socket per robot serial. Messages for robots without a socket are dropped."""

    def __init__(self) -> None:
        self._sockets: dict[str, WebSocket] = {}
        self.undelivered = 0

    def attach(self, serial: str, ws: WebSocket) -> WebSocket | None:
        """Register ``ws`` for ``serial``. Returns the socket it replaced, if any."""
        previous = self._sockets.get(serial)
        self._sockets[serial] = ws
        return previous

    def detach(self, serial: str, ws: WebSocket) -> bool:
        """Forget ``ws``. False when a newer connection already took its place."""
        if self._sockets.get(serial) is ws:
            del self._sockets[serial]
            return True
        return False

    def connected(self) -> list[str]:
        return sorted(self._sockets)

    async def send(self, out: Iterable[Outbound]) -> None:
        for message in out:
            ws = self._sockets.get(message.serial)
            if ws is None:
                self.undelivered += 1
            elif not await send_json(ws, message.envelope()):
                self.detach(message.serial, ws)
                self.undelivered += 1
                log.warning("dropped the link to %s: it did not take a message", message.serial)
                await close_quietly(ws, 1011, "too slow")


class EventFeed:
    """What dashboards watch: every event, and a snapshot of the fleet after each tick."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._pending: list[dict[str, Any]] = []

    @property
    def clients(self) -> int:
        return len(self._clients)

    def record(self, event: Event) -> None:
        """Queue an event for the next flush. Nothing is kept while nobody watches."""
        if self._clients:
            self._pending.append({"type": "event", "event": event_to_dict(event)})

    async def join(self, ws: WebSocket, snapshot: dict[str, Any]) -> None:
        self._clients.add(ws)
        if not await send_json(ws, snapshot):
            self._clients.discard(ws)

    def leave(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def flush(self, snapshot: Callable[[], dict[str, Any]]) -> None:
        """Send the queued events and a fresh snapshot to every client."""
        if not self._clients:
            self._pending.clear()
            return
        messages, self._pending = [*self._pending, snapshot()], []
        for ws in sorted(self._clients, key=id):
            for message in messages:
                if not await send_json(ws, message):
                    self._clients.discard(ws)
                    await close_quietly(ws, 1011, "too slow")
                    break
