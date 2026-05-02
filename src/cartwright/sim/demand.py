"""Synthetic work for simulations: random pick lists and transport jobs on any map."""

from __future__ import annotations

import random

from cartwright.map import Warehouse
from cartwright.tasks import Task

PRIORITIES = (2, 5, 8)
PRIORITY_WEIGHTS = (1, 6, 2)


class Demand:
    """Draws pick-assist and transport tasks from a seeded generator, so a seed is a workload."""

    def __init__(self, wh: Warehouse, seed: int = 1, *, max_lines: int = 4) -> None:
        stations = {station.node for station in wh.stations.values()}
        self.faces = [node for node in wh.nodes if node not in stations and _beside_shelf(wh, node)]
        self.docks = [station.name for station in wh.stations_of("dock")]
        if not self.faces:
            raise ValueError(f"map {wh.name} has no aisle cell next to a shelf to pick from")
        if not self.docks:
            raise ValueError(f"map {wh.name} has no dock station to deliver to")
        if max_lines < 1:
            raise ValueError("max_lines must be at least 1")
        self.max_lines = max_lines
        self.rng = random.Random(seed)

    def _priority(self) -> int:
        return self.rng.choices(PRIORITIES, PRIORITY_WEIGHTS)[0]

    def pick_assist(self) -> Task:
        lines = min(self.rng.randint(1, self.max_lines), len(self.faces))
        picks = [
            (location, f"SKU-{self.rng.randint(1, 400):03d}", self.rng.randint(1, 6))
            for location in self.rng.sample(self.faces, lines)
        ]
        return Task.pick_assist(picks, self.rng.choice(self.docks), priority=self._priority())

    def transport(self) -> Task:
        pickup = self.rng.choice(self.faces)
        return Task.transport(pickup, self.rng.choice(self.docks), priority=self._priority())

    def next(self) -> Task:
        """Four pick lists for every transport job."""
        return self.transport() if self.rng.random() < 0.2 else self.pick_assist()


def _beside_shelf(wh: Warehouse, node: str) -> bool:
    x, y = wh.coords(node)
    return any(wh.is_shelf(x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
