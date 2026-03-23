"""Map endpoints: the layout as JSON for clients and as SVG for people."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from cartwright.api.auth import READ
from cartwright.api.service import ServiceDep
from cartwright.map import Warehouse
from cartwright.map.render import render_svg

router = APIRouter(prefix="/v1", tags=["map"])


def map_to_dict(wh: Warehouse) -> dict[str, Any]:
    return {
        "name": wh.name,
        "width": wh.width,
        "height": wh.height,
        "cell_size_m": wh.cell_size_m,
        "grid": list(wh.grid),
        "stations": [
            {"name": s.name, "kind": s.kind, "node": s.node}
            for s in sorted(wh.stations.values(), key=lambda s: s.name)
        ],
        "one_way": [{"rect": list(rule.rect), "direction": rule.direction} for rule in wh.one_way],
        "blocked": sorted(wh.blocked),
    }


@router.get("/map", dependencies=[READ])
async def get_map(service: ServiceDep) -> dict[str, Any]:
    return map_to_dict(service.manager.wh)


@router.get("/map.svg", dependencies=[READ])
async def get_map_svg(service: ServiceDep) -> Response:
    wh = service.manager.wh
    return Response(render_svg(wh, title=wh.name), media_type="image/svg+xml")
