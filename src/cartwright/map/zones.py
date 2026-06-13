"""Zones: rectangles of the map with a limit on how many robots may be inside at once."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cartwright.map.errors import MapError


@dataclass(frozen=True)
class Zone:
    """Cells inside ``rect`` (x0, y0, x1, y1 inclusive) that take at most ``capacity`` robots.

    A robot is inside while it holds a cell of the zone. Cells with a station do not count: a
    robot standing at a charger or a dock is at rest, not in anybody's way. ``capacity`` of
    ``None`` leaves the zone unlimited.

    A ``no_stop`` zone is entered as a unit: a robot may only step into it when it can lock every
    cell its route has inside the zone, so it never stands in the zone waiting for the next cell.
    A parking pocket and its mouth, or a crossing, are zones of that kind.
    """

    name: str
    rect: tuple[int, int, int, int]
    capacity: int | None = None
    no_stop: bool = False

    def contains(self, x: int, y: int) -> bool:
        x0, y0, x1, y1 = self.rect
        return x0 <= x <= x1 and y0 <= y <= y1


def parse_zone(entry: Any, index: int) -> Zone:
    where = f"zones[{index}]"
    if not isinstance(entry, Mapping):
        raise MapError([f"{where} must be a mapping"])
    unknown = sorted(set(entry) - {"name", "rect", "capacity", "no_stop"})
    if unknown:
        raise MapError([f"{where} has unknown keys {unknown}"])
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        raise MapError([f"{where}.name must be a non-empty string"])
    rect = entry.get("rect")
    if not (isinstance(rect, list) and len(rect) == 4 and all(_is_int(v) for v in rect)):
        raise MapError([f"{where}.rect must be [x0, y0, x1, y1]"])
    capacity = entry.get("capacity")
    if capacity is not None and not (_is_int(capacity) and capacity >= 1):
        raise MapError([f"{where}.capacity must be a whole number of at least 1"])
    no_stop = entry.get("no_stop", False)
    if not isinstance(no_stop, bool):
        raise MapError([f"{where}.no_stop must be true or false"])
    return Zone(
        name=name, rect=(rect[0], rect[1], rect[2], rect[3]), capacity=capacity, no_stop=no_stop
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
