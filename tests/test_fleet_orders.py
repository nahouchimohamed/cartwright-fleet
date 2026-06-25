import pytest

from cartwright.fleet import OrderBuilder, OrderBuildError, node_action, stop_actions
from cartwright.protocol.enums import BlockingType
from cartwright.protocol.validate import base_end_index, validate_order
from cartwright.routing import route_through
from cartwright.tasks import Stop, StopAction, Task

ROUTE = [f"x{i}y0" for i in range(7)]


@pytest.fixture
def builder(corridor_wh):
    return OrderBuilder(corridor_wh)


def released(order):
    return [node.node_id for node in order.nodes if node.released]


def test_new_order_numbers_nodes_and_edges_from_zero(builder):
    order = builder.new_order("amr-1", "ord-1", ROUTE[:4], 1, {}, 5.0)
    assert [n.sequence_id for n in order.nodes] == [0, 2, 4, 6]
    assert [e.sequence_id for e in order.edges] == [1, 3, 5]
    assert [e.edge_id for e in order.edges] == ["x0y0>x1y0", "x1y0>x2y0", "x2y0>x3y0"]
    assert order.order_id == "ord-1" and order.order_update_id == 0
    assert validate_order(order) == []


def test_the_released_prefix_is_the_base_and_the_rest_the_horizon(builder):
    order = builder.new_order("amr-1", "ord-1", ROUTE[:6], 2, {}, 0.0)
    assert released(order) == ["x0y0", "x1y0", "x2y0"]
    assert [e.released for e in order.edges] == [True, True, False, False, False]
    assert base_end_index(order) == 2
    assert validate_order(order) == []


def test_releasing_only_the_start_node_releases_no_edge(builder):
    order = builder.new_order("amr-1", "ord-1", ROUTE[:3], 0, {}, 0.0)
    assert released(order) == ["x0y0"]
    assert not any(edge.released for edge in order.edges)
    assert validate_order(order) == []


def test_releasing_everything_is_allowed(builder):
    order = builder.new_order("amr-1", "ord-1", ROUTE[:3], 2, {}, 0.0)
    assert all(node.released for node in order.nodes)
    assert all(edge.released for edge in order.edges)


def test_a_repeat_keeps_the_order_and_takes_a_new_header(builder):
    order = builder.new_order("amr-1", "ord-1", ROUTE[:4], 1, {}, 5.0)
    again = builder.repeat(order, 9.0)
    assert (again.order_id, again.order_update_id) == ("ord-1", 0)
    assert again.nodes == order.nodes and again.edges == order.edges
    assert again.header_id == order.header_id + 1
    assert again.timestamp != order.timestamp
    assert validate_order(again) == []


def test_a_single_node_order_has_no_edges(builder):
    order = builder.new_order("amr-1", "ord-1", ["x3y0"], 0, {}, 0.0)
    assert len(order.nodes) == 1 and order.edges == []
    assert validate_order(order) == []


def test_nodes_carry_map_positions_in_metres(corridor_wh, builder):
    order = builder.new_order("amr-1", "ord-1", ["x2y0", "x3y0"], 0, {}, 0.0)
    position = order.nodes[1].node_position
    assert (position.x, position.y) == corridor_wh.position_m("x3y0")
    assert position.map_id == corridor_wh.name
    assert position.allowed_deviation_xy == pytest.approx(0.3)


def test_header_fields_follow_the_clock_and_a_per_robot_counter(builder):
    first = builder.new_order("amr-1", "ord-1", ROUTE[:2], 0, {}, 0.25)
    second = builder.new_order("amr-1", "ord-2", ROUTE[:2], 0, {}, 1.0)
    other = builder.new_order("amr-2", "ord-3", ROUTE[:2], 0, {}, 1.0)
    assert (first.header_id, second.header_id, other.header_id) == (0, 1, 0)
    assert first.timestamp == "1970-01-01T00:00:00.250Z"
    assert first.manufacturer == "cartwright" and first.version == "2.1.0"
    assert other.serial_number == "amr-2"


def test_update_starts_at_the_previous_base_end_and_continues_the_numbering(builder):
    first = builder.new_order("amr-1", "ord-1", ROUTE, 2, {}, 0.0)
    update = builder.update(first, ROUTE, 5, {}, 1.0)
    assert update.order_id == "ord-1" and update.order_update_id == 1
    assert update.nodes[0].node_id == "x2y0" and update.nodes[0].sequence_id == 4
    assert [n.sequence_id for n in update.nodes] == [4, 6, 8, 10, 12]
    assert released(update) == ["x2y0", "x3y0", "x4y0", "x5y0"]
    assert validate_order(update, first) == []


def test_updates_chain(builder):
    first = builder.new_order("amr-1", "ord-1", ROUTE, 1, {}, 0.0)
    second = builder.update(first, ROUTE, 3, {}, 1.0)
    third = builder.update(second, ROUTE, 6, {}, 2.0)
    assert [first.order_update_id, second.order_update_id, third.order_update_id] == [0, 1, 2]
    assert third.nodes[0].node_id == "x3y0"
    assert validate_order(second, first) == [] and validate_order(third, second) == []


def test_an_update_without_new_releases_repeats_the_decision_point(builder):
    first = builder.new_order("amr-1", "ord-1", ROUTE[:5], 2, {}, 0.0)
    update = builder.update(first, ROUTE[:5], 2, {}, 1.0)
    assert released(update) == ["x2y0"]
    assert validate_order(update, first) == []


