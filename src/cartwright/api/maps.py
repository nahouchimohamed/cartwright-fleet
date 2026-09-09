"""Map endpoints: the layout as JSON for clients and as SVG for people, and the nodes that are
closed for a while."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from cartwright.api.auth import DISPATCH, READ
from cartwright.api.errors import ApiError
from cartwright.api.service import ServiceDep
from cartwright.map import Warehouse
from cartwright.map.render import render_svg
from cartwright.traffic import Blockage, BlockageError

router = APIRouter(prefix="/v1", tags=["map"])

MAX_BLOCK_TTL_S = 7 * 24 * 3600.0
"""The longest a node can be closed in one call. Longer than that is a change to the map."""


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


class BlockIn(BaseModel):
    node: str = Field(min_length=1)
    ttl_s: float | None = Field(default=None, gt=0, le=MAX_BLOCK_TTL_S)
    """Seconds until the node opens again. Without it the node stays closed until it is opened."""


class BlockOut(BaseModel):
    node: str
    source: str
    """``api`` for an operator, ``robot:<serial>`` when a robot reported an obstacle."""
    since_s: float
    expires_s: float | None


class BlockList(BaseModel):
    items: list[BlockOut]


def block_view(blockage: Blockage) -> BlockOut:
    return BlockOut(
        node=blockage.node,
        source=blockage.source,
        since_s=blockage.since_s,
        expires_s=blockage.expires_s,
    )


@router.get("/map", dependencies=[READ])
async def get_map(service: ServiceDep) -> dict[str, Any]:
    return map_to_dict(service.manager.wh)


@router.get("/map.svg", dependencies=[READ])
async def get_map_svg(service: ServiceDep) -> Response:
    wh = service.manager.wh
    return Response(render_svg(wh, title=wh.name), media_type="image/svg+xml")


@router.get("/map/blocks", response_model=BlockList, dependencies=[READ])
async def list_blocks(service: ServiceDep) -> BlockList:
    """The nodes that are closed now and are not closed on the map."""
    return BlockList(items=[block_view(b) for b in service.manager.blockages.active()])


@router.post("/map/blocks", response_model=BlockOut, status_code=201, dependencies=[DISPATCH])
async def close_node(body: BlockIn, response: Response, service: ServiceDep) -> BlockOut:
    """Close a node. Robots stop in front of it and routes go around; tasks that can only be
    reached through it wait. Closing a node that is closed already extends it, with status 200."""
    manager = service.manager
    known = body.node in manager.blockages
    try:
        blockage = manager.block(body.node, body.ttl_s)
    except BlockageError as exc:
        raise ApiError(422, "block_rejected", str(exc)) from exc
    if known:
        response.status_code = 200
    return block_view(blockage)


@router.delete("/map/blocks/{node}", status_code=204, dependencies=[DISPATCH])
async def open_node(node: str, service: ServiceDep) -> Response:
    """Open a node again, whoever closed it."""
    if not service.manager.unblock(node):
        raise ApiError(404, "block_not_found", f"{node} is not closed")
    return Response(status_code=204)
