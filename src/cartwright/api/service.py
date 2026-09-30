"""What the endpoints share: the manager, the store, the clock and the tick loop.

The manager is not thread safe. Everything that touches it runs on the event loop thread: the
endpoints are ``async`` and the tick loop is a task on the same loop.
"""

from __future__ import annotations

import asyncio
import hmac
import time
from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, Request

from cartwright.api.links import EventFeed, RobotLinks
from cartwright.api.views import block_view, robot_view
from cartwright.events import Event
from cartwright.fleet import FleetManager, Outbound
from cartwright.logging import get_logger
from cartwright.metrics import FleetMetrics, sync_counter
from cartwright.store import SqliteStore
from cartwright.tasks import TaskState

if TYPE_CHECKING:
    from cartwright.api.auth import KeyBook
    from cartwright.wms import WebhookDispatcher

log = get_logger("api")

STALE_AFTER_TICKS = 5
"""The loop counts as stalled after this many missed ticks."""


class Service:
    def __init__(
        self,
        manager: FleetManager,
        *,
        store: SqliteStore | None = None,
        clock: Callable[[], float] = time.time,
        dev: bool = False,
        robot_token: str | None = None,
        webhooks: WebhookDispatcher | None = None,
    ) -> None:
        self.manager = manager
        self.store = store
        self.keys: KeyBook | None = None
        self.clock = clock
        self.dev = dev
        self.robot_token = robot_token
        self.webhooks = webhooks
        self.links = RobotLinks()
        self.feed = EventFeed()
        self.step_hooks: list[Callable[[list[Outbound], float], None]] = []
        """Called after every tick with what the manager sent and the time of the tick."""
        manager.bus.subscribe(Event, self.feed.record)
        self.metrics = FleetMetrics(manager)
        self._register_link_metrics()
        if webhooks is not None:
            self._register_webhook_metrics(webhooks)
        self.expects_ticks = False
        self._saved_blockages = manager.blockages.active()
        self.last_tick_at: float | None = None
        self.last_tick_error: str | None = None

    # -- the tick loop ------------------------------------------------------------------------

    async def step(self, now_s: float | None = None) -> list[Outbound]:
        """Run one manager tick and return what it wants sent."""
        now = self.clock() if now_s is None else now_s
        out = self.manager.tick(now)
        self.last_tick_at = now
        self.persist_blockages()
        await self.links.send(out)
        for hook in self.step_hooks:
            hook(out, now)
        await self.feed.flush(self.snapshot)
        return out

    def persist_blockages(self) -> None:
        """Save the closed nodes if they changed since they were last saved."""
        active = self.manager.blockages.active()
        if self.store is None or active == self._saved_blockages:
            return
        self.store.save_blockages(active)
        self._saved_blockages = active

    def _register_link_metrics(self) -> None:
        registry = self.metrics.registry
        links = registry.gauge("cartwright_robot_links", "Robots with an open WebSocket link.")
        watchers = registry.gauge(
            "cartwright_dashboard_clients", "Dashboards watching the live feed."
        )
        undelivered = registry.counter(
            "cartwright_undelivered_messages_total", "Messages for robots that had no link."
        )

        def collect() -> None:
            links.set(len(self.links.connected()))
            watchers.set(self.feed.clients)
            sync_counter(undelivered, self.links.undelivered)

        registry.on_collect(collect)

    def _register_webhook_metrics(self, webhooks: WebhookDispatcher) -> None:
        registry = self.metrics.registry
        attempts = registry.counter(
            "cartwright_webhook_attempts_total", "Webhook attempts by outcome.", ["outcome"]
        )
        queue = registry.gauge(
            "cartwright_webhook_queue", "Webhook messages waiting or given up.", ["state"]
        )
        for outcome in ("delivered", "retried", "dead"):
            attempts.touch(outcome=outcome)

        def collect() -> None:
            sync_counter(attempts, webhooks.delivered, outcome="delivered")
            sync_counter(attempts, webhooks.retried, outcome="retried")
            sync_counter(attempts, webhooks.dead, outcome="dead")
            for state, count in webhooks.queue.counts().items():
                queue.set(count, state=state)

        registry.on_collect(collect)

    def snapshot(self) -> dict[str, Any]:
        """The whole fleet at a glance, as pushed to dashboards after every tick."""
        manager = self.manager
        counts = Counter(task.state.value for task in manager.tasks())
        return {
            "type": "snapshot",
            "tick": manager.ticks,
            "now_s": manager.now_s,
            "robots": [robot_view(manager, r).model_dump() for r in manager.registry.records()],
            "tasks": {state.value: counts.get(state.value, 0) for state in TaskState},
            "blocks": [block_view(b).model_dump() for b in manager.blockages.active()],
        }

    def accepts_robot(self, token: str | None) -> bool:
        """Whether a robot may open a link with ``token``. Dev mode takes everyone."""
        if self.dev:
            return True
        if not self.robot_token:
            return False
        return hmac.compare_digest((token or "").encode(), self.robot_token.encode())

    async def run(self) -> None:
        """Tick at the configured rate until cancelled. A failing tick is logged, not fatal."""
        interval = self.manager.settings.fleet.tick_s
        loop = asyncio.get_running_loop()
        due = loop.time()
        while True:
            try:
                await self.step()
                self.last_tick_error = None
            except Exception as exc:
                self.last_tick_error = f"{type(exc).__name__}: {exc}"
                log.exception("tick failed")
            due += interval
            delay = due - loop.time()
            if delay < 0:
                due, delay = loop.time(), 0.0
            await asyncio.sleep(delay)

    # -- readiness ----------------------------------------------------------------------------

    def problems(self) -> list[str]:
        """Why the service cannot do its job right now; empty when it can."""
        found: list[str] = []
        if self.store is not None:
            try:
                self.store.ping()
            except Exception as exc:
                found.append(f"store: {exc}")
        if self.expects_ticks:
            interval = self.manager.settings.fleet.tick_s
            if self.last_tick_at is None:
                found.append("tick loop has not run yet")
            elif (age := self.clock() - self.last_tick_at) > STALE_AFTER_TICKS * interval:
                found.append(f"tick loop stalled for {age:.0f}s")
            if self.last_tick_error is not None:
                found.append(f"last tick failed: {self.last_tick_error}")
        return found


def get_service(request: Request) -> Service:
    return request.app.state.service


ServiceDep = Annotated[Service, Depends(get_service)]
