"""Routes that visit several stops in order."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from cartwright.map import Warehouse
from cartwright.routing.astar import OCCUPIED_COST, astar


@dataclass(frozen=True, slots=True)
class Itinerary:
    """A route and where along it each stop is reached.

    ``stop_indices[i]`` is the position in ``nodes`` of the ``i``-th stop. Stops that share a
    node (or a stop on the start node) share an index.
    """

    nodes: tuple[str, ...]
    stop_indices: tuple[int, ...]

    @property
    def moves(self) -> int:
        return max(len(self.nodes) - 1, 0)


def route_through(
    wh: Warehouse,
    start: str,
    stops: Sequence[str],
    *,
    occupied: Collection[str] = (),
    occupied_cost: int = OCCUPIED_COST,
    blocked: Collection[str] = (),
) -> Itinerary | None:
    """Join the cheapest routes ``start -> stops[0] -> stops[1] -> ...``.

    ``stops`` are node ids and ``blocked`` nodes cannot be entered. Returns ``None`` when any leg
    is unreachable.
    """
    nodes = [start]
    indices: list[int] = []
    here = start
    for stop in stops:
        leg = astar(wh, here, stop, occupied=occupied, occupied_cost=occupied_cost, blocked=blocked)
        if leg is None:
            return None
        nodes.extend(leg[1:])
        indices.append(len(nodes) - 1)
        here = stop
    return Itinerary(tuple(nodes), tuple(indices))
