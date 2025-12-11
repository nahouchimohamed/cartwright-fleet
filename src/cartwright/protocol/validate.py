"""Structural validation of VDA 5050 orders and order updates."""

from __future__ import annotations

from cartwright.protocol.messages import Order


class OrderValidationError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def base_end_index(order: Order) -> int | None:
    """Index of the last released node (the decision point), or ``None`` if none is released."""
    last = None
    for index, node in enumerate(order.nodes):
        if node.released:
            last = index
    return last


def validate_order(order: Order, previous: Order | None = None) -> list[str]:
    """Return every problem found; an empty list means the order is valid.

    ``previous`` is the order currently held by the robot. When it carries the same ``orderId``
    the message is checked as an update of it, otherwise as a new order.
    """
    errors = _structure_errors(order)
    if previous is not None and previous.order_id == order.order_id:
        errors += _update_errors(order, previous)
    else:
        errors += _new_order_errors(order)
    return errors


def check_order(order: Order, previous: Order | None = None) -> None:
    errors = validate_order(order, previous)
    if errors:
        raise OrderValidationError(errors)


def _structure_errors(order: Order) -> list[str]:
    nodes, edges = order.nodes, order.edges
    if len(edges) != len(nodes) - 1:
        return [f"expected {len(nodes) - 1} edges for {len(nodes)} nodes, got {len(edges)}"]
    errors: list[str] = []
    first = nodes[0].sequence_id
    for index, node in enumerate(nodes):
        expected = first + 2 * index
        if node.sequence_id != expected:
            errors.append(
                f"node {node.node_id!r} has sequenceId {node.sequence_id}, expected {expected}"
            )
    for index, edge in enumerate(edges):
        expected = first + 2 * index + 1
        if edge.sequence_id != expected:
            errors.append(
                f"edge {edge.edge_id!r} has sequenceId {edge.sequence_id}, expected {expected}"
            )
        start, end = nodes[index].node_id, nodes[index + 1].node_id
        if edge.start_node_id != start or edge.end_node_id != end:
            errors.append(f"edge {edge.edge_id!r} must connect {start!r} to {end!r}")
        if edge.released and not (nodes[index].released and nodes[index + 1].released):
            errors.append(f"edge {edge.edge_id!r} is released but one of its nodes is not")
    errors += _release_order_errors(order)
    errors += _duplicate_action_errors(order)
    return errors


def _release_order_errors(order: Order) -> list[str]:
    sequence: list[tuple[str, bool]] = []
    for index, node in enumerate(order.nodes):
        sequence.append((f"node {node.node_id!r}", node.released))
        if index < len(order.edges):
            sequence.append((f"edge {order.edges[index].edge_id!r}", order.edges[index].released))
    blocker: str | None = None
    errors: list[str] = []
    for label, released in sequence:
        if not released and blocker is None:
            blocker = label
        elif released and blocker is not None:
            errors.append(f"{label} is released after unreleased {blocker}")
    return errors


def _duplicate_action_errors(order: Order) -> list[str]:
    seen: set[str] = set()
    errors: list[str] = []
    elements = [*order.nodes, *order.edges]
    for element in elements:
        for action in element.actions:
            if action.action_id in seen:
                errors.append(f"duplicate actionId {action.action_id!r}")
            seen.add(action.action_id)
    return errors


def _new_order_errors(order: Order) -> list[str]:
    errors: list[str] = []
    first = order.nodes[0]
    if first.sequence_id != 0:
        errors.append(f"a new order must start at sequenceId 0, got {first.sequence_id}")
    if order.order_update_id != 0:
        errors.append(f"a new order must have orderUpdateId 0, got {order.order_update_id}")
    if not first.released:
        errors.append("the first node of a new order must be released")
    return errors


def _update_errors(order: Order, previous: Order) -> list[str]:
    errors: list[str] = []
    if order.order_update_id <= previous.order_update_id:
        errors.append(
            f"orderUpdateId {order.order_update_id} does not exceed {previous.order_update_id}"
        )
    end = base_end_index(previous)
    if end is None:
        return [*errors, "the previous order has no released base to extend"]
    anchor = previous.nodes[end]
    first = order.nodes[0]
    if first.node_id != anchor.node_id or first.sequence_id != anchor.sequence_id:
        errors.append(
            f"update must start at the base end node {anchor.node_id!r} "
            f"(sequenceId {anchor.sequence_id}), got {first.node_id!r} "
            f"(sequenceId {first.sequence_id})"
        )
        return errors
    if not first.released:
        errors.append("the first node of an update must be released")
    if [a.action_id for a in first.actions] != [a.action_id for a in anchor.actions]:
        errors.append(f"actions of the base end node {anchor.node_id!r} must not change")
    return errors
