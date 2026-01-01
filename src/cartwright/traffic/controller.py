"""Node-lock traffic control.

Every robot holds the lock on its current node and, each step, extends its locks along its
route up to ``lookahead`` nodes ahead, stopping at the first node another robot holds. The locked
prefix is the released *base* of the robot's order; the rest of the route is the *horizon*.
A node is unlocked once the robot has driven past it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from cartwright.events import DeadlockDetected, Event
from cartwright.map import Warehouse
from cartwright.traffic.deadlock import find_cycles
from cartwright.traffic.locks import LockTable


class TrafficError(RuntimeError):
    pass


@dataclass(slots=True)
class Track:
    serial: str
    route: list[str]
    pos: int = 0
    held_end: int = 0
    priority: int = 0
    wait_ticks: int = 0
    blocked_by: str | None = None

    @property
    def node(self) -> str:
        return self.route[self.pos]

    @property
    def released(self) -> tuple[str, ...]:
        """Nodes the robot may drive through, starting at its current node."""
        return tuple(self.route[self.pos : self.held_end + 1])

    @property
    def remaining(self) -> tuple[str, ...]:
        return tuple(self.route[self.pos :])


@dataclass(frozen=True, slots=True)
class StepResult:
    changed: tuple[str, ...] = ()
    deadlocks: tuple[tuple[str, ...], ...] = ()
    events: tuple[Event, ...] = ()


def _stalled(track: Track) -> bool:
    return track.blocked_by is not None and track.held_end == track.pos


class TrafficController:
    def __init__(self, wh: Warehouse, *, lookahead: int = 4) -> None:
        if lookahead < 1:
            raise ValueError("lookahead must be at least 1")
        self.wh = wh
        self.lookahead = lookahead
        self.locks = LockTable()
        self._tracks: dict[str, Track] = {}
        self._reported: set[tuple[str, ...]] = set()

    # -- registration -------------------------------------------------------------------------

    def add_robot(self, serial: str, node: str, *, priority: int = 0) -> None:
        if serial in self._tracks:
            raise TrafficError(f"{serial} is already tracked")
        if not self.wh.has_node(node):
            raise TrafficError(f"unknown node {node!r}")
        if not self.locks.try_lock(serial, node):
            raise TrafficError(f"{node} is held by {self.locks.holder(node)}")
        self._tracks[serial] = Track(serial, [node], priority=priority)

    def remove_robot(self, serial: str) -> None:
        self._track(serial)
        self.locks.release_all(serial)
        del self._tracks[serial]

    def set_route(self, serial: str, route: Sequence[str], *, priority: int | None = None) -> None:
        """Replace the robot's route. It must start at the robot's current node.

        Locks that still lie on the new route are kept; the others are released. Only call this
        while the robot is not driving beyond the nodes the new route keeps.
        """
        track = self._track(serial)
        new = list(route)
        if not new or new[0] != track.node:
            raise TrafficError(f"route of {serial} must start at its node {track.node}")
        for a, b in zip(new, new[1:], strict=False):
            if not self.wh.has_edge(a, b):
                raise TrafficError(f"no edge from {a} to {b}")
        held = track.route[track.pos : track.held_end + 1]
        keep = 0
        while keep < min(len(held), len(new)) and held[keep] == new[keep]:
            keep += 1
        for node in held[keep:]:
            self.locks.unlock(serial, node)
        track.route = new
        track.pos = 0
        track.held_end = keep - 1
        track.wait_ticks = 0
        track.blocked_by = None
        if priority is not None:
            track.priority = priority

    def clear_route(self, serial: str) -> None:
        """The robot stands still at its node; locks ahead of it are released."""
        self.set_route(serial, [self._track(serial).node])

    # -- movement -----------------------------------------------------------------------------

    def advance(self, serial: str, node: str) -> None:
        """The robot reports ``node`` as its last reached node; nodes behind it are unlocked."""
        track = self._track(serial)
        if node == track.node:
            return
        try:
            index = track.route.index(node, track.pos)
        except ValueError:
            raise TrafficError(f"{serial} reported {node}, which is not on its route") from None
        if index > track.held_end:
            raise TrafficError(f"{serial} reported {node}, beyond its released nodes")
        ahead = set(track.route[index : track.held_end + 1])
        for passed in track.route[track.pos : index]:
            if passed not in ahead:
                self.locks.unlock(serial, passed)
        track.pos = index

    def step(self, now_s: float = 0.0) -> StepResult:
        """Extend the released base of every robot. Returns the robots whose base changed.

        Robots take locks in contention order: higher priority first, then the longer wait, then
        the serial. The order never depends on when robots were added. Deadlocks (cycles in the
        wait-for graph) are reported once, in the step that first sees them.
        """
        order = sorted(self._tracks.values(), key=self._contention_key)
        changed = []
        for track in order:
            before = track.held_end
            self._extend(track)
            if track.held_end != before:
                changed.append(track.serial)
        for track in order:
            track.wait_ticks = track.wait_ticks + 1 if _stalled(track) else 0
        cycles = self.deadlocks()
        events: list[Event] = [
            DeadlockDetected(at_s=now_s, robots=cycle)
            for cycle in cycles
            if cycle not in self._reported
        ]
        self._reported = set(cycles)
        return StepResult(
            changed=tuple(sorted(changed)), deadlocks=tuple(cycles), events=tuple(events)
        )

    def wait_for_graph(self) -> dict[str, str]:
        """Stalled robot to the robot holding the node it needs next."""
        return {
            track.serial: track.blocked_by
            for track in self._tracks.values()
            if _stalled(track) and track.blocked_by is not None
        }

    def deadlocks(self) -> list[tuple[str, ...]]:
        return find_cycles(self.wait_for_graph())

    def _contention_key(self, track: Track) -> tuple[int, int, str]:
        return (-self._effective_priority(track), -track.wait_ticks, track.serial)

    def _effective_priority(self, track: Track) -> int:
        return track.priority

    def _extend(self, track: Track) -> None:
        track.blocked_by = None
        limit = min(len(track.route) - 1, track.pos + self.lookahead)
        while track.held_end < limit:
            node = track.route[track.held_end + 1]
            if not self.locks.try_lock(track.serial, node):
                track.blocked_by = self.locks.holder(node)
                break
            track.held_end += 1

    # -- queries ------------------------------------------------------------------------------

    def robots(self) -> list[str]:
        return sorted(self._tracks)

    def has_robot(self, serial: str) -> bool:
        return serial in self._tracks

    def position(self, serial: str) -> str:
        return self._track(serial).node

    def released(self, serial: str) -> tuple[str, ...]:
        return self._track(serial).released

    def remaining(self, serial: str) -> tuple[str, ...]:
        return self._track(serial).remaining

    def blocked_by(self, serial: str) -> str | None:
        return self._track(serial).blocked_by

    def wait_ticks(self, serial: str) -> int:
        """Consecutive steps the robot has been unable to release a single node ahead."""
        return self._track(serial).wait_ticks

    def priority(self, serial: str) -> int:
        return self._effective_priority(self._track(serial))

    def holder(self, node: str) -> str | None:
        return self.locks.holder(node)

    def _track(self, serial: str) -> Track:
        try:
            return self._tracks[serial]
        except KeyError:
            raise TrafficError(f"unknown robot {serial}") from None
