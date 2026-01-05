"""Exclusive node locks: a node has at most one holder."""

from __future__ import annotations


class LockError(RuntimeError):
    pass


class LockTable:
    def __init__(self) -> None:
        self._holder: dict[str, str] = {}
        self._held: dict[str, set[str]] = {}

    def holder(self, node: str) -> str | None:
        return self._holder.get(node)

    def is_free(self, node: str) -> bool:
        return node not in self._holder

    def available_to(self, serial: str, node: str) -> bool:
        """True when ``serial`` already holds ``node`` or nobody does."""
        return self._holder.get(node, serial) == serial

    def try_lock(self, serial: str, node: str) -> bool:
        """Take ``node`` for ``serial``. Locking a node it already holds succeeds."""
        current = self._holder.get(node)
        if current is not None:
            return current == serial
        self._holder[node] = serial
        self._held.setdefault(serial, set()).add(node)
        return True

    def unlock(self, serial: str, node: str) -> None:
        if self._holder.get(node) != serial:
            raise LockError(f"{serial} does not hold {node}")
        del self._holder[node]
        held = self._held[serial]
        held.discard(node)
        if not held:
            del self._held[serial]

    def release_all(self, serial: str) -> frozenset[str]:
        nodes = self.held_by(serial)
        for node in nodes:
            del self._holder[node]
        self._held.pop(serial, None)
        return nodes

    def held_by(self, serial: str) -> frozenset[str]:
        return frozenset(self._held.get(serial, ()))

    def snapshot(self) -> dict[str, str]:
        """Node to holder, ordered by node id."""
        return dict(sorted(self._holder.items()))

    def __len__(self) -> int:
        return len(self._holder)

    def __contains__(self, node: object) -> bool:
        return node in self._holder