def test_the_horizon_may_change_in_an_update(builder):
    route = ["x0y0", "x1y0", "x2y0", "x3y0", "x4y0"]
    first = builder.new_order("amr-1", "ord-1", route, 1, {}, 0.0)
    changed = ["x0y0", "x1y0", "x2y0", "x3y0", "x4y0", "x5y0", "x6y0"]
    update = builder.update(first, changed, 1, {}, 1.0)
    assert [n.node_id for n in update.nodes] == ["x1y0", "x2y0", "x3y0", "x4y0", "x5y0", "x6y0"]
    assert validate_order(update, first) == []


def test_update_rejects_a_route_that_lost_the_base_end_node(builder):
    first = builder.new_order("amr-1", "ord-1", ROUTE, 3, {}, 0.0)
    detour = ["x0y0", "x1y0", "x2y0", "x1y0", "x0y0"]
    with pytest.raises(OrderBuildError, match="base end node 'x3y0'"):
        builder.update(first, detour, 3, {}, 1.0)


def test_update_rejects_releasing_less_than_the_base(builder):
    first = builder.new_order("amr-1", "ord-1", ROUTE, 3, {}, 0.0)
    with pytest.raises(OrderBuildError, match="behind the base end"):
        builder.update(first, ROUTE, 2, {}, 1.0)


@pytest.mark.parametrize("released_end", [-1, 4])
def test_released_end_must_lie_inside_the_route(builder, released_end):
    with pytest.raises(OrderBuildError, match="released end"):
        builder.new_order("amr-1", "ord-1", ROUTE[:4], released_end, {}, 0.0)


def test_empty_routes_and_unknown_nodes_are_rejected(builder):
    with pytest.raises(OrderBuildError, match="at least one node"):
        builder.new_order("amr-1", "ord-1", [], 0, {}, 0.0)
    with pytest.raises(OrderBuildError, match="unknown node 'x9y9'"):
        builder.new_order("amr-1", "ord-1", ["x0y0", "x9y9"], 0, {}, 0.0)


def test_pick_stops_become_hard_blocking_pick_actions():
    stop = Stop(location="x3y0", action=StopAction.PICK, sku="SKU-1", qty=3)
    action = node_action("ord-1-a0", stop)
    assert action.action_type == "pick" and action.blocking_type is BlockingType.HARD
    assert action.parameter("sku") == "SKU-1" and action.parameter("qty") == 3


def test_load_and_unload_actions_and_plain_moves():
    assert node_action("a", Stop(location="x1y0", action=StopAction.LOAD)).action_type == "load"
    assert node_action("a", Stop(location="x1y0", action=StopAction.UNLOAD)).action_type == "unload"
    assert node_action("a", Stop(location="x1y0", action=StopAction.MOVE)) is None


def test_actions_are_placed_on_the_nodes_where_the_stops_are(corridor_wh, builder):
    task = Task.pick_assist([("x2y0", "SKU-1", 1), ("x4y0", "SKU-2", 2)], "x6y0")
    stops = [corridor_wh.resolve(stop.location) for stop in task.stops]
    itinerary = route_through(corridor_wh, "x0y0", stops)
    actions = stop_actions("ord-7", task.stops, itinerary.stop_indices)
    assert sorted(actions) == [2, 4, 6]
    assert [a.action_id for a in actions[2]] == ["ord-7-a0"]
    assert actions[6][0].action_type == "unload"
    order = builder.new_order("amr-1", "ord-7", itinerary.nodes, 3, actions, 0.0)
    assert [n.node_id for n in order.nodes if n.actions] == ["x2y0", "x4y0", "x6y0"]
    assert validate_order(order) == []


def test_stops_sharing_a_node_stack_their_actions(corridor_wh):
    task = Task.pick_assist([("x2y0", "SKU-1", 1), ("x2y0", "SKU-2", 2)], "x2y0")
    stops = [corridor_wh.resolve(stop.location) for stop in task.stops]
    itinerary = route_through(corridor_wh, "x2y0", stops)
    actions = stop_actions("ord-7", task.stops, itinerary.stop_indices)
    assert list(actions) == [0]
    assert [a.action_id for a in actions[0]] == ["ord-7-a0", "ord-7-a1", "ord-7-a2"]


def test_the_update_keeps_the_actions_of_the_decision_point(corridor_wh, builder):
    task = Task.pick_assist([("x2y0", "SKU-1", 1)], "x5y0")
    stops = [corridor_wh.resolve(stop.location) for stop in task.stops]
    itinerary = route_through(corridor_wh, "x0y0", stops)
    actions = stop_actions("ord-9", task.stops, itinerary.stop_indices)
    first = builder.new_order("amr-1", "ord-9", itinerary.nodes, 2, actions, 0.0)
    update = builder.update(first, itinerary.nodes, 5, actions, 1.0)
    assert update.nodes[0].node_id == "x2y0"
    assert [a.action_id for a in update.nodes[0].actions] == ["ord-9-a0"]
    assert validate_order(update, first) == []


def test_mismatched_stop_and_index_counts_are_rejected():
    stops = [Stop(location="x1y0", action=StopAction.LOAD)]
    with pytest.raises(OrderBuildError, match="1 stops but 2 route indices"):
        stop_actions("ord-1", stops, [1, 2])
