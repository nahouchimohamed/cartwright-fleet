"""Wait-for graph analysis.

A robot that cannot release a single node ahead waits for the holder of the next node on its
route, so every robot waits for at most one other. A cycle in that graph is a deadlock.
"""

from __future__ import annotations

from collections.abc import Mapping


def find_cycles(waits: Mapping[str, str]) -> list[tuple[str, ...]]:
    """Cycles of the wait-for graph ``waiter -> holder`` found by depth-first search.

    Each cycle lists the robots in wait order, rotated to start at its smallest serial. Cycles
    are returned ordered by that serial, so the result does not depend on insertion order.
    """
    cycles: list[tuple[str, ...]] = []
    state: dict[str, int] = {}  # 1 = on the current path, 2 = fully explored
    for start in sorted(waits):
        if start in state:
            continue
        path: list[str] = []
        node: str | None = start
        while node is not None and node not in state:
            state[node] = 1
            path.append(node)
            node = waits.get(node)
        if node is not None and state[node] == 1:
            cycles.append(_rotate(path[path.index(node) :]))
        for visited in path:
            state[visited] = 2
    return sorted(cycles)


def _rotate(cycle: list[str]) -> tuple[str, ...]:
    first = cycle.index(min(cycle))
    return tuple(cycle[first:] + cycle[:first])
