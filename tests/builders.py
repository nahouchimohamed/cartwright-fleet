"""Order builders shared by protocol, traffic and fleet tests."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from cartwright.protocol.messages import Action, Edge, Node, NodePosition, Order

STAMP = "2026-03-02T09:30:00.000Z"


def make_order(
    route: Sequence[str],
    *,
    released: int = 1,
    order_id: str = "o-1",
    update_id: int = 0,
    first_seq: int = 0,
    serial: str = "amr-1",
    header_id: int = 1,
    actions: dict[str, list[Action]] | None = None,
) -> Order:
    """Order over ``route`` with the first ``released`` nodes (and edges between them) released."""
    actions = actions or {}
    nodes = [
        Node(
            node_id=node,
            sequence_id=first_seq + 2 * index,
            released=index < released,
            node_position=NodePosition(x=float(index), y=0.0, map_id="test"),
            actions=actions.get(node, []),
        )
        for index, node in enumerate(route)
    ]
    edges = [
        Edge(
            edge_id=f"{route[index]}>{route[index + 1]}",
            sequence_id=first_seq + 2 * index + 1,
            released=index + 1 < released,
            start_node_id=route[index],
            end_node_id=route[index + 1],
        )
        for index in range(len(route) - 1)
    ]
    return Order(
        header_id=header_id,
        timestamp=STAMP,
        manufacturer="acme",
        serial_number=serial,
        order_id=order_id,
        order_update_id=update_id,
        nodes=nodes,
        edges=edges,
    )


STATE_WIRE: dict[str, Any] = {
    "headerId": 42,
    "timestamp": "2026-03-02T09:30:01.000Z",
    "version": "2.1.0",
    "manufacturer": "acme",
    "serialNumber": "amr-1",
    "orderId": "o-1",
    "orderUpdateId": 2,
    "lastNodeId": "x3y0",
    "lastNodeSequenceId": 6,
    "nodeStates": [
        {"nodeId": "x4y0", "sequenceId": 8, "released": True},
        {"nodeId": "x5y0", "sequenceId": 10, "released": False},
    ],
    "edgeStates": [
        {"edgeId": "x3y0>x4y0", "sequenceId": 7, "released": True},
        {"edgeId": "x4y0>x5y0", "sequenceId": 9, "released": False},
    ],
    "driving": True,
    "operatingMode": "AUTOMATIC",
    "actionStates": [{"actionId": "a-1", "actionType": "pick", "actionStatus": "WAITING"}],
    "batteryState": {"batteryCharge": 87.5, "charging": False},
    "errors": [
        {
            "errorType": "obstacle",
            "errorReferences": [{"referenceKey": "nodeId", "referenceValue": "x4y0"}],
            "errorLevel": "WARNING",
        }
    ],
    "safetyState": {"eStop": "NONE", "fieldViolation": False},
    "agvPosition": {
        "positionInitialized": True,
        "x": 3.0,
        "y": 0.0,
        "theta": 0.0,
        "mapId": "demo-dc",
    },
}
