"""Warehouse maps: an ASCII grid of shelves and aisles plus named stations.

Every aisle cell is a node called ``x{col}y{row}``. Moving to a neighbouring node takes one
tick. Neighbours are always listed in the order east, south, west, north so routing is
deterministic.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SHELF = "#"
AISLE = "."
STATION_KINDS = ("charger", "standby", "dock", "pick_bay")
_STEPS = ((1, 0), (0, 1), (-1, 0), (0, -1))
_ALLOWED_KEYS = {"name", "cell_size_m", "grid", "stations"}


class MapError(ValueError):
    """The map definition is invalid. ``errors`` lists every problem found."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def node_id(x: int, y: int) -> str:
    return f"x{x}y{y}"


@dataclass(frozen=True)
class Station:
    name: str
    kind: str
    node: str


class Warehouse:
    """Immutable grid graph with named stations."""

    def __init__(
        self,
        name: str,
        grid: Sequence[str],
        stations: Iterable[Station] = (),
        cell_size_m: float = 1.0,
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
        self._adjacent = {
            node: tuple(
                other for dx, dy in _STEPS if (other := node_id(x + dx, y + dy)) in self._coords
            )
            for node, (x, y) in self._coords.items()
        }
        station_list = list(stations)
        errors = self._station_errors(station_list)
        if errors:
            raise MapError(errors)
        self.stations = {station.name: station for station in station_list}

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
            if station.node not in self._coords:
                errors.append(f"station {station.name!r} is not on a free cell ({station.node})")
            else:
                placed.append(station)
        if placed:
            reached = self._reachable_from(placed[0].node)
            for station in placed[1:]:
                if station.node not in reached:
                    errors.append(
                        f"station {station.name!r} is not reachable from {placed[0].name!r}"
                    )
        return errors

    def _reachable_from(self, start: str) -> set[str]:
        seen = {start}
        frontier = [start]
        while frontier:
            node = frontier.pop()
            for other in self._adjacent[node]:
                if other not in seen:
                    seen.add(other)
                    frontier.append(other)
        return seen

    def has_node(self, node: str) -> bool:
        return node in self._coords

    def coords(self, node: str) -> tuple[int, int]:
        return self._coords[node]

    def position_m(self, node: str) -> tuple[float, float]:
        x, y = self._coords[node]
        return x * self.cell_size_m, y * self.cell_size_m

    def neighbors(self, node: str) -> tuple[str, ...]:
        return self._adjacent[node]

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
    stations = [_parse_station(entry, i) for i, entry in enumerate(data.get("stations") or [])]
    return Warehouse(
        name=str(data.get("name", "unnamed")),
        grid=grid,
        stations=stations,
        cell_size_m=float(data.get("cell_size_m", 1.0)),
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
