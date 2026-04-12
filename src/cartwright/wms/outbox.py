"""The delivery queue on disk: a transactional outbox.

A message for the WMS is written in the same transaction that saves the task change it
describes, so a change is never saved without its message and never announced without being
saved. The dispatcher sends the rows afterwards. A crash between sending and recording the
result sends the message again after the restart, so delivery is at-least-once and the receiver
drops repeats by ``X-Cartwright-Delivery``.
"""

from __future__ import annotations

from cartwright.events import Event, TaskStateChanged
from cartwright.fleet import FleetManager
from cartwright.store import SqliteStore, StoredDelivery
from cartwright.wms.webhook import Delivery, task_event


def _from_row(row: StoredDelivery) -> Delivery:
    return Delivery(
        id=row.id,
        delivery_id=row.delivery_id,
        task_id=row.task_id,
        event=row.event,
        body=row.body,
        created_at=row.created_at,
        attempts=row.attempts,
        next_attempt_at=row.next_attempt_at,
        last_error=row.last_error,
        delivered_at=row.delivered_at,
        dead_at=row.dead_at,
    )


class SqliteOutbox:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def install(self) -> None:
        """Write a message for every change the WMS should hear about, together with the change.

        The store only runs the hook for a manager it is attached to: call
        :meth:`SqliteStore.attach` as well.
        """
        self.store.on_record(self._on_record)

    def _on_record(self, event: Event, manager: FleetManager) -> None:
        if not isinstance(event, TaskStateChanged):
            return
        task = manager.task(event.task_id)
        built = task_event(event, task) if task is not None else None
        if built is not None:
            delivery_id, name, body = built
            self.add(
                task_id=event.task_id,
                event=name,
                delivery_id=delivery_id,
                body=body,
                now_s=event.at_s,
            )

    # -- the queue the dispatcher works with --------------------------------------------------

    def add(
        self, *, task_id: str, event: str, delivery_id: str, body: bytes, now_s: float
    ) -> Delivery:
        row_id = self.store.add_outbox(
            delivery_id=delivery_id, task_id=task_id, event=event, body=body, created_at=now_s
        )
        return Delivery(row_id, delivery_id, task_id, event, body, created_at=now_s)

    def due(self, now_s: float, limit: int = 100) -> list[Delivery]:
        return [_from_row(row) for row in self.store.due_outbox(now_s, limit)]

    def record(self, delivery: Delivery) -> None:
        self.store.update_outbox(
            delivery.id,
            attempts=delivery.attempts,
            next_attempt_at=delivery.next_attempt_at,
            last_error=delivery.last_error,
            delivered_at=delivery.delivered_at,
            dead_at=delivery.dead_at,
        )

    def dead(self, limit: int = 100) -> list[Delivery]:
        return [_from_row(row) for row in self.store.dead_outbox(limit)]

    def counts(self) -> dict[str, int]:
        return self.store.outbox_counts()

    def retry(self, delivery_id: int) -> Delivery | None:
        """Give a dead letter another round of attempts; None when there is no such letter."""
        row = self.store.revive_outbox(delivery_id)
        return _from_row(row) if row is not None else None

    def prune(self, delivered_before: float) -> int:
        return self.store.prune_outbox(delivered_before)
