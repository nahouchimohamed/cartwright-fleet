"""Search for a node where a robot can step aside to let another pass."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Collection

from cartwright.map import Warehouse


def find_side_step(
    wh: Warehouse,
    start: str,
    *,
    usable: Callable[[str], bool],
    avoid: Collection[str],
    max_depth: int = 6,
) -> list[str] | None:
    """Shortest path from ``start`` to a usable node that is not in ``avoid``.

    Nodes along the way only have to be usable (free to lock); the target must in addition lie
    off every remaining route, otherwise stepping there would not make room. The search is
    breadth-first with the map's fixed neighbour order, so the result is deterministic.
    """
    parent: dict[str, str | None] = {start: None}
    frontier: deque[tuple[str, int]] = deque([(start, 0)])
    while frontier:
        node, depth = frontier.popleft()
        if depth == max_depth:
            continue
        for neighbour in wh.neighbors(node):
            if neighbour in parent or not usable(neighbour):
                continue
            parent[neighbour] = node
            if neighbour not in avoid:
                return _unwind(parent, neighbour)
            frontier.append((neighbour, depth + 1))
    return None


def _unwind(parent: dict[str, str | None], target: str) -> list[str]:
    path = [target]
    while (previous := parent[path[-1]]) is not None:
        path.append(previous)
    path.reverse()
    return path
