"""Distance fields: move counts from every node to one goal, with an LRU cache.

A field is a breadth-first search over the reversed graph, so one search answers "how far is
the goal" for every node. Allocation and tour ordering ask this question many times.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Collection, Iterator

from cartwright.map import Warehouse

_NO_BLOCKS: frozenset[str] = frozenset()


class DistanceField:
    """Moves from each node to ``goal``. Unreachable nodes are absent."""

    __slots__ = ("_dist", "goal")

    def __init__(self, goal: str, dist: dict[str, int]) -> None:
        self.goal = goal
        self._dist = dist

    def get(self, node: str) -> int | None:
        return self._dist.get(node)

    def __contains__(self, node: object) -> bool:
        return node in self._dist

    def __len__(self) -> int:
        return len(self._dist)

    def __iter__(self) -> Iterator[str]:
        return iter(self._dist)


def build_distance_field(wh: Warehouse, goal: str, blocked: Collection[str] = ()) -> DistanceField:
    """Breadth-first distances to ``goal``; ``blocked`` nodes cannot be entered.

    A robot that stands on a blocked node can still leave it, so such a node has a distance of
    its own: one move more than its nearest neighbour that is not cut off.
    """
    if not wh.has_node(goal):
        raise ValueError(f"unknown node {goal!r}")
    if goal in blocked:
        return DistanceField(goal, {})
    dist = {goal: 0}
    queue = deque([goal])
    while queue:
        node = queue.popleft()
        for before in wh.predecessors(node):
            if before not in dist and before not in blocked:
                dist[before] = dist[node] + 1
                queue.append(before)
    leaving = {}
    for node in blocked:
        if node in dist or not wh.has_node(node):
            continue
        reachable = [dist[after] for after in wh.neighbors(node) if after in dist]
        if reachable:
            leaving[node] = min(reachable) + 1
    dist.update(leaving)
    return DistanceField(goal, dist)


class DistanceFieldCache:
    """Least-recently-used cache of fields keyed by goal and blocked set."""

    def __init__(self, wh: Warehouse, capacity: int = 256) -> None:
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self.wh = wh
        self.capacity = capacity
        self.hits = 0
        self.misses = 0
        self._fields: OrderedDict[tuple[str, frozenset[str]], DistanceField] = OrderedDict()

    def field(self, goal: str, blocked: Collection[str] = _NO_BLOCKS) -> DistanceField:
        key = (goal, blocked if isinstance(blocked, frozenset) else frozenset(blocked))
        found = self._fields.get(key)
        if found is not None:
            self.hits += 1
            self._fields.move_to_end(key)
            return found
        self.misses += 1
        built = build_distance_field(self.wh, goal, key[1])
        self._fields[key] = built
        if len(self._fields) > self.capacity:
            self._fields.popitem(last=False)
        return built

    def distance(self, start: str, goal: str, blocked: Collection[str] = _NO_BLOCKS) -> int | None:
        """Moves from ``start`` to ``goal`` or ``None`` when there is no route."""
        if not self.wh.has_node(start):
            raise ValueError(f"unknown node {start!r}")
        return self.field(goal, blocked).get(start)

    def __len__(self) -> int:
        return len(self._fields)
