"""Assemble a running service from settings: map, manager, store, webhooks and the API."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI

import cartwright
from cartwright.api import create_app
from cartwright.config import Settings
from cartwright.events import EventBus
from cartwright.fleet import FleetManager
from cartwright.logging import get_logger
from cartwright.map import Warehouse, load_warehouse
from cartwright.sim import LiveSimulation, SimOptions
from cartwright.store import SqliteStore
from cartwright.wms import RetryPolicy, SqliteOutbox, WebhookDispatcher, WebhookSender

log = get_logger("server")

BUNDLED_MAPS = (Path.cwd() / "maps", Path(cartwright.__file__).resolve().parent / "maps")
"""Where a bare map name such as ``demo-dc`` is looked up: the working directory, then the wheel."""


class MapNotFound(FileNotFoundError):
    pass


def find_map(spec: str | Path) -> Path:
    """A map file given as a path, or by the name of a bundled map."""
    path = Path(spec)
    if path.is_file():
        return path
    for folder in BUNDLED_MAPS:
        for candidate in (folder / f"{spec}.yaml", folder / str(spec)):
            if candidate.is_file():
                return candidate
    raise MapNotFound(f"no map file or bundled map named {str(spec)!r}")


def load_map(spec: str | Path) -> Warehouse:
    return load_warehouse(find_map(spec))


def build_app(
    settings: Settings,
    wh: Warehouse,
    *,
    dev: bool = False,
    robot_token: str | None = None,
    simulate: SimOptions | None = None,
    clock: Callable[[], float] = time.time,
    tick_loop: bool = True,
) -> FastAPI:
    """The service as ``cartwright serve`` runs it.

    Tasks that were unfinished when the last process stopped go back to the queue. With
    ``simulate`` a set of simulated robots is attached, which is what ``cartwright sim`` does.
    """
    manager = FleetManager(wh, settings, bus=EventBus())
    store = SqliteStore(settings.store.path)
    store.attach(manager)
    webhooks = _webhooks(settings, store)
    summary = store.recover(manager)
    log.info(
        "store opened",
        extra={
            "data": {
                "path": settings.store.path,
                "tasks": summary.loaded,
                "requeued": len(summary.requeued),
                "dropped": len(summary.dropped),
                "blockages": summary.blockages,
            }
        },
    )
    app = create_app(
        manager,
        store=store,
        dev=dev,
        tick_loop=tick_loop,
        clock=clock,
        robot_token=robot_token,
        webhooks=webhooks,
    )
    if simulate is not None:
        app.state.service.step_hooks.append(LiveSimulation(manager, simulate).after_step)
    return app


def _webhooks(settings: Settings, store: SqliteStore) -> WebhookDispatcher | None:
    wms = settings.wms
    if wms.webhook_url is None or wms.secret is None:
        return None
    outbox = SqliteOutbox(store)
    outbox.install()
    policy = RetryPolicy(
        max_retries=wms.max_retries, base_delay_s=wms.base_delay_s, max_delay_s=wms.max_delay_s
    )
    sender = WebhookSender(wms.webhook_url, wms.secret, timeout_s=wms.timeout_s)
    return WebhookDispatcher(outbox, sender, policy=policy)
