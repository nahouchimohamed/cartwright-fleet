"""A running API around a manager and simulated robots, driven by the test thread."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient

from cartwright.api import Service, create_app
from cartwright.config import Settings
from cartwright.map import Warehouse
from cartwright.sim import SimFleet
from cartwright.store import SqliteStore
from fleet_helpers import make_fleet


@contextmanager
def running_api(
    wh: Warehouse,
    robots: dict[str, str] | None = None,
    *,
    config: Settings | None = None,
    store: SqliteStore | None = None,
    **options: Any,
) -> Iterator[tuple[TestClient, SimFleet, Service]]:
    """The app is started without its tick loop: the test steps the fleet between requests."""
    fleet, _ = make_fleet(wh, robots or {}, config=config)
    if store is not None:
        store.attach(fleet.manager)
    options.setdefault("tick_loop", False)
    options.setdefault("dev", True)
    app = create_app(fleet.manager, store=store, **options)
    with TestClient(app) as client:
        yield client, fleet, app.state.service


def drain(ws: Any) -> list[dict[str, Any]]:
    """Everything the server pushed so far, in order. A ping marks the end of the batch."""
    ws.send_json({"topic": "ping", "type": "ping"})
    messages = []
    while True:
        message = ws.receive_json()
        if message.get("topic") == "pong" or message.get("type") == "pong":
            return messages
        messages.append(message)
