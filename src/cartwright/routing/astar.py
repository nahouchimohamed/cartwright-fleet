"""A* routes between nodes of a warehouse graph."""

from __future__ import annotations

import heapq
from collections.abc import Collection
from itertools import count

from cartwright.map import Warehouse

OCCUPIED_COST = 8


def astar(
    wh: Warehouse,
    start: str,
    goal: str,
    *,
    occupied: Collection[str] = (),
    occupied_cost: int = OCCUPIED_COST,
    blocked: Collection[str] = (),
) -> list[str] | None:
    """Cheapest route from ``start`` to ``goal`` as a node list (both ends included).

    Every move costs 1. Entering a node in ``occupied`` (cells held by other robots) costs an
    extra ``occupied_cost``, so routes avoid traffic unless the detour is longer than the
    penalty. Nodes in ``blocked`` (an obstacle that is not part of the map) cannot be entered at
    all, though a robot that already stands on one can leave it. Returns ``None`` when the goal
    cannot be reached. Ties are broken by heuristic value and then insertion order, so the same
    query always gives the same route.
    """
    for node in (start, goal):
        if not wh.has_node(node):
            raise ValueError(f"unknown node {node!r}")
    if start == goal:
        return [start]
    shut = blocked if isinstance(blocked, set | frozenset) else frozenset(blocked)
    if goal in shut:
        return None
    penalised = occupied if isinstance(occupied, set | frozenset) else frozenset(occupied)
    ticket = count()
    first_h = wh.manhattan(start, goal)
    frontier: list[tuple[int, int, int, str]] = [(first_h, first_h, next(ticket), start)]
    best = {start: 0}
    parent: dict[str, str] = {}
    closed: set[str] = set()
    while frontier:
        _, _, _, node = heapq.heappop(frontier)
        if node in closed:
            continue
        if node == goal:
            return _unwind(parent, goal)
        closed.add(node)
        for nxt in wh.neighbors(node):
            if nxt in closed or nxt in shut:
                continue
            cost = best[node] + 1 + (occupied_cost if nxt in penalised else 0)
            if cost < best.get(nxt, cost + 1):
                best[nxt] = cost
                parent[nxt] = node
                h = wh.manhattan(nxt, goal)
                heapq.heappush(frontier, (cost + h, h, next(ticket), nxt))
    return None


def _unwind(parent: dict[str, str], goal: str) -> list[str]:
    path = [goal]
    while path[-1] in parent:
        path.append(parent[path[-1]])
    path.reverse()
    return path


def route_length(route: list[str]) -> int:
    """Number of moves in a route."""
    return max(len(route) - 1, 0)
