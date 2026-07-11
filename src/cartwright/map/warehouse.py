"""Warehouse maps: an ASCII grid of shelves and aisles plus named stations.

Every aisle cell is a node called ``x{col}y{row}``. Moving to a neighbouring node takes one
tick. Neighbours are always listed in the order east, south, west, north so routing is
deterministic. One-way rules remove edges, so the graph is directed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from cartwright.map.errors import MapError
from cartwright.map.zones import Zone, parse_zone

SHELF = "#"
AISLE = "."
STATION_KINDS = ("charger", "standby", "dock", "pick_bay")
DIRECTIONS = {"E": (1, 0), "S": (0, 1), "W": (-1, 0), "N": (0, -1)}
_STEPS = tuple(DIRECTIONS.values())
_ALLOWED_KEYS = {"name", "cell_size_m", "grid", "stations", "one_way", "blocked", "zones"}


def node_id(x: int, y: int) -> str:
    return f"x{x}y{y}"


@dataclass(frozen=True)
class Station:
    name: str
    kind: str
    node: str


@dataclass(frozen=True)
class OneWay:
    """Inside ``rect`` (x0, y0, x1, y1 inclusive) edges may only point along ``direction``."""

    rect: tuple[int, int, int, int]
    direction: str

    def forbids(self, x: int, y: int, dx: int, dy: int) -> bool:
        x0, y0, x1, y1 = self.rect
        inside = x0 <= x <= x1 and y0 <= y <= y1 and x0 <= x + dx <= x1 and y0 <= y + dy <= y1
        fx, fy = DIRECTIONS[self.direction]
        return inside and (dx, dy) == (-fx, -fy)


class Warehouse:
    """Immutable directed grid graph with named stations."""

    def __init__(
        self,
        name: str,
        grid: Sequence[str],
        stations: Iterable[Station] = (),
        cell_size_m: float = 1.0,
        one_way: Iterable[OneWay] = (),
        blocked: Iterable[str] = (),
        zones: Iterable[Zone] = (),
    ) -> None:
        rows = list(grid)
        _check_grid(rows)
        self.name = name
        self.grid = tuple(rows)
        self.width = len(rows[0])
        self.height = len(rows)
        self.cell_size_m = cell_size_m
        free = [(x, y) for y, row in enumerate(rows) for x, ch in enumerate(row) if ch == AISLE]
        self.nodes = tuple(node_id(x, y) for x, y in free)
        self._coords = {node_id(x, y): (x, y) for x, y in free}
        self.one_way = tuple(one_way)
        self.blocked = frozenset(blocked)
        self.zones = tuple(zones)
        errors = self._overlay_errors()
        if errors:
            raise MapError(errors)
        self._adjacent = self._build_successors()
        predecessors: dict[str, list[str]] = {node: [] for node in self._coords}
        for node, targets in self._adjacent.items():
            for other in targets:
                predecessors[other].append(node)
        self._predecessors = {node: tuple(found) for node, found in predecessors.items()}
        station_list = list(stations)
        errors = self._station_errors(station_list)
        if errors:
            raise MapError(errors)
        self.stations = {station.name: station for station in station_list}

    def _overlay_errors(self) -> list[str]:
        errors: list[str] = []
        for i, rule in enumerate(self.one_way):
            x0, y0, x1, y1 = rule.rect
            if not (0 <= x0 <= x1 < self.width and 0 <= y0 <= y1 < self.height):
                errors.append(f"one_way[{i}] rect {list(rule.rect)} is inverted or off the grid")
            if rule.direction not in DIRECTIONS:
                errors.append(f"one_way[{i}] direction {rule.direction!r} is not one of E, S, W, N")
        for node in sorted(self.blocked - self._coords.keys()):
            errors.append(f"blocked cell {node} is not a free cell")
        errors.extend(self._zone_errors())
        return errors

    def _zone_errors(self) -> list[str]:
        errors: list[str] = []
        seen: set[str] = set()
        for zone in self.zones:
            if zone.name in seen:
                errors.append(f"duplicate zone name {zone.name!r}")
            seen.add(zone.name)
            x0, y0, x1, y1 = zone.rect
            if not (0 <= x0 <= x1 < self.width and 0 <= y0 <= y1 < self.height):
                errors.append(
                    f"zone {zone.name!r} rect {list(zone.rect)} is inverted or off the grid"
                )
            elif not self._cells_in(zone):
                errors.append(f"zone {zone.name!r} has no free cell")
        errors.extend(self._overlap_errors())
        return errors

    def _overlap_errors(self) -> list[str]:
        """Each cell is in one ``no_stop`` zone at most, so a zone can always be claimed whole."""
        errors: list[str] = []
        owner: dict[str, str] = {}
        for zone in self.zones:
            if not zone.no_stop:
                continue
            x0, y0, x1, y1 = zone.rect
            if not (0 <= x0 <= x1 < self.width and 0 <= y0 <= y1 < self.height):
                continue
            for node in self._cells_in(zone):
                other = owner.setdefault(node, zone.name)
                if other != zone.name:
                    errors.append(f"no_stop zones {other!r} and {zone.name!r} share cell {node}")
                    break
        return errors

    def _cells_in(self, zone: Zone) -> list[str]:
        return [node for node, (x, y) in self._coords.items() if zone.contains(x, y)]

    def _build_successors(self) -> dict[str, tuple[str, ...]]:
        successors: dict[str, tuple[str, ...]] = {}
        for node, (x, y) in self._coords.items():
            targets = []
            if node not in self.blocked:
                for dx, dy in _STEPS:
                    other = node_id(x + dx, y + dy)
                    if other not in self._coords or other in self.blocked:
                        continue
                    if any(rule.forbids(x, y, dx, dy) for rule in self.one_way):
                        continue
                    targets.append(other)
            successors[node] = tuple(targets)
        return successors

    def _station_errors(self, stations: list[Station]) -> list[str]:
        errors: list[str] = []
        seen: set[str] = set()
        placed: list[Station] = []
        for station in stations:
            if station.name in seen:
                errors.append(f"duplicate station name {station.name!r}")
            seen.add(station.name)
            if station.kind not in STATION_KINDS:
                errors.append(f"station {station.name!r} has unknown kind {station.kind!r}")
            if station.node not in self._coords or station.node in self.blocked:
                errors.append(f"station {station.name!r} is not on a free cell ({station.node})")
            else:
                placed.append(station)
        if placed:
            first = placed[0]
            forward = self._reach(first.node, self._adjacent)
            backward = self._reach(first.node, self._predecessors)
            for station in placed[1:]:
                if station.node not in forward:
                    errors.append(f"station {station.name!r} is not reachable from {first.name!r}")
                if station.node not in backward:
                    errors.append(f"station {station.name!r} cannot reach {first.name!r}")
        return errors

    @staticmethod
    def _reach(start: str, edges: Mapping[str, tuple[str, ...]]) -> set[str]:
        seen = {start}
        frontier = [start]
        while frontier:
            node = frontier.pop()
            for other in edges[node]:
                if other not in seen:
                    seen.add(other)
                    frontier.append(other)
        return seen

    def cut_off(self) -> list[str]:
        """Free cells outside the largest group of cells that can all reach one another.

        A robot may drive into such a cell and never get out, or the cell can never be reached.
        Blocked cells are not reported.
        """
        order: list[str] = []
        seen: set[str] = set()
        for start in self.nodes:
            if start in seen:
                continue
            seen.add(start)
            stack = [(start, iter(self._adjacent[start]))]
            while stack:
                node, successors = stack[-1]
                for other in successors:
                    if other not in seen:
                        seen.add(other)
                        stack.append((other, iter(self._adjacent[other])))
                        break
                else:
                    order.append(node)
                    stack.pop()
        largest: list[str] = []
        assigned: set[str] = set()
        for start in reversed(order):
            if start in assigned:
                continue
            assigned.add(start)
            component, frontier = [start], [start]
            while frontier:
                for other in self._predecessors[frontier.pop()]:
                    if other not in assigned:
                        assigned.add(other)
                        component.append(other)
                        frontier.append(other)
            if len(component) > len(largest):
                largest = component
        inside = set(largest)
        return [node for node in self.nodes if node not in inside and node not in self.blocked]

    def has_node(self, node: str) -> bool:
        return node in self._coords

    def zone_nodes(self, name: str) -> frozenset[str]:
        """Every free cell inside the zone ``name``, stations included."""
        for zone in self.zones:
            if zone.name == name:
                return frozenset(self._cells_in(zone))
        raise MapError([f"unknown zone {name!r}"])

    def coords(self, node: str) -> tuple[int, int]:
        return self._coords[node]

    def position_m(self, node: str) -> tuple[float, float]:
        x, y = self._coords[node]
        return x * self.cell_size_m, y * self.cell_size_m

    def neighbors(self, node: str) -> tuple[str, ...]:
        """Nodes reachable in one move (edge direction respected)."""
        return self._adjacent[node]

    def predecessors(self, node: str) -> tuple[str, ...]:
        """Nodes from which ``node`` is reachable in one move."""
        return self._predecessors[node]

    def has_edge(self, a: str, b: str) -> bool:
        return b in self._adjacent[a]

    def is_blocked(self, node: str) -> bool:
        return node in self.blocked

    def manhattan(self, a: str, b: str) -> int:
        ax, ay = self._coords[a]
        bx, by = self._coords[b]
        return abs(ax - bx) + abs(ay - by)

    def is_shelf(self, x: int, y: int) -> bool:
        return 0 <= y < self.height and 0 <= x < self.width and self.grid[y][x] == SHELF

    def stations_of(self, kind: str) -> list[Station]:
        return [s for s in self.stations.values() if s.kind == kind]

    def resolve(self, location: str) -> str:
        """Node id for a station name or a node id."""
        station = self.stations.get(location)
        if station is not None:
            return station.node
        if location in self._coords:
            return location
        raise MapError([f"unknown location {location!r}"])


def _check_grid(rows: list[str]) -> None:
    if not rows or not rows[0]:
        raise MapError(["grid is empty"])
    width = len(rows[0])
    errors: list[str] = []
    for y, row in enumerate(rows):
        if len(row) != width:
            errors.append(f"grid row {y} has width {len(row)}, expected {width}")
        bad = sorted(set(row) - {SHELF, AISLE})
        if bad:
            errors.append(f"grid row {y} has unknown characters {bad}")
    if errors:
        raise MapError(errors)


def parse_warehouse(data: Mapping[str, Any]) -> Warehouse:
    """Build a warehouse from the decoded YAML mapping."""
    if not isinstance(data, Mapping):
        raise MapError(["map definition must be a mapping"])
    unknown = sorted(set(data) - _ALLOWED_KEYS)
    if unknown:
        raise MapError([f"unknown map keys: {unknown}"])
    grid = data.get("grid")
    if not isinstance(grid, list) or not all(isinstance(row, str) for row in grid):
        raise MapError(["grid must be a list of strings"])
    blocked = data.get("blocked") or []
    if not isinstance(blocked, list) or not all(isinstance(n, str) for n in blocked):
        raise MapError(["blocked must be a list of node ids"])
    return Warehouse(
        name=str(data.get("name", "unnamed")),
        grid=grid,
        stations=[_parse_station(entry, i) for i, entry in enumerate(data.get("stations") or [])],
        cell_size_m=float(data.get("cell_size_m", 1.0)),
        one_way=[_parse_one_way(entry, i) for i, entry in enumerate(data.get("one_way") or [])],
        blocked=blocked,
        zones=[parse_zone(entry, i) for i, entry in enumerate(data.get("zones") or [])],
    )


def _parse_station(entry: Any, index: int) -> Station:
    where = f"stations[{index}]"
    if not isinstance(entry, Mapping):
        raise MapError([f"{where} must be a mapping"])
    at = entry.get("at")
    if not (isinstance(at, list) and len(at) == 2 and all(isinstance(v, int) for v in at)):
        raise MapError([f"{where}.at must be [x, y]"])
    name, kind = entry.get("name"), entry.get("kind")
    if not isinstance(name, str) or not isinstance(kind, str):
        raise MapError([f"{where} needs string name and kind"])
    return Station(name=name, kind=kind, node=node_id(at[0], at[1]))


def _parse_one_way(entry: Any, index: int) -> OneWay:
    where = f"one_way[{index}]"
    if not isinstance(entry, Mapping):
        raise MapError([f"{where} must be a mapping"])
    rect = entry.get("rect")
    if not (isinstance(rect, list) and len(rect) == 4 and all(isinstance(v, int) for v in rect)):
        raise MapError([f"{where}.rect must be [x0, y0, x1, y1]"])
    direction = entry.get("direction")
    if not isinstance(direction, str):
        raise MapError([f"{where}.direction must be one of E, S, W, N"])
    return OneWay(rect=(rect[0], rect[1], rect[2], rect[3]), direction=direction)


def load_warehouse(path: str | Path) -> Warehouse:
    """Load a map from a YAML file."""
    path = Path(path)
    if not path.is_file():
        raise MapError([f"map file not found: {path}"])
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise MapError([f"invalid YAML in {path}: {exc}"]) from exc
    return parse_warehouse(data)
