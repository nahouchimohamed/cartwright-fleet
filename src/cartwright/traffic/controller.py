"""Node-lock traffic control.

Every robot holds the lock on its current node and, each step, extends its locks along its
route up to ``lookahead`` nodes ahead, stopping at the first node another robot holds. The locked
prefix is the released *base* of the robot's order; the rest of the route is the *horizon*.
A node is unlocked once the robot has driven past it.

When robots wait on each other in a cycle, the lowest priority robot steps aside into a free
node off every route (a *detour*) and resumes once the robot it yielded to has passed.

A robot that waits behind one that has stopped for good (parked, charging) cannot expect it to
move, so after ``replan_after`` steps it looks for a way around.

Nodes can be closed from outside (see :meth:`TrafficController.set_closed`). Nobody takes the
lock on a closed node: a robot stops in front of it and detours and replans leave it out. A
route that crosses a closed node beyond the released base is replaced by one that goes round it.
A released base cannot be changed, so a robot whose base crosses a closed node is reported in
:attr:`StepResult.stranded` and the caller has to stop it and give it a new order.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from cartwright.events import DeadlockDetected, DeadlockResolved, DeadlockUnresolved, Event
from cartwright.map import Warehouse
from cartwright.routing import route_through
from cartwright.tasks.models import MAX_PRIORITY
from cartwright.traffic.deadlock import find_cycles
from cartwright.traffic.locks import LockTable, ZoneLimit
from cartwright.traffic.sidestep import find_side_step


class TrafficError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Detour:
    """A temporary side-step. The stops in ``via`` are resumed once ``partner`` has passed."""

    goal: str
    partner: str
    bay: str
    via: tuple[str, ...] = ()


@dataclass(slots=True)
class Track:
    serial: str
    route: list[str]
    pos: int = 0
    held_end: int = 0
    priority: int = 0
    wait_ticks: int = 0
    blocked_by: str | None = None
    blocked_node: str | None = None
    """The node that could not be locked, which may lie further along than the next one."""
    detour: Detour | None = None
    waypoints: tuple[str, ...] = ()
    """Nodes the route must visit in order; the last node of the route when empty."""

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

    @property
    def arrived(self) -> bool:
        return self.pos == len(self.route) - 1


@dataclass(frozen=True, slots=True)
class StepResult:
    changed: tuple[str, ...] = ()
    """Robots whose released base grew or shrank."""
    rerouted: tuple[str, ...] = ()
    """Robots whose route was replaced by traffic control (detours, closed nodes)."""
    stranded: tuple[str, ...] = ()
    """Robots whose released base crosses a closed node ahead of them."""
    deadlocks: tuple[tuple[str, ...], ...] = ()
    events: tuple[Event, ...] = ()


def _waits_on(waits: dict[str, str], start: str, target: str) -> bool:
    """Whether following who waits for whom from ``start`` leads to ``target``."""
    seen = {start}
    node = start
    while node in waits:
        node = waits[node]
        if node == target:
            return True
        if node in seen:
            return False
        seen.add(node)
    return False


def _stalled(track: Track) -> bool:
    return track.blocked_by is not None and track.held_end == track.pos


class TrafficController:
    def __init__(
        self,
        wh: Warehouse,
        *,
        lookahead: int = 4,
        side_step_depth: int = 6,
        replan_after: int = 3,
        aging_ticks: int = 50,
    ) -> None:
        if lookahead < 1:
            raise ValueError("lookahead must be at least 1")
        if side_step_depth < 1:
            raise ValueError("side_step_depth must be at least 1")
        if replan_after < 1:
            raise ValueError("replan_after must be at least 1")
        if aging_ticks < 1:
            raise ValueError("aging_ticks must be at least 1")
        self.wh = wh
        self.lookahead = lookahead
        self.side_step_depth = side_step_depth
        self.replan_after = replan_after
        self.aging_ticks = aging_ticks
        self._stations = frozenset(station.node for station in wh.stations.values())
        self.locks = LockTable(
            ZoneLimit(zone.name, wh.zone_nodes(zone.name) - self._stations, zone.capacity)
            for zone in wh.zones
            if zone.capacity is not None
        )
        self._unit_of = {
            node: zone.name
            for zone in wh.zones
            if zone.no_stop
            for node in wh.zone_nodes(zone.name)
        }
        self._closed: frozenset[str] = frozenset()
        self._tracks: dict[str, Track] = {}
        self._reported: set[tuple[str, ...]] = set()
        self._unresolved: set[tuple[str, ...]] = set()

    # -- registration -------------------------------------------------------------------------

    def add_robot(self, serial: str, node: str, *, priority: int = 0) -> None:
        if serial in self._tracks:
            raise TrafficError(f"{serial} is already tracked")
        if not self.wh.has_node(node):
            raise TrafficError(f"unknown node {node!r}")
        if not self.locks.force_lock(serial, node):
            raise TrafficError(f"{node} is held by {self.locks.holder(node)}")
        self._tracks[serial] = Track(serial, [node], priority=priority)

    def remove_robot(self, serial: str) -> None:
        self._track(serial)
        self.locks.release_all(serial)
        del self._tracks[serial]

    def set_route(
        self,
        serial: str,
        route: Sequence[str],
        *,
        priority: int | None = None,
        waypoints: Sequence[str] | None = None,
    ) -> None:
        """Replace the robot's route. It must start at the robot's current node.

        Locks that still lie on the new route are kept; the others are released. Only call this
        while the robot is not driving beyond the nodes the new route keeps. Any detour in
        progress is dropped. ``waypoints`` are the stops the route visits in order; a detour
        resumes through the ones not reached yet. They default to the end of the route.
        """
        track = self._track(serial)
        new = list(route)
        if not new or new[0] != track.node:
            raise TrafficError(f"route of {serial} must start at its node {track.node}")
        for a, b in zip(new, new[1:], strict=False):
            if not self.wh.has_edge(a, b):
                raise TrafficError(f"no edge from {a} to {b}")
        self._install_route(track, new)
        track.detour = None
        track.waypoints = tuple(waypoints) if waypoints is not None else ()
        if priority is not None:
            track.priority = priority

    def set_priority(self, serial: str, priority: int) -> None:
        self._track(serial).priority = priority

    def set_closed(self, nodes: Collection[str]) -> None:
        """Close exactly ``nodes``: no robot is given the lock on one until it is open again.

        Robots that already hold a lock on a closed node keep it, so do not use this to pull a
        robot back. A robot that stands on a closed node can still leave it.
        """
        self._closed = frozenset(nodes)

    @property
    def closed(self) -> frozenset[str]:
        return self._closed

    def clear_route(self, serial: str) -> None:
        """The robot stands still at its node; locks ahead of it are released."""
        self.set_route(serial, [self._track(serial).node])

    def _install_route(self, track: Track, new: list[str]) -> None:
        held = track.route[track.pos : track.held_end + 1]
        keep = 0
        while keep < min(len(held), len(new)) and held[keep] == new[keep]:
            keep += 1
        kept = set(new[:keep])
        for node in dict.fromkeys(held[keep:]):
            if node not in kept:
                self.locks.unlock(track.serial, node)
        track.route = new
        track.pos = 0
        track.held_end = keep - 1
        track.wait_ticks = 0
        track.blocked_by = None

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
        self.advance_to(serial, index)

    def advance_to(self, serial: str, index: int) -> None:
        """Like :meth:`advance`, for a robot that reports its position as a route index.

        Routes may visit a node twice, so the index is the unambiguous way to say where the robot
        is. Moving backwards is not possible.
        """
        track = self._track(serial)
        if index == track.pos:
            return
        if not track.pos < index < len(track.route):
            raise TrafficError(f"{serial} cannot move to route index {index} from {track.pos}")
        if index > track.held_end:
            raise TrafficError(f"{serial} reported {track.route[index]}, beyond its released nodes")
        ahead = set(track.route[index : track.held_end + 1])
        for passed in dict.fromkeys(track.route[track.pos : index]):
            if passed not in ahead:
                self.locks.unlock(serial, passed)
        track.pos = index

    def step(self, now_s: float = 0.0) -> StepResult:
        """Extend the released base of every robot and resolve deadlocks.

        Robots take locks in contention order: higher priority first, then the longer wait, then
        the serial. The order never depends on when robots were added. A deadlock (a cycle in the
        wait-for graph) is reported once, in the step that first sees it; the lowest priority
        robot with room to step aside is sent into a detour.
        """
        before = {serial: track.released for serial, track in self._tracks.items()}
        rerouted: set[str] = set()
        self._avoid_closed(rerouted)
        # Who waits for whom must be current before a detour is allowed to resume.
        for track in sorted(self._tracks.values(), key=self._contention_key):
            self._extend(track)
        self._resume_detours(rerouted)
        for track in sorted(self._tracks.values(), key=self._contention_key):
            self._extend(track)
        for track in self._tracks.values():
            track.wait_ticks = track.wait_ticks + 1 if _stalled(track) else 0
        cycles = self.deadlocks()
        events: list[Event] = [
            DeadlockDetected(at_s=now_s, robots=cycle)
            for cycle in cycles
            if cycle not in self._reported
        ]
        self._reported = set(cycles)
        events.extend(self._resolve(cycles, now_s, rerouted))
        self._replan_around_parked(rerouted)
        changed = sorted(
            serial for serial, track in self._tracks.items() if track.released != before.get(serial)
        )
        return StepResult(
            changed=tuple(changed),
            rerouted=tuple(sorted(rerouted)),
            stranded=self._stranded(),
            deadlocks=tuple(cycles),
            events=tuple(events),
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
        """The task priority plus one for every ``aging_ticks`` the robot has been held up."""
        return min(MAX_PRIORITY, track.priority + track.wait_ticks // self.aging_ticks)

    def _extend(self, track: Track) -> None:
        track.blocked_by = None
        track.blocked_node = None
        limit = min(len(track.route) - 1, track.pos + self.lookahead)
        while track.held_end < limit:
            first = track.held_end + 1
            last = self._unit_end(track, first)
            nodes = track.route[first : last + 1]
            shut = next((node for node in nodes if node in self._closed), None)
            if shut is not None:
                track.blocked_node = shut
                break
            blocked = next(
                (node for node in nodes if not self.locks.available_to(track.serial, node)), None
            )
            if blocked is not None:
                track.blocked_by = self._blocker_of(track, blocked)
                track.blocked_node = blocked
                break
            for node in nodes:
                self.locks.try_lock(track.serial, node)
            track.held_end = last

    def _unit_end(self, track: Track, first: int) -> int:
        """Route index of the last node that has to be taken together with ``first``.

        Nodes of a ``no_stop`` zone are claimed whole: the robot takes the stretch of its route
        that lies in the zone at once or waits before it. Elsewhere that is the node itself.
        """
        zone = self._unit_of.get(track.route[first])
        last = first
        if zone is not None:
            while last + 1 < len(track.route) and self._unit_of.get(track.route[last + 1]) == zone:
                last += 1
        return last

    def _blocker_of(self, track: Track, node: str) -> str | None:
        """The robot that keeps ``track`` from locking ``node``.

        That is the holder of the node. When the node is free but its zone is full, it is one of
        the robots inside: the first that waits for ``track``, since the two would never get
        past each other, otherwise the one that has waited longest.
        """
        holder = self.locks.holder(node)
        if holder is not None:
            return holder
        zone = self.locks.full_zone(track.serial, node)
        if zone is None:
            return None
        waits = self.wait_for_graph()
        inside = [serial for serial in self.locks.occupants(zone) if serial != track.serial]
        for serial in inside:
            if _waits_on(waits, serial, track.serial):
                return serial
        return max(
            inside, key=lambda serial: (self._tracks[serial].wait_ticks, serial), default=None
        )

    # -- deadlock resolution ------------------------------------------------------------------

    def _resolve(
        self, cycles: list[tuple[str, ...]], now_s: float, rerouted: set[str]
    ) -> list[Event]:
        events: list[Event] = []
        unresolved: set[tuple[str, ...]] = set()
        for cycle in cycles:
            for serial in sorted(cycle, key=self._victim_key):
                track = self._tracks[serial]
                path = self._plan_side_step(track)
                if path is None:
                    continue
                partner = track.blocked_by
                assert partner is not None
                self._begin_detour(track, path, partner)
                rerouted.add(serial)
                events.append(
                    DeadlockResolved(at_s=now_s, victim=serial, partner=partner, bay=path[-1])
                )
                break
            else:
                unresolved.add(cycle)
                if cycle not in self._unresolved:
                    events.append(DeadlockUnresolved(at_s=now_s, robots=cycle))
        self._unresolved = unresolved
        return events

    def _avoid_closed(self, rerouted: set[str]) -> None:
        """Take routes that cross a closed node beyond the released base round it.

        The new route keeps the released base and continues from the last released node. A robot
        that has no way round waits where it is until a node opens.
        """
        if not self._closed:
            return
        for serial in sorted(self._tracks):
            track = self._tracks[serial]
            if track.detour is not None or track.arrived:
                continue
            if not self._closed.intersection(track.route[track.held_end + 1 :]):
                continue
            held = {n for n, holder in self.locks.snapshot().items() if holder != serial}
            itinerary = route_through(
                self.wh,
                track.route[track.held_end],
                self._waypoints_after(track, track.held_end),
                occupied=held,
                blocked=self._closed,
            )
            if itinerary is None:
                continue
            self._install_route(
                track, track.route[track.pos : track.held_end] + list(itinerary.nodes)
            )
            rerouted.add(serial)

    def _stranded(self) -> tuple[str, ...]:
        """Robots with a closed node in their released base, not counting the one they stand on."""
        if not self._closed:
            return ()
        return tuple(
            serial
            for serial, track in sorted(self._tracks.items())
            if self._closed.intersection(track.route[track.pos + 1 : track.held_end + 1])
        )

    def _replan_around_parked(self, rerouted: set[str]) -> None:
        """Send robots that wait behind a robot at rest on a route that avoids it, if one exists."""
        for serial in sorted(self._tracks):
            track = self._tracks[serial]
            if serial in rerouted or track.detour is not None or track.arrived:
                continue
            if not _stalled(track) or track.wait_ticks < self.replan_after:
                continue
            blocker = self._tracks.get(track.blocked_by or "")
            if blocker is None or not blocker.arrived:
                continue
            if (
                track.blocked_node is None
                or self.locks.holder(track.blocked_node) != blocker.serial
            ):
                continue
            held = {n for n, holder in self.locks.snapshot().items() if holder != serial}
            itinerary = route_through(
                self.wh,
                track.node,
                self._pending_waypoints(track),
                occupied=held,
                blocked=self._closed,
            )
            if itinerary is None or blocker.node in itinerary.nodes[1:]:
                continue
            self._install_route(track, list(itinerary.nodes))
            self._extend(track)
            rerouted.add(serial)

    def find_bay(self, serial: str) -> list[str] | None:
        """Path from a robot to the nearest node clear of every route and station, if one is near.

        It is where a robot at rest can go to make room, the same search a detour uses.
        """
        return self._plan_side_step(self._track(serial))

    def clearing_robots(self, serial: str, idle: Collection[str]) -> tuple[str, ...]:
        """Robots in ``idle`` that stand between ``serial`` and the nearest bay.

        A robot at rest in a dead end cannot make room while another one at rest blocks the way
        out. Those on the shortest way to a bay have to step aside first.
        """
        path = self._plan_side_step(self._track(serial), through=frozenset(idle))
        if path is None:
            return ()
        holders = (self.locks.holder(node) for node in path[1:-1])
        return tuple(dict.fromkeys(h for h in holders if h is not None and h != serial))

    def _victim_key(self, serial: str) -> tuple[int, int, str]:
        """Lowest priority first; of equals the robot that has waited less yields."""
        track = self._tracks[serial]
        return (self._effective_priority(track), track.wait_ticks, serial)

    def _plan_side_step(
        self, track: Track, through: frozenset[str] = frozenset()
    ) -> list[str] | None:
        avoid = set(self._stations)
        reach = self.lookahead + self.side_step_depth
        for other in self._tracks.values():
            nodes = other.remaining
            avoid.update(nodes if other is track else nodes[: reach + 1])
        return find_side_step(
            self.wh,
            track.node,
            usable=lambda node: (
                node not in self._closed
                and (
                    self.locks.available_to(track.serial, node)
                    or self.locks.holder(node) in through
                )
            ),
            avoid=avoid,
            max_depth=self.side_step_depth,
        )

    def _begin_detour(self, track: Track, path: list[str], partner: str) -> None:
        via = track.detour.via if track.detour else self._pending_waypoints(track)
        self._install_route(track, path)
        track.detour = Detour(goal=via[-1], partner=partner, bay=path[-1], via=via)
        self._extend(track)

    @staticmethod
    def _pending_waypoints(track: Track) -> tuple[str, ...]:
        """Stops the robot still has to reach: those after its position on the route."""
        return TrafficController._waypoints_after(track, track.pos)

    @staticmethod
    def _waypoints_after(track: Track, position: int) -> tuple[str, ...]:
        """Stops that lie beyond route index ``position``.

        A route made after the robot passed a stop no longer contains it, so a stop that cannot be
        found is one that lies behind the robot.
        """
        pending: list[str] = []
        index = 0
        for waypoint in track.waypoints:
            try:
                index = track.route.index(waypoint, index)
            except ValueError:
                continue
            if index > position:
                pending.append(waypoint)
        return tuple(pending) or (track.route[-1],)

    def _resume_detours(self, rerouted: set[str]) -> None:
        waits = self.wait_for_graph()
        for serial in sorted(self._tracks):
            track = self._tracks[serial]
            detour = track.detour
            if detour is None or not track.arrived:
                continue
            partner = self._tracks.get(detour.partner)
            # A partner that waits, however indirectly, for this robot will not pass while it stays.
            in_the_way = partner is not None and _waits_on(waits, detour.partner, serial)
            ahead = set(partner.route[partner.pos + 1 :]) if partner and not in_the_way else set()
            held = {n for n, holder in self.locks.snapshot().items() if holder != serial}
            via = detour.via or (detour.goal,)
            itinerary = route_through(
                self.wh, track.node, via, occupied=held | ahead, blocked=self._closed
            )
            if itinerary is None:
                if self._closed and route_through(self.wh, track.node, via) is not None:
                    continue  # a closed node is in the way, the robot waits for it to open
                track.detour = None
                continue
            route = list(itinerary.nodes)
            if ahead.intersection(route[1:]):
                continue
            self._install_route(track, route)
            track.waypoints = detour.via
            track.detour = None
            rerouted.add(serial)

    # -- queries ------------------------------------------------------------------------------

    def robots(self) -> list[str]:
        return sorted(self._tracks)

    def has_robot(self, serial: str) -> bool:
        return serial in self._tracks

    def position(self, serial: str) -> str:
        return self._track(serial).node

    def released(self, serial: str) -> tuple[str, ...]:
        return self._track(serial).released

    def route(self, serial: str) -> tuple[str, ...]:
        """The whole route, including nodes the robot has already passed."""
        return tuple(self._track(serial).route)

    def route_index(self, serial: str) -> int:
        """Where the robot stands on :meth:`route`."""
        return self._track(serial).pos

    def held_end(self, serial: str) -> int:
        """Index on :meth:`route` of the last node the robot may drive to."""
        return self._track(serial).held_end

    def remaining(self, serial: str) -> tuple[str, ...]:
        return self._track(serial).remaining

    def blocked_by(self, serial: str) -> str | None:
        return self._track(serial).blocked_by

    def waiting_for(self, serial: str) -> str | None:
        """The node a robot that cannot release a single node ahead is waiting to lock."""
        track = self._track(serial)
        return track.blocked_node if _stalled(track) else None

    def shut_in_front(self, serial: str) -> str | None:
        """The closed node that keeps the robot from releasing anything beyond its base."""
        track = self._track(serial)
        node = track.blocked_node
        return node if node in self._closed and track.blocked_by is None else None

    def wait_ticks(self, serial: str) -> int:
        """Consecutive steps the robot has been unable to release a single node ahead."""
        return self._track(serial).wait_ticks

    def priority(self, serial: str) -> int:
        return self._effective_priority(self._track(serial))

    def detour(self, serial: str) -> Detour | None:
        return self._track(serial).detour

    def holder(self, node: str) -> str | None:
        return self.locks.holder(node)

    def _track(self, serial: str) -> Track:
        try:
            return self._tracks[serial]
        except KeyError:
            raise TrafficError(f"unknown robot {serial}") from None
