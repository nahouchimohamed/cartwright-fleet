"""Faults for simulated robots, written by hand or drawn from a seed."""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum


class FaultKind(StrEnum):
    STALL = "stall"
    """Something blocks the way: the robot waits and reports an obstacle warning."""
    FATAL = "fatal"
    """A fatal error: the robot stops until the fault has cleared."""
    OFFLINE = "offline"
    """The link drops: nothing arrives, nothing is sent. The robot carries on with its order."""


@dataclass(frozen=True, slots=True)
class Fault:
    """``kind`` hits ``serial`` for ``duration`` ticks, starting with tick ``tick``.

    A fatal fault with ``duration=None`` never clears.
    """

    tick: int
    serial: str
    kind: FaultKind
    duration: int | None = 1

    def __post_init__(self) -> None:
        if self.tick < 1:
            raise ValueError("a fault cannot start before tick 1")
        if self.duration is None:
            if self.kind is not FaultKind.FATAL:
                raise ValueError(f"a {self.kind.value} fault needs a duration")
        elif self.duration < 1:
            raise ValueError("duration must be at least one tick")


class FaultPlan:
    """The faults of a run, looked up by tick."""

    def __init__(self, faults: Iterable[Fault] = ()) -> None:
        ordered = sorted(faults, key=lambda f: (f.tick, f.serial, f.kind.value))
        self.faults: tuple[Fault, ...] = tuple(ordered)
        self._by_tick: dict[int, list[Fault]] = defaultdict(list)
        for fault in self.faults:
            self._by_tick[fault.tick].append(fault)

    def __len__(self) -> int:
        return len(self.faults)

    def due(self, tick: int) -> list[Fault]:
        return list(self._by_tick.get(tick, ()))

    @classmethod
    def seeded(
        cls,
        serials: Sequence[str],
        *,
        seed: int,
        ticks: int,
        rate: float = 0.01,
        kinds: Sequence[FaultKind] = (FaultKind.STALL, FaultKind.OFFLINE),
        max_duration: int = 6,
    ) -> FaultPlan:
        """Every robot has a ``rate`` chance per tick to be hit by one of ``kinds``.

        The same seed always gives the same plan, whatever order ``serials`` come in.
        """
        if not 0.0 <= rate <= 1.0:
            raise ValueError("rate must be between 0 and 1")
        if max_duration < 1:
            raise ValueError("max_duration must be at least 1")
        if not kinds:
            raise ValueError("at least one fault kind is needed")
        rng = random.Random(seed)
        faults = []
        for tick in range(1, ticks + 1):
            for serial in sorted(serials):
                if rng.random() < rate:
                    kind = kinds[rng.randrange(len(kinds))]
                    faults.append(Fault(tick, serial, kind, rng.randint(1, max_duration)))
        return cls(faults)
