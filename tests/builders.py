"""Order builders shared by protocol, traffic and fleet tests."""

from __future__ import annotations

from collections.abc import Sequence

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
