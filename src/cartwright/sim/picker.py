"""A picker that is not there: confirms picks a little after the robot arrives."""

from __future__ import annotations

import random

from cartwright.events import PickRequested
from cartwright.fleet import FleetManager, NotAwaitingConfirmation, UnknownTask


class SimPicker:
    """Waits a random time within ``delay_s`` after a ``PickRequested``, then confirms it."""

    def __init__(
        self, manager: FleetManager, seed: int = 1, delay_s: tuple[float, float] = (2.0, 5.0)
    ) -> None:
        if not 0 <= delay_s[0] <= delay_s[1]:
            raise ValueError("delay_s must be a range of seconds from low to high")
        self.manager = manager
        self.delay_s = delay_s
        self.rng = random.Random(seed)
        self._due: dict[str, float] = {}
        manager.bus.subscribe(PickRequested, self._arrived)

    def _arrived(self, event: PickRequested) -> None:
        self._due[event.task_id] = event.at_s + self.rng.uniform(*self.delay_s)

    def step(self, now_s: float) -> int:
        """Confirm every pick whose wait is over and return how many that was."""
        ready = sorted(task_id for task_id, due in self._due.items() if due <= now_s)
        confirmed = 0
        for task_id in ready:
            del self._due[task_id]
            try:
                self.manager.confirm(task_id)
                confirmed += 1
            except (UnknownTask, NotAwaitingConfirmation):
                continue
        return confirmed
