"""Nodes that are closed for a while.

A box in an aisle, a spill, a robot that gave up: something lies on a node and the map does not
say so. The book keeps such nodes with the time they run out. It never reads a clock, the caller
passes the time in.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from cartwright.map import Warehouse


class BlockageError(ValueError):
    """The node cannot be closed."""


@dataclass(frozen=True, slots=True)
class Blockage:
    node: str
    source: str
    """``api`` for an operator, ``robot:<serial>`` for an obstacle a robot reported."""
    since_s: float
    expires_s: float | None = None
    """When the node opens again, or ``None`` for a blockage that stays until it is removed."""


class BlockageBook:
    def __init__(self, wh: Warehouse) -> None:
        self.wh = wh
        self._blockages: dict[str, Blockage] = {}

    def add(
        self, node: str, now_s: float, *, ttl_s: float | None = None, source: str = "api"
    ) -> tuple[Blockage, bool]:
        """Close ``node`` for ``ttl_s`` seconds, or until removed when ``ttl_s`` is ``None``.

        Closing a node that is closed already only extends it: the later end wins and a blockage
        without an end stays without one. Returns the blockage and whether it is new.
        """
        if not self.wh.has_node(node):
            raise BlockageError(f"unknown node {node!r}")
        if self.wh.is_blocked(node):
            raise BlockageError(f"{node} is closed on the map")
        if ttl_s is not None and ttl_s <= 0:
            raise BlockageError("ttl_s must be positive")
        expires = None if ttl_s is None else now_s + ttl_s
        held = self._blockages.get(node)
        if held is None:
            blockage = Blockage(node, source, now_s, expires)
            self._blockages[node] = blockage
            return blockage, True
        if held.expires_s is not None and (expires is None or expires > held.expires_s):
            held = replace(held, expires_s=expires)
            self._blockages[node] = held
        return held, False

    def load(self, blockages: Iterable[Blockage]) -> list[Blockage]:
        """Take back blockages an earlier run saved, with their times as they were.

        A node the map no longer has, or now closes itself, is left out. Returns what was kept.
        """
        kept = []
        for blockage in blockages:
            if not self.wh.has_node(blockage.node) or self.wh.is_blocked(blockage.node):
                continue
            self._blockages[blockage.node] = blockage
            kept.append(blockage)
        return kept

    def remove(self, node: str) -> Blockage | None:
        """Open ``node`` again. Returns what was removed, ``None`` if it was not closed."""
        return self._blockages.pop(node, None)

    def expire(self, now_s: float) -> list[Blockage]:
        """Open every node whose time has run out and return them, ordered by node."""
        gone = [
            b for b in self._blockages.values() if b.expires_s is not None and b.expires_s <= now_s
        ]
        for blockage in gone:
            del self._blockages[blockage.node]
        return sorted(gone, key=lambda b: b.node)

    def get(self, node: str) -> Blockage | None:
        return self._blockages.get(node)

    def nodes(self) -> frozenset[str]:
        return frozenset(self._blockages)

    def active(self) -> list[Blockage]:
        """All blockages, ordered by node."""
        return sorted(self._blockages.values(), key=lambda b: b.node)

    def __contains__(self, node: object) -> bool:
        return node in self._blockages

    def __len__(self) -> int:
        return len(self._blockages)
