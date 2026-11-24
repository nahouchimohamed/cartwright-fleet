"""In-process event bus and the typed events the fleet core publishes."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from cartwright.logging import get_logger

log = get_logger("events")


@dataclass(frozen=True, slots=True)
class Event:
    """Base class. ``at_s`` is the manager clock when the event happened."""

    at_s: float


@dataclass(frozen=True, slots=True)
class TaskStateChanged(Event):
    task_id: str
    old: str
    new: str
    robot: str | None = None


@dataclass(frozen=True, slots=True)
class TaskPriorityChanged(Event):
    task_id: str
    old: int
    new: int


@dataclass(frozen=True, slots=True)
class RobotStateChanged(Event):
    serial: str
    old: str
    new: str


@dataclass(frozen=True, slots=True)
class PickRequested(Event):
    """A robot reached a pick stop and waits for the picker to confirm."""

    task_id: str
    robot: str
    location: str
    sku: str
    qty: int


@dataclass(frozen=True, slots=True)
class PickConfirmed(Event):
    task_id: str
    robot: str
    location: str


@dataclass(frozen=True, slots=True)
class DeadlockDetected(Event):
    robots: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DeadlockResolved(Event):
    victim: str
    partner: str
    bay: str


@dataclass(frozen=True, slots=True)
class DeadlockUnresolved(Event):
    robots: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BlockageAdded(Event):
    """A node is closed: something lies on it that the map does not show."""

    node: str
    source: str
    """``api`` for an operator, ``robot:<serial>`` for an obstacle a robot reported."""
    expires_s: float | None = None


@dataclass(frozen=True, slots=True)
class BlockageExpired(Event):
    """A node is open again."""

    node: str
    removed: bool = False
    """True when it was cleared by hand before it ran out."""


@dataclass(frozen=True, slots=True)
class RobotStuck(Event):
    """A robot with an order has made no progress for a while.

    One event comes when the warning threshold is passed and another when the robot has been
    stuck long enough to be critical, so ``level`` only goes up until :class:`RobotRecovered`.
    """

    serial: str
    task_id: str
    level: str
    """``warning`` or ``critical``."""
    reason: str
    """``offline``, ``error``, ``obstacle``, ``closed_node``, ``blocked`` or ``no_progress``."""
    stuck_s: float
    """Seconds since the robot last made progress."""
    node: str | None = None
    detail: str | None = None
    """What the reason points at: the error the robot reported, a node, or another robot."""


@dataclass(frozen=True, slots=True)
class RobotRecovered(Event):
    """A robot that was reported stuck moves again, or no longer has the order."""

    serial: str
    stuck_s: float


@dataclass(frozen=True, slots=True)
class RobotQuarantined(Event):
    """A robot is out of service: it is given no more work until someone releases it."""

    serial: str
    reason: str
    """``faults`` after repeated fatal errors, ``operator`` when someone did it by hand."""
    faults: int = 0
    """The fatal errors counted in the window, for ``faults``."""


@dataclass(frozen=True, slots=True)
class RobotReleased(Event):
    """A quarantined robot may be given work again."""

    serial: str
    quarantined_s: float


Handler = Callable[[Any], None]


class EventBus:
    """Synchronous publish/subscribe. A failing subscriber never reaches the publisher."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[type[Event], Handler]] = []
        self.handler_errors = 0

    def subscribe(self, event_type: type[Event], handler: Handler) -> Callable[[], None]:
        """Call ``handler`` for events that are instances of ``event_type``.

        Returns a function that removes the subscription.
        """
        entry = (event_type, handler)
        self._subscribers.append(entry)

        def unsubscribe() -> None:
            if entry in self._subscribers:
                self._subscribers.remove(entry)

        return unsubscribe

    def publish(self, event: Event) -> None:
        for event_type, handler in tuple(self._subscribers):
            if not isinstance(event, event_type):
                continue
            try:
                handler(event)
            except Exception:
                self.handler_errors += 1
                log.exception("event handler failed", extra={"data": {"event": event_kind(event)}})


def event_kind(event: Event) -> str:
    """Snake-case name of the event class, e.g. ``task_state_changed``."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", type(event).__name__).lower()


def event_to_dict(event: Event) -> dict[str, Any]:
    """JSON-friendly representation: the fields plus a ``kind`` discriminator."""
    data = asdict(event)
    for key, value in data.items():
        if isinstance(value, tuple):
            data[key] = list(value)
    return {"kind": event_kind(event), **data}
