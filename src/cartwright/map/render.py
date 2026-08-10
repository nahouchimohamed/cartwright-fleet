"""Dependency-free SVG rendering of a warehouse layout with optional routes.

Output is deterministic (integer coordinates, sorted iteration) so it can be compared with
golden files.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape

from cartwright.map.warehouse import SHELF, Warehouse

CELL = 24
STATION_COLORS = {
    "charger": "#2e9e5b",
    "standby": "#8a8f98",
    "dock": "#c97a1a",
    "pick_bay": "#3b6fd4",
}
ROUTE_COLORS = ("#d94f4f", "#3b6fd4", "#2e9e5b", "#a14fd9", "#c97a1a", "#1a9ea8")
_ARROW_HALF = 4


def render_svg(
    wh: Warehouse,
    routes: Mapping[str, Sequence[str]] | None = None,
    *,
    title: str | None = None,
) -> str:
    """Render the layout. ``routes`` maps a label to a node list drawn as a polyline."""
    routes = routes or {}
    for label, route in routes.items():
        for node in route:
            if not wh.has_node(node):
                raise ValueError(f"route {label!r} uses unknown node {node!r}")
    width, height = wh.width * CELL, wh.height * CELL
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="sans-serif" font-size="10">'
    ]
    if title:
        out.append(f"<title>{escape(title)}</title>")
    out.append(f'<rect width="{width}" height="{height}" fill="#f4f5f7"/>')
    out.extend(_shelves(wh))
    out.extend(_lanes(wh))
    out.extend(_stations(wh))
    out.extend(_routes(wh, routes))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _shelves(wh: Warehouse) -> list[str]:
    out = ['<g id="shelves" fill="#9aa1ad">']
    for y, row in enumerate(wh.grid):
        x = 0
        while x < wh.width:
            if row[x] != SHELF:
                x += 1
                continue
            start = x
            while x < wh.width and row[x] == SHELF:
                x += 1
            out.append(
                f'<rect x="{start * CELL + 1}" y="{y * CELL + 1}" '
                f'width="{(x - start) * CELL - 2}" height="{CELL - 2}" rx="3"/>'
            )
    out.append("</g>")
    return out


def _lanes(wh: Warehouse) -> list[str]:
    """One arrow per lane cell, pointing the way of the narrowest rule that covers the cell."""
    arrows: dict[tuple[int, int], tuple[int, str]] = {}
    for rule in wh.one_way:
        x0, y0, x1, y1 = rule.rect
        area = (x1 - x0 + 1) * (y1 - y0 + 1)
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                if (x, y) not in arrows or area < arrows[(x, y)][0]:
                    arrows[(x, y)] = (area, rule.direction)
    out = ['<g id="one-way" fill="#c3c8d1">']
    for (x, y), (_, direction) in sorted(arrows.items(), key=lambda item: item[0][::-1]):
        cx, cy = x * CELL + CELL // 2, y * CELL + CELL // 2
        out.append(f'<polygon points="{_arrow(cx, cy, direction)}"/>')
    out.append("</g>")
    return out


def _arrow(cx: int, cy: int, direction: str) -> str:
    h = _ARROW_HALF
    points = {
        "E": [(cx - h, cy - h), (cx + h, cy), (cx - h, cy + h)],
        "W": [(cx + h, cy - h), (cx - h, cy), (cx + h, cy + h)],
        "S": [(cx - h, cy - h), (cx + h, cy - h), (cx, cy + h)],
        "N": [(cx - h, cy + h), (cx + h, cy + h), (cx, cy - h)],
    }[direction]
    return " ".join(f"{px},{py}" for px, py in points)


def _stations(wh: Warehouse) -> list[str]:
    out = ['<g id="stations" text-anchor="middle" fill="#ffffff">']
    for name in sorted(wh.stations):
        station = wh.stations[name]
        x, y = wh.coords(station.node)
        color = STATION_COLORS.get(station.kind, "#555555")
        out.append(
            f'<rect x="{x * CELL + 3}" y="{y * CELL + 3}" width="{CELL - 6}" height="{CELL - 6}" '
            f'rx="3" fill="{color}"><title>{escape(name)}</title></rect>'
        )
        out.append(
            f'<text x="{x * CELL + CELL // 2}" y="{y * CELL + CELL // 2 + 4}">'
            f"{station.kind[0].upper()}</text>"
        )
    out.append("</g>")
    return out


def _routes(wh: Warehouse, routes: Mapping[str, Sequence[str]]) -> list[str]:
    out = ['<g id="routes" fill="none" stroke-width="3" stroke-linecap="round">']
    for index, label in enumerate(sorted(routes)):
        route = routes[label]
        if not route:
            continue
        color = ROUTE_COLORS[index % len(ROUTE_COLORS)]
        points = " ".join(_center(wh, node) for node in route)
        out.append(
            f'<polyline points="{points}" stroke="{color}">'
            f"<title>{escape(label)}</title></polyline>"
        )
        sx, sy = _center(wh, route[0]).split(",")
        out.append(f'<circle cx="{sx}" cy="{sy}" r="4" fill="{color}" stroke="none"/>')
    out.append("</g>")
    return out


def _center(wh: Warehouse, node: str) -> str:
    x, y = wh.coords(node)
    return f"{x * CELL + CELL // 2},{y * CELL + CELL // 2}"
