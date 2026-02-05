import pytest

from cartwright.fleet import OrderBuilder, stop_actions
from cartwright.protocol.enums import ActionStatus, ConnectionState, OperatingMode
from cartwright.routing import route_through
from cartwright.sim import SimRobot
from cartwright.tasks import Task
from sim_helpers import (
    connections_of,
    errors_of,
    instant,
    run,
    send_order,
    states_of,
    status_of,
)

ROUTE = [f"x{i}y0" for i in range(7)]


@pytest.fixture
def robot(corridor_wh):
    return SimRobot("amr-1", corridor_wh, "x0y0")


@pytest.fixture
def builder(corridor_wh):
    return OrderBuilder(corridor_wh)


def pick_order(wh, builder, order_id="ord-1", released=6):
    task = Task.pick_assist([("x3y0", "SKU-1", 2)], "x6y0")
    itinerary = route_through(wh, "x0y0", [wh.resolve(s.location) for s in task.stops])
    actions = stop_actions(order_id, task.stops, itinerary.stop_indices)
    return builder.new_order("amr-1", order_id, itinerary.nodes, released, actions, 0.0), itinerary


def test_the_first_step_announces_the_robot_and_reports_an_idle_state(robot):
    uplinks = robot.step(1.0)
    assert [c.connection_state for c in connections_of(uplinks)] == [ConnectionState.ONLINE]
    (state,) = states_of(uplinks)
    assert state.last_node_id == "x0y0" and state.last_node_sequence_id == 0
    assert state.order_id == "" and state.node_states == [] and state.edge_states == []
    assert state.operating_mode is OperatingMode.AUTOMATIC
    assert state.battery_state.battery_charge == 100.0 and not state.battery_state.charging
    assert not state.driving
    assert state.agv_position.x == 0.0 and state.agv_position.map_id == "corridor"


def test_the_connection_is_announced_once_and_header_ids_count_up(robot):
    first = robot.step(1.0)
    second = robot.step(2.0)
    assert connections_of(second) == []
    assert [s.header_id for s in states_of(first + second)] == [0, 1]
    assert connections_of(first)[0].header_id == 0
    assert states_of(second)[0].timestamp == "1970-01-01T00:00:02.000Z"


def test_the_robot_drives_one_released_node_per_step(corridor_wh, builder, robot):
    order = builder.new_order("amr-1", "ord-1", ROUTE, 3, {}, 0.0)
    send_order(robot, order)
    steps = run(robot, 3)
    assert [s.last_node_id for s in steps] == ["x1y0", "x2y0", "x3y0"]
    assert [s.last_node_sequence_id for s in steps] == [2, 4, 6]
    assert all(s.driving for s in steps)
    assert [n.node_id for n in steps[0].node_states] == ["x2y0", "x3y0", "x4y0", "x5y0", "x6y0"]


def test_the_robot_waits_at_the_end_of_the_released_base(builder, robot):
    send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE, 2, {}, 0.0))
    steps = run(robot, 5)
    assert steps[-1].last_node_id == "x2y0"
    assert [s.driving for s in steps] == [True, True, False, False, False]
    assert steps[-1].node_states[0].released is False


def test_an_update_lets_the_robot_continue_from_where_it_waits(builder, robot):
    first = builder.new_order("amr-1", "ord-1", ROUTE, 2, {}, 0.0)
    send_order(robot, first)
    run(robot, 4)
    send_order(robot, builder.update(first, ROUTE, 5, {}, 5.0), 5.0)
    steps = run(robot, 4, start_s=6.0)
    assert [s.last_node_id for s in steps] == ["x3y0", "x4y0", "x5y0", "x5y0"]
    assert steps[-1].order_update_id == 1


def test_a_finished_order_leaves_no_nodes_edges_or_open_actions(builder, robot):
    send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE, 6, {}, 0.0))
    steps = run(robot, 8)
    last = steps[-1]
    assert last.last_node_id == "x6y0" and last.node_states == [] and last.edge_states == []
    assert not last.driving and last.order_id == "ord-1"


def test_the_horizon_can_be_replaced_by_an_update(builder, robot):
    first = builder.new_order("amr-1", "ord-1", ROUTE[:5], 1, {}, 0.0)
    send_order(robot, first)
    run(robot, 2)
    longer = ROUTE
    send_order(robot, builder.update(first, longer, 6, {}, 3.0), 3.0)
    steps = run(robot, 6, start_s=4.0)
    assert steps[-1].last_node_id == "x6y0"


