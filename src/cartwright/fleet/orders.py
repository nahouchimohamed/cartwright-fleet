"""Turn routes into VDA 5050 orders.

A route is a list of node ids. The robot may drive the *released* prefix (the base); everything
after it is the *horizon*, which the robot only knows about and may not drive. Node sequence ids
are ``2 * index`` and edges ``2 * index + 1``, counted from the first node of the order. An order
update repeats the last released node of the previous message (the decision point) and carries
the nodes from there on, so the numbering continues.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from cartwright.map import Warehouse
from cartwright.protocol.enums import BlockingType, NodeActionType, Topic
from cartwright.protocol.headers import HeaderCounter, format_timestamp
from cartwright.protocol.messages import (
    Action,
    ActionParameter,
    Edge,
    Node,
    NodePosition,
    Order,
)
from cartwright.protocol.validate import base_end_index
from cartwright.tasks import Stop, StopAction

DEFAULT_MANUFACTURER = "cartwright"
NODE_DEVIATION_M = 0.3

_NODE_ACTIONS = {
    StopAction.PICK: NodeActionType.PICK,
    StopAction.LOAD: NodeActionType.LOAD,
    StopAction.UNLOAD: NodeActionType.UNLOAD,
}


class OrderBuildError(ValueError):
    pass


def node_action(action_id: str, stop: Stop) -> Action | None:
    """The action a robot performs at ``stop``. Plain moves have none."""
    kind = _NODE_ACTIONS.get(stop.action)
    if kind is None:
        return None
    parameters = []
    if stop.sku is not None:
        parameters.append(ActionParameter(key="sku", value=stop.sku))
    if stop.qty is not None:
        parameters.append(ActionParameter(key="qty", value=stop.qty))
    return Action(
        action_type=kind.value,
        action_id=action_id,
        blocking_type=BlockingType.HARD,
        action_parameters=parameters,
    )


def per_stop_actions(order_id: str, stops: Sequence[Stop]) -> tuple[tuple[Action, ...], ...]:
    """The actions of every stop, in stop order. Action ids are ``<orderId>-a<stop number>``."""
    found = []
    for number, stop in enumerate(stops):
        action = node_action(f"{order_id}-a{number}", stop)
        found.append((action,) if action is not None else ())
    return tuple(found)


def actions_by_index(
    positions: Sequence[int | None], per_stop: Sequence[Sequence[Action]]
) -> dict[int, tuple[Action, ...]]:
    """Group stop actions by the route index of their stop; stops off the route are skipped."""
    if len(positions) != len(per_stop):
        raise OrderBuildError(f"{len(per_stop)} stops but {len(positions)} route indices")
    grouped: dict[int, list[Action]] = {}
    for position, actions in zip(positions, per_stop, strict=True):
        if position is not None and actions:
            grouped.setdefault(position, []).extend(actions)
    return {index: tuple(actions) for index, actions in grouped.items()}


def stop_actions(
    order_id: str, stops: Sequence[Stop], stop_indices: Sequence[int]
) -> dict[int, tuple[Action, ...]]:
    """Node actions keyed by route index."""
    if len(stops) != len(stop_indices):
        raise OrderBuildError(f"{len(stops)} stops but {len(stop_indices)} route indices")
    return actions_by_index(stop_indices, per_stop_actions(order_id, stops))


class OrderBuilder:
    def __init__(
        self,
        wh: Warehouse,
        *,
        manufacturer: str = DEFAULT_MANUFACTURER,
        headers: HeaderCounter | None = None,
    ) -> None:
        self.wh = wh
        self.manufacturer = manufacturer
        self.headers = headers if headers is not None else HeaderCounter()

    def new_order(
        self,
        serial: str,
        order_id: str,
        route: Sequence[str],
        released_end: int,
        actions: Mapping[int, Sequence[Action]],
        now_s: float,
    ) -> Order:
        """A fresh order over the whole ``route``; nodes up to ``released_end`` are released."""
        return self._build(serial, order_id, 0, route, 0, released_end, actions, now_s)

    def update(
        self,
        previous: Order,
        route: Sequence[str],
        released_end: int,
        actions: Mapping[int, Sequence[Action]],
        now_s: float,
        *,
        update_id: int | None = None,
    ) -> Order:
        """An update of ``previous``, starting at its last released node.

        ``route`` is the whole route counted from the first node of the original order. Nodes
        after the old base may differ from what ``previous`` carried. The update id is the next
        one after ``previous`` unless ``update_id`` says otherwise, which a robot that missed
        some updates needs: it holds an older one than the last that was sent.
        """
        base = base_end_index(previous)
        if base is None:
            raise OrderBuildError("the previous order has no released node to extend from")
        anchor = previous.nodes[base]
        first_index = anchor.sequence_id // 2
        if first_index >= len(route) or route[first_index] != anchor.node_id:
            raise OrderBuildError(
                f"route does not contain base end node {anchor.node_id!r} at index {first_index}"
            )
        if released_end < first_index:
            raise OrderBuildError(
                f"released end {released_end} is behind the base end node (index {first_index})"
            )
        return self._build(
            previous.serial_number,
            previous.order_id,
            previous.order_update_id + 1 if update_id is None else update_id,
            route,
            first_index,
            released_end,
            actions,
            now_s,
        )

    def repeat(self, order: Order, now_s: float) -> Order:
        """``order`` again under a new header: same ids, nodes and edges.

        A robot that already holds the order ignores it, one that never received it takes it.
        """
        return order.model_copy(
            update={
                "header_id": self.headers.next(order.serial_number, Topic.ORDER),
                "timestamp": format_timestamp(now_s),
            }
        )

    def _build(
        self,
        serial: str,
        order_id: str,
        update_id: int,
        route: Sequence[str],
        first_index: int,
        released_end: int,
        actions: Mapping[int, Sequence[Action]],
        now_s: float,
    ) -> Order:
        if not route:
            raise OrderBuildError("a route needs at least one node")
        if not 0 <= first_index < len(route):
            raise OrderBuildError(f"first index {first_index} is outside the route")
        if not first_index <= released_end < len(route):
            raise OrderBuildError(
                f"released end {released_end} must lie between {first_index} and {len(route) - 1}"
            )
        for node in route:
            if not self.wh.has_node(node):
                raise OrderBuildError(f"unknown node {node!r}")
        nodes = [
            Node(
                node_id=route[index],
                sequence_id=2 * index,
                released=index <= released_end,
                node_position=self._position(route[index]),
                actions=list(actions.get(index, ())),
            )
            for index in range(first_index, len(route))
        ]
        edges = [
            Edge(
                edge_id=f"{route[index]}>{route[index + 1]}",
                sequence_id=2 * index + 1,
                released=index + 1 <= released_end,
                start_node_id=route[index],
                end_node_id=route[index + 1],
            )
            for index in range(first_index, len(route) - 1)
        ]
        return Order(
            header_id=self.headers.next(serial, Topic.ORDER),
            timestamp=format_timestamp(now_s),
            manufacturer=self.manufacturer,
            serial_number=serial,
            order_id=order_id,
            order_update_id=update_id,
            nodes=nodes,
            edges=edges,
        )

    def _position(self, node: str) -> NodePosition:
        x, y = self.wh.position_m(node)
        return NodePosition(x=x, y=y, allowed_deviation_xy=NODE_DEVIATION_M, map_id=self.wh.name)
