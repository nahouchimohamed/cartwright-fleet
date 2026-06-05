"""Exclusive node locks: a node has at most one holder.

A lock table can also count the robots inside a zone. A robot is inside a zone while it holds at
least one of the zone's nodes, and a zone at capacity takes no further robot.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


class LockError(RuntimeError):
    pass


@dataclass(frozen=True)
class ZoneLimit:
    """At most ``capacity`` robots may hold ``nodes`` at the same time."""

    name: str
    nodes: frozenset[str]
    capacity: int


class LockTable:
    def __init__(self, limits: Iterable[ZoneLimit] = ()) -> None:
        self._holder: dict[str, str] = {}
        self._held: dict[str, set[str]] = {}
        self._capacity: dict[str, int] = {}
        self._zones_of: dict[str, list[str]] = {}
        self._inside: dict[str, dict[str, int]] = {}
        for limit in limits:
            if limit.name in self._capacity:
                raise LockError(f"duplicate zone {limit.name!r}")
            if limit.capacity < 1:
                raise LockError(f"zone {limit.name!r} needs a capacity of at least 1")
            self._capacity[limit.name] = limit.capacity
            self._inside[limit.name] = {}
            for node in sorted(limit.nodes):
                self._zones_of.setdefault(node, []).append(limit.name)

    def holder(self, node: str) -> str | None:
        return self._holder.get(node)

    def is_free(self, node: str) -> bool:
        return node not in self._holder

    def available_to(self, serial: str, node: str) -> bool:
        """True when ``serial`` already holds ``node``, or nobody does and no zone is in the way."""
        current = self._holder.get(node)
        if current is not None:
            return current == serial
        return self.full_zone(serial, node) is None

    def full_zone(self, serial: str, node: str) -> str | None:
        """A zone at capacity that would not take ``serial`` at ``node``, if there is one."""
        for name in self._zones_of.get(node, ()):
            inside = self._inside[name]
            if serial not in inside and len(inside) >= self._capacity[name]:
                return name
        return None

    def occupants(self, zone: str) -> tuple[str, ...]:
        """The robots inside ``zone``, ordered by serial."""
        return tuple(sorted(self._inside[zone]))

    def zones(self) -> tuple[str, ...]:
        return tuple(self._capacity)

    def capacity(self, zone: str) -> int:
        return self._capacity[zone]

    def try_lock(self, serial: str, node: str) -> bool:
        """Take ``node`` for ``serial``. Locking a node it already holds succeeds."""
        current = self._holder.get(node)
        if current is not None:
            return current == serial
        if self.full_zone(serial, node) is not None:
            return False
        self._take(serial, node)
        return True

    def force_lock(self, serial: str, node: str) -> bool:
        """Like :meth:`try_lock`, but a full zone does not stop it.

        It places a robot where it already is, which may be a zone that is over capacity.
        """
        current = self._holder.get(node)
        if current is not None:
            return current == serial
        self._take(serial, node)
        return True

    def unlock(self, serial: str, node: str) -> None:
        if self._holder.get(node) != serial:
            raise LockError(f"{serial} does not hold {node}")
        self._drop(serial, node)
        if not self._held[serial]:
            del self._held[serial]

    def release_all(self, serial: str) -> frozenset[str]:
        nodes = self.held_by(serial)
        for node in nodes:
            self._drop(serial, node)
        self._held.pop(serial, None)
        return nodes

    def held_by(self, serial: str) -> frozenset[str]:
        return frozenset(self._held.get(serial, ()))

    def snapshot(self) -> dict[str, str]:
        """Node to holder, ordered by node id."""
        return dict(sorted(self._holder.items()))

    def _take(self, serial: str, node: str) -> None:
        self._holder[node] = serial
        self._held.setdefault(serial, set()).add(node)
        for name in self._zones_of.get(node, ()):
            inside = self._inside[name]
            inside[serial] = inside.get(serial, 0) + 1

    def _drop(self, serial: str, node: str) -> None:
        del self._holder[node]
        self._held[serial].discard(node)
        for name in self._zones_of.get(node, ()):
            inside = self._inside[name]
            if inside[serial] == 1:
                del inside[serial]
            else:
                inside[serial] -= 1

    def __len__(self) -> int:
        return len(self._holder)

    def __contains__(self, node: object) -> bool:
        return node in self._holder