def test_a_pick_waits_for_confirmation_then_the_robot_moves_on(corridor_wh, builder, robot):
    order, _ = pick_order(corridor_wh, builder)
    send_order(robot, order)
    steps = run(robot, 6)
    assert steps[2].last_node_id == "x3y0"
    assert status_of(steps[2], "ord-1-a0") is ActionStatus.RUNNING
    assert steps[5].last_node_id == "x3y0" and not steps[5].driving
    instant(robot, "confirmPick", 7.0, actionId="ord-1-a0")
    after = run(robot, 3, start_s=7.0)
    assert status_of(after[0], "ord-1-a0") is ActionStatus.FINISHED
    assert [s.last_node_id for s in after] == ["x4y0", "x5y0", "x6y0"]
    assert status_of(after[0], "i-1") is ActionStatus.FINISHED


def test_actions_are_waiting_until_the_robot_arrives(corridor_wh, builder, robot):
    order, _ = pick_order(corridor_wh, builder)
    send_order(robot, order)
    first = run(robot, 1)[0]
    assert status_of(first, "ord-1-a0") is ActionStatus.WAITING
    assert status_of(first, "ord-1-a1") is ActionStatus.WAITING


def test_unload_takes_the_configured_number_of_ticks(corridor_wh, builder):
    slow = SimRobot("amr-1", corridor_wh, "x0y0", action_ticks=3)
    order, _ = pick_order(corridor_wh, builder, released=6)
    send_order(slow, order)
    run(slow, 3)
    instant(slow, "confirmPick", 4.0, actionId="ord-1-a0")
    steps = run(slow, 12, start_s=4.0)
    arrival = next(i for i, s in enumerate(steps) if s.last_node_id == "x6y0")
    finished = next(
        i for i, s in enumerate(steps) if status_of(s, "ord-1-a1") is ActionStatus.FINISHED
    )
    assert status_of(steps[arrival], "ord-1-a1") is ActionStatus.RUNNING
    assert finished - arrival == 3


def test_confirming_an_unknown_or_waiting_pick_fails(corridor_wh, builder, robot):
    order, _ = pick_order(corridor_wh, builder)
    send_order(robot, order)
    run(robot, 1)
    instant(robot, "confirmPick", 2.0, action_id="i-1", actionId="ord-1-a0")
    instant(robot, "confirmPick", 2.0, action_id="i-2", actionId="nope")
    state = run(robot, 1, start_s=2.0)[0]
    assert status_of(state, "i-1") is ActionStatus.FAILED
    assert status_of(state, "i-2") is ActionStatus.FAILED
    assert status_of(state, "ord-1-a0") is ActionStatus.WAITING


def test_a_new_order_is_refused_while_busy(builder, robot):
    send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE, 3, {}, 0.0))
    run(robot, 1)
    send_order(robot, builder.new_order("amr-1", "ord-2", ["x1y0", "x2y0"], 0, {}, 1.0))
    state = run(robot, 1, start_s=2.0)[0]
    assert errors_of(state) == ["orderError"]
    assert state.order_id == "ord-1"
    assert state.errors[0].reference("orderId") == "ord-2"


def test_an_order_that_starts_elsewhere_has_no_route(builder, robot):
    send_order(robot, builder.new_order("amr-1", "ord-1", ["x2y0", "x3y0"], 1, {}, 0.0))
    state = run(robot, 1)[0]
    assert errors_of(state) == ["noRouteError"]
    assert state.order_id == "" and state.node_states == []


def test_a_malformed_order_is_rejected_with_the_validator_findings(builder, robot):
    bad = builder.new_order("amr-1", "ord-1", ROUTE[:3], 2, {}, 0.0)
    bad.nodes[1].released = False
    send_order(robot, bad)
    state = run(robot, 1)[0]
    assert errors_of(state) == ["orderError"]
    assert "released after unreleased" in state.errors[0].error_description


def test_an_invalid_payload_is_reported_not_raised(robot):
    robot.receive("order", {"orderId": "x"}, 0.0)
    assert errors_of(run(robot, 1)[0]) == ["messageError"]


def test_warnings_clear_after_a_few_ticks(builder, robot):
    send_order(robot, builder.new_order("amr-1", "ord-1", ["x2y0", "x3y0"], 1, {}, 0.0))
    steps = run(robot, 5)
    assert [bool(s.errors) for s in steps] == [True, True, True, False, False]


