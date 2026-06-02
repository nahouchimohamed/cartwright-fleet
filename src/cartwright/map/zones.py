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
    """

    name: str
    rect: tuple[int, int, int, int]
    capacity: int | None = None

    def contains(self, x: int, y: int) -> bool:
        x0, y0, x1, y1 = self.rect
        return x0 <= x <= x1 and y0 <= y <= y1


def parse_zone(entry: Any, index: int) -> Zone:
    where = f"zones[{index}]"
    if not isinstance(entry, Mapping):
        raise MapError([f"{where} must be a mapping"])
    unknown = sorted(set(entry) - {"name", "rect", "capacity"})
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
    return Zone(name=name, rect=(rect[0], rect[1], rect[2], rect[3]), capacity=capacity)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
