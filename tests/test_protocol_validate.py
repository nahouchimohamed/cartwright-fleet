import pytest

from builders import make_order
from cartwright.protocol.enums import BlockingType
from cartwright.protocol.messages import Action
from cartwright.protocol.validate import (
    OrderValidationError,
    base_end_index,
    check_order,
    validate_order,
)

ROUTE = ["a", "b", "c", "d", "e"]


def pick(action_id: str) -> Action:
    return Action(action_type="pick", action_id=action_id, blocking_type=BlockingType.HARD)


def test_valid_new_order_has_no_errors():
    assert validate_order(make_order(ROUTE, released=3)) == []


def test_fully_released_order_is_valid():
    assert validate_order(make_order(ROUTE, released=5)) == []


def test_single_node_order_is_valid():
    assert validate_order(make_order(["a"], released=1)) == []


def test_edge_count_must_be_nodes_minus_one():
    order = make_order(ROUTE, released=3)
    order.edges.pop()
    assert validate_order(order) == ["expected 4 edges for 5 nodes, got 3"]


def test_node_sequence_ids_must_step_by_two():
    order = make_order(ROUTE, released=3)
    order.nodes[2].sequence_id = 6
    errors = validate_order(order)
    assert errors == ["node 'c' has sequenceId 6, expected 4"]


def test_edge_sequence_ids_sit_between_their_nodes():
    order = make_order(ROUTE, released=3)
    order.edges[1].sequence_id = 4
    assert validate_order(order) == ["edge 'b>c' has sequenceId 4, expected 3"]


def test_edge_must_connect_its_neighbours():
    order = make_order(ROUTE, released=3)
    order.edges[0].end_node_id = "z"
    assert validate_order(order) == ["edge 'a>b' must connect 'a' to 'b'"]


def test_released_edge_needs_released_endpoints():
    order = make_order(ROUTE, released=3)
    order.nodes[2].released = False
    errors = validate_order(order)
    assert "edge 'b>c' is released but one of its nodes is not" in errors


def test_nothing_may_be_released_after_an_unreleased_element():
    order = make_order(ROUTE, released=2)
    order.nodes[3].released = True
    errors = validate_order(order)
    assert "node 'd' is released after unreleased edge 'b>c'" in errors


def test_action_ids_are_unique_across_the_order():
    order = make_order(ROUTE, released=3, actions={"b": [pick("x")], "d": [pick("x")]})
    assert validate_order(order) == ["duplicate actionId 'x'"]


def test_new_order_starts_at_sequence_zero():
    errors = validate_order(make_order(ROUTE, released=3, first_seq=4))
    assert errors == ["a new order must start at sequenceId 0, got 4"]


def test_new_order_starts_at_update_zero():
    errors = validate_order(make_order(ROUTE, released=3, update_id=2))
    assert errors == ["a new order must have orderUpdateId 0, got 2"]


def test_first_node_of_a_new_order_is_released():
    errors = validate_order(make_order(ROUTE, released=0))
    assert errors == ["the first node of a new order must be released"]


def test_all_problems_are_reported_together():
    order = make_order(ROUTE, released=0, first_seq=2, update_id=1)
    order.edges.pop()
    with pytest.raises(OrderValidationError) as raised:
        check_order(order)
    assert raised.value.errors == [
        "expected 4 edges for 5 nodes, got 3",
        "a new order must start at sequenceId 0, got 2",
        "a new order must have orderUpdateId 0, got 1",
        "the first node of a new order must be released",
    ]
    assert "orderUpdateId 0" in str(raised.value)


def test_check_order_passes_valid_orders_silently():
    check_order(make_order(ROUTE, released=2))


def test_base_end_index_is_the_last_released_node():
    assert base_end_index(make_order(ROUTE, released=3)) == 2
    assert base_end_index(make_order(ROUTE, released=5)) == 4
    assert base_end_index(make_order(ROUTE, released=0)) is None


class TestUpdates:
    previous = make_order(ROUTE, released=3, update_id=0)

    def test_update_stitched_at_the_base_end_is_valid(self):
        update = make_order(["c", "d", "e", "f"], released=3, update_id=1, first_seq=4)
        assert validate_order(update, self.previous) == []

    def test_update_id_must_increase(self):
        update = make_order(["c", "d", "e"], released=2, update_id=0, first_seq=4)
        errors = validate_order(update, self.previous)
        assert errors == ["orderUpdateId 0 does not exceed 0"]

    def test_update_must_start_at_the_base_end(self):
        update = make_order(["b", "c", "d"], released=3, update_id=1, first_seq=2)
        errors = validate_order(update, self.previous)
        assert len(errors) == 1
        assert "update must start at the base end node 'c' (sequenceId 4)" in errors[0]

    def test_update_cannot_renumber_the_base_end(self):
        update = make_order(["c", "d", "e"], released=3, update_id=1, first_seq=0)
        assert "update must start at the base end node" in validate_order(update, self.previous)[0]

    def test_stitch_node_must_stay_released(self):
        update = make_order(["c", "d", "e"], released=0, update_id=1, first_seq=4)
        errors = validate_order(update, self.previous)
        assert "the first node of an update must be released" in errors

    def test_stitch_node_actions_must_not_change(self):
        previous = make_order(ROUTE, released=3, actions={"c": [pick("p1")]})
        update = make_order(["c", "d"], released=2, update_id=1, first_seq=4)
        assert validate_order(update, previous) == [
            "actions of the base end node 'c' must not change"
        ]
        same = make_order(
            ["c", "d"], released=2, update_id=1, first_seq=4, actions={"c": [pick("p1")]}
        )
        assert validate_order(same, previous) == []

    def test_other_order_id_is_checked_as_a_new_order(self):
        order = make_order(["x", "y"], released=1, order_id="o-2")
        assert validate_order(order, self.previous) == []
        late = make_order(["x", "y"], released=1, order_id="o-2", update_id=3)
        assert validate_order(late, self.previous) == [
            "a new order must have orderUpdateId 0, got 3"
        ]

    def test_previous_without_a_released_base_cannot_be_extended(self):
        previous = make_order(ROUTE, released=0)
        update = make_order(["a", "b"], released=2, update_id=1)
        errors = validate_order(update, previous)
        assert errors == ["the previous order has no released base to extend"]
