"""Tell the warehouse system what happened to its tasks.

A state change on a task that came from the WMS (it has an ``external_ref``) becomes a signed
HTTP POST. Delivery is at-least-once: a failed delivery is retried with exponential backoff and
jitter and, when the retries are used up, it is parked as a dead letter. Events of one task are
delivered strictly in order; different tasks do not wait for each other.

The receiver checks ``X-Cartwright-Signature`` (``sha256=`` and the hex HMAC of the raw body)
and drops repeats by ``X-Cartwright-Delivery``, which stays the same across retries.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import random
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import httpx

from cartwright import __version__
from cartwright.events import TaskStateChanged
from cartwright.fleet import FleetManager
from cartwright.logging import get_logger
from cartwright.protocol.headers import format_timestamp
from cartwright.tasks import Task, TaskState

log = get_logger("wms")

SIGNATURE_HEADER = "X-Cartwright-Signature"
DELIVERY_HEADER = "X-Cartwright-Delivery"
EVENT_HEADER = "X-Cartwright-Event"
TASK_STATE_CHANGED = "task.state_changed"

PRUNE_EVERY_S = 3600.0

RETRYABLE_STATUSES = frozenset({408, 425, 429})
"""Client errors that say "try again later". Other 4xx answers will not change on a retry."""


def sign(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify(body: bytes, secret: str, signature: str) -> bool:
    """What a receiver does with a delivery. The comparison takes the same time either way."""
    return hmac.compare_digest(sign(body, secret).encode(), signature.encode())


# -- what is sent -----------------------------------------------------------------------------


def task_event(event: TaskStateChanged, task: Task) -> tuple[str, str, bytes] | None:
    """``(delivery id, event name, body)`` for a change the WMS should hear about, else None.

    The WMS created its tasks and was told so in the answer, so the first ``QUEUED`` is not sent;
    neither is anything about the tasks the manager made up for itself.
    """
    if task.external_ref is None or task.auto or event.old == "NEW":
        return None
    delivery_id = str(uuid.uuid4())
    reason = task.failure_reason if event.new == TaskState.FAILED.value else None
    payload = {
        "delivery_id": delivery_id,
        "event": TASK_STATE_CHANGED,
        "occurred_at": format_timestamp(event.at_s),
        "previous_state": event.old,
        "task": {
            "id": task.id,
            "external_ref": task.external_ref,
            "kind": task.kind.value,
            "state": event.new,
            "priority": task.priority,
            "robot": event.robot,
            "failure_reason": reason,
        },
    }
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return delivery_id, TASK_STATE_CHANGED, body


@dataclass(slots=True)
class Delivery:
    id: int
    delivery_id: str
    task_id: str
    event: str
    body: bytes
    created_at: float
    attempts: int = 0
    next_attempt_at: float = 0.0
    last_error: str | None = None
    delivered_at: float | None = None
    dead_at: float | None = None

    @property
    def pending(self) -> bool:
        return self.delivered_at is None and self.dead_at is None


class DeliveryQueue(Protocol):
    """Where deliveries wait. The dispatcher only needs these four calls."""

    def add(
        self, *, task_id: str, event: str, delivery_id: str, body: bytes, now_s: float
    ) -> Delivery: ...

    def due(self, now_s: float, limit: int = 100) -> list[Delivery]:
        """The oldest pending delivery of every task, if its next attempt has come."""
        ...

    def record(self, delivery: Delivery) -> None:
        """Save what an attempt changed on ``delivery``."""
        ...

    def dead(self) -> list[Delivery]: ...

    def counts(self) -> dict[str, int]:
        """``pending`` and ``dead``: how many deliveries are waiting and how many gave up."""
        ...

    def retry(self, delivery_id: int) -> Delivery | None:
        """Put a dead letter back in line, with its attempts reset. None when there is none."""
        ...

    def prune(self, delivered_before: float) -> int:
        """Forget what went through before the given time. Returns how many were dropped."""
        ...


class MemoryQueue:
    """Deliveries kept in memory. They are lost when the process stops."""

    def __init__(self) -> None:
        self._pending: list[Delivery] = []
        self._dead: list[Delivery] = []
        self._next_id = 1

    def add(
        self, *, task_id: str, event: str, delivery_id: str, body: bytes, now_s: float
    ) -> Delivery:
        delivery = Delivery(self._next_id, delivery_id, task_id, event, body, created_at=now_s)
        self._next_id += 1
        self._pending.append(delivery)
        return delivery

    def due(self, now_s: float, limit: int = 100) -> list[Delivery]:
        heads: dict[str, Delivery] = {}
        for delivery in self._pending:
            heads.setdefault(delivery.task_id, delivery)
        ready = [d for d in heads.values() if d.next_attempt_at <= now_s]
        return sorted(ready, key=lambda d: d.id)[:limit]

    def record(self, delivery: Delivery) -> None:
        if delivery.pending:
            return
        self._pending.remove(delivery)
        if delivery.dead_at is not None:
            self._dead.append(delivery)

    def pending(self) -> list[Delivery]:
        return list(self._pending)

    def dead(self) -> list[Delivery]:
        return list(self._dead)

    def counts(self) -> dict[str, int]:
        return {"pending": len(self._pending), "dead": len(self._dead)}

    def retry(self, delivery_id: int) -> Delivery | None:
        for delivery in self._dead:
            if delivery.id == delivery_id:
                self._dead.remove(delivery)
                delivery.dead_at = None
                delivery.attempts = 0
                delivery.next_attempt_at = 0.0
                delivery.last_error = None
                self._pending.append(delivery)
                self._pending.sort(key=lambda d: d.id)
                return delivery
        return None

    def prune(self, delivered_before: float) -> int:
        return 0

    def __len__(self) -> int:
        return len(self._pending)


# -- sending ----------------------------------------------------------------------------------


class Outcome(StrEnum):
    DELIVERED = "delivered"
    RETRY = "retry"
    DEAD = "dead"


@dataclass(frozen=True, slots=True)
class Attempt:
    outcome: Outcome
    status: int | None = None
    error: str | None = None


class WebhookSender:
    """One HTTP attempt per call. It never raises: every failure comes back as an Attempt."""

    def __init__(
        self,
        url: str,
        secret: str,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.url = url
        self.secret = secret
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout_s)

    async def send(self, delivery: Delivery) -> Attempt:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"cartwright/{__version__}",
            SIGNATURE_HEADER: sign(delivery.body, self.secret),
            DELIVERY_HEADER: delivery.delivery_id,
            EVENT_HEADER: delivery.event,
        }
        try:
            response = await self._client.post(self.url, content=delivery.body, headers=headers)
        except httpx.TimeoutException:
            return Attempt(Outcome.RETRY, error="timed out")
        except httpx.HTTPError as exc:
            return Attempt(Outcome.RETRY, error=f"{type(exc).__name__}: {exc}")
        status = response.status_code
        if 200 <= status < 300:
            return Attempt(Outcome.DELIVERED, status)
        if status >= 500 or status in RETRYABLE_STATUSES:
            return Attempt(Outcome.RETRY, status, f"HTTP {status}")
        return Attempt(Outcome.DEAD, status, f"HTTP {status}")

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_retries: int = 5
    base_delay_s: float = 1.0
    max_delay_s: float = 60.0
    jitter: float = 0.25

    def delay(self, retry: int, rng: random.Random | None = None) -> float:
        """Seconds to wait before retry number ``retry``; the first retry is number 1."""
        wait = min(self.max_delay_s, self.base_delay_s * 2 ** (retry - 1))
        if rng is None or self.jitter == 0:
            return wait
        return wait * (1 + rng.uniform(-self.jitter, self.jitter))


# -- the dispatcher ---------------------------------------------------------------------------


class WebhookDispatcher:
    """Takes due deliveries from a queue, sends them and files the result."""

    def __init__(
        self,
        queue: DeliveryQueue,
        sender: WebhookSender,
        *,
        policy: RetryPolicy | None = None,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
        concurrency: int = 8,
        retention_s: float = 7 * 86400,
    ) -> None:
        self.queue = queue
        self.sender = sender
        self.policy = policy or RetryPolicy()
        self.clock = clock
        self.rng = rng or random.Random()
        self.concurrency = concurrency
        self.retention_s = retention_s
        self.delivered = 0
        self.retried = 0
        self.dead = 0

    def attach(self, manager: FleetManager) -> None:
        """Queue every task change the WMS should hear about. For queues kept in memory; a
        durable queue is filled inside the store's own transaction instead."""

        def on_change(event: TaskStateChanged) -> None:
            task = manager.task(event.task_id)
            built = task_event(event, task) if task is not None else None
            if built is not None:
                delivery_id, name, body = built
                self.queue.add(
                    task_id=event.task_id,
                    event=name,
                    delivery_id=delivery_id,
                    body=body,
                    now_s=event.at_s,
                )

        manager.bus.subscribe(TaskStateChanged, on_change)

    async def run_once(self, now_s: float | None = None) -> int:
        """Try every delivery that is due. Returns the number of attempts made."""
        now = self.clock() if now_s is None else now_s
        due = self.queue.due(now)
        if not due:
            return 0
        gate = asyncio.Semaphore(self.concurrency)

        async def attempt(delivery: Delivery) -> None:
            async with gate:
                result = await self.sender.send(delivery)
            self._settle(delivery, result, now)

        await asyncio.gather(*(attempt(delivery) for delivery in due))
        return len(due)

    async def run(self, poll_s: float = 0.5) -> None:
        """Deliver until cancelled. A failure in one pass is logged and the loop goes on."""
        last_prune = self.clock()
        while True:
            try:
                await self.run_once()
                now = self.clock()
                if now - last_prune >= PRUNE_EVERY_S:
                    last_prune = now
                    self.queue.prune(now - self.retention_s)
            except Exception:
                log.exception("webhook dispatch failed")
            await asyncio.sleep(poll_s)

    def _settle(self, delivery: Delivery, result: Attempt, now: float) -> None:
        delivery.attempts += 1
        if result.outcome is Outcome.DELIVERED:
            delivery.delivered_at = now
            self.delivered += 1
        elif result.outcome is Outcome.DEAD or delivery.attempts > self.policy.max_retries:
            delivery.dead_at = now
            delivery.last_error = result.error
            self.dead += 1
            log.error(
                "webhook delivery gave up",
                extra={
                    "data": {
                        "delivery": delivery.delivery_id,
                        "task_id": delivery.task_id,
                        "attempts": delivery.attempts,
                        "error": result.error,
                    }
                },
            )
        else:
            delivery.last_error = result.error
            delivery.next_attempt_at = now + self.policy.delay(delivery.attempts, self.rng)
            self.retried += 1
        self.queue.record(delivery)
