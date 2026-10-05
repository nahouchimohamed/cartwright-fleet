"""A transport that loses, delays, repeats and reorders messages, the same way on every run."""

from __future__ import annotations

import heapq
import random
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Generic, TypeVar

from cartwright.fleet.outbound import Outbound
from cartwright.sim.hub import InProcessHub
from cartwright.sim.robot import Uplink

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class LinkQuality:
    """How one direction of a link treats a message. The probabilities are per message."""

    drop: float = 0.0
    """The message never arrives."""
    duplicate: float = 0.0
    """The message arrives twice, the copy with its own delay."""
    reorder: float = 0.0
    """The message is held back for ``reorder_hold_s`` more, so later ones overtake it."""
    delay_s: float = 0.0
    jitter_s: float = 0.0
    """Up to this much is added to ``delay_s``, drawn per message."""
    reorder_hold_s: float = 3.0

    def __post_init__(self) -> None:
        for name in ("drop", "duplicate", "reorder"):
            if not 0.0 <= getattr(self, name) < 1.0:
                raise ValueError(f"{name} must be at least 0 and below 1")
        for name in ("delay_s", "jitter_s", "reorder_hold_s"):
            if getattr(self, name) < 0.0:
                raise ValueError(f"{name} must not be negative")


class Link(Generic[T]):
    """One direction of a link: what goes in comes out later, or twice, or never."""

    def __init__(self, quality: LinkQuality, rng: random.Random) -> None:
        self.quality = quality
        self._rng = rng
        self._queue: list[tuple[float, int, T]] = []
        self._count = 0
        self.sent = 0
        self.dropped = 0
        self.duplicated = 0
        self.delivered = 0

    def push(self, item: T, now_s: float) -> None:
        quality = self.quality
        self.sent += 1
        if quality.drop and self._rng.random() < quality.drop:
            self.dropped += 1
            return
        copies = 1
        if quality.duplicate and self._rng.random() < quality.duplicate:
            copies = 2
            self.duplicated += 1
        for _ in range(copies):
            due = now_s + quality.delay_s
            if quality.jitter_s:
                due += self._rng.uniform(0.0, quality.jitter_s)
            if quality.reorder and self._rng.random() < quality.reorder:
                due += quality.reorder_hold_s
            heapq.heappush(self._queue, (due, self._count, item))
            self._count += 1

    def due(self, now_s: float) -> list[T]:
        """Everything that has arrived by ``now_s``, in the order it arrives."""
        arrived: list[T] = []
        while self._queue and self._queue[0][0] <= now_s:
            arrived.append(heapq.heappop(self._queue)[2])
        self.delivered += len(arrived)
        return arrived

    def __len__(self) -> int:
        """Messages that are on their way."""
        return len(self._queue)


class LossyHub(InProcessHub):
    """An :class:`InProcessHub` whose two directions behave like a bad network.

    ``down`` is what the manager sends to robots, ``up`` what robots publish. One seeded random
    generator makes every choice, so a run with the same seed loses the same messages.
    """

    def __init__(
        self,
        *,
        down: LinkQuality | None = None,
        up: LinkQuality | None = None,
        seed: int = 0,
    ) -> None:
        super().__init__()
        rng = random.Random(seed)
        self.down: Link[Outbound] = Link(down or LinkQuality(), rng)
        self.up: Link[Uplink] = Link(up or LinkQuality(), rng)

    def deliver(self, messages: Iterable[Outbound], now_s: float) -> int:
        for message in messages:
            self.down.push(message, now_s)
        return super().deliver(self.down.due(now_s), now_s)

    def step(self, now_s: float) -> list[Uplink]:
        for uplink in super().step(now_s):
            self.up.push(uplink, now_s)
        return self.up.due(now_s)