def test_stale_and_conflicting_updates_are_flagged_and_duplicates_ignored(builder, robot):
    first = builder.new_order("amr-1", "ord-1", ROUTE, 2, {}, 0.0)
    second = builder.update(first, ROUTE, 4, {}, 1.0)
    send_order(robot, first)
    send_order(robot, second)
    run(robot, 1)
    send_order(robot, second)
    assert errors_of(run(robot, 1, start_s=2.0)[0]) == []
    send_order(robot, first)
    assert errors_of(run(robot, 1, start_s=3.0)[0]) == ["orderUpdateError"]
    assert errors_of(run(robot, 3, start_s=4.0)[-1]) == []
    conflicting = builder.update(first, ROUTE, 5, {}, 4.0)
    send_order(robot, conflicting.model_copy(update={"order_update_id": 1}))
    assert errors_of(run(robot, 1, start_s=7.0)[0]) == ["orderUpdateError"]


def test_an_update_from_the_wrong_decision_point_is_refused(builder, robot):
    first = builder.new_order("amr-1", "ord-1", ROUTE, 2, {}, 0.0)
    send_order(robot, first)
    skipping = builder.update(first, ROUTE, 5, {}, 1.0)
    skipping.nodes = skipping.nodes[1:]
    skipping.edges = skipping.edges[1:]
    send_order(robot, skipping)
    assert errors_of(run(robot, 1)[0]) == ["orderUpdateError"]


def test_pause_stops_the_robot_and_resume_continues(builder, robot):
    send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE, 6, {}, 0.0))
    run(robot, 1)
    instant(robot, "startPause", 2.0)
    paused = run(robot, 3, start_s=2.0)
    assert [s.last_node_id for s in paused] == ["x1y0"] * 3
    assert all(s.paused and not s.driving for s in paused)
    instant(robot, "stopPause", 5.0, action_id="i-2")
    resumed = run(robot, 1, start_s=5.0)[0]
    assert resumed.last_node_id == "x2y0" and not resumed.paused


def test_cancel_order_clears_the_route_and_fails_open_actions(corridor_wh, builder, robot):
    order, _ = pick_order(corridor_wh, builder)
    send_order(robot, order)
    run(robot, 4)
    instant(robot, "cancelOrder", 5.0)
    state = run(robot, 1, start_s=5.0)[0]
    assert state.node_states == [] and state.edge_states == []
    assert status_of(state, "ord-1-a0") is ActionStatus.FAILED
    assert status_of(state, "ord-1-a1") is ActionStatus.FAILED
    assert not state.driving and state.last_node_id == "x3y0"


def test_updates_to_a_cancelled_order_are_refused(builder, robot):
    first = builder.new_order("amr-1", "ord-1", ROUTE, 2, {}, 0.0)
    send_order(robot, first)
    run(robot, 1)
    instant(robot, "cancelOrder", 2.0)
    send_order(robot, builder.update(first, ROUTE, 4, {}, 2.0), 2.0)
    state = run(robot, 1, start_s=3.0)[0]
    assert errors_of(state) == ["orderError"]
    assert state.node_states == []


def test_a_new_order_is_accepted_after_the_previous_one_finished(builder, robot):
    send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE[:3], 2, {}, 0.0))
    run(robot, 3)
    send_order(robot, builder.new_order("amr-1", "ord-2", ["x2y0", "x3y0"], 1, {}, 3.0), 3.0)
    steps = run(robot, 2, start_s=4.0)
    assert steps[-1].order_id == "ord-2" and steps[-1].last_node_id == "x3y0"
    assert steps[-1].last_node_sequence_id == 2
    assert steps[-1].errors == []


def test_state_request_gets_an_extra_state_in_the_next_step(robot):
    robot.step(1.0)
    instant(robot, "stateRequest", 2.0)
    assert len(states_of(robot.step(2.0))) == 2


def test_unsupported_instant_actions_fail(robot):
    instant(robot, "launchRocket", 1.0)
    state = run(robot, 1)[0]
    assert status_of(state, "i-1") is ActionStatus.FAILED
    assert "unsupported" in state.action_states[0].result_description


def test_a_robot_in_manual_mode_does_not_drive(corridor_wh, builder):
    manual = SimRobot("amr-1", corridor_wh, "x0y0", mode=OperatingMode.MANUAL)
    send_order(manual, builder.new_order("amr-1", "ord-1", ROUTE, 3, {}, 0.0))
    steps = run(manual, 3)
    assert {s.last_node_id for s in steps} == {"x0y0"}
    assert steps[0].operating_mode is OperatingMode.MANUAL


def test_construction_checks_its_arguments(corridor_wh):
    with pytest.raises(ValueError, match="unknown start node"):
        SimRobot("amr-1", corridor_wh, "x9y9")
    with pytest.raises(ValueError, match="action_ticks"):
        SimRobot("amr-1", corridor_wh, "x0y0", action_ticks=0)
