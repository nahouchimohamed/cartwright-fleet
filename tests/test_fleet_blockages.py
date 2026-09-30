"""Nodes that are closed for a while, by an operator or because a robot found something on them."""

import pytest

from cartwright.events import BlockageAdded, BlockageExpired
from cartwright.map import Warehouse
from cartwright.protocol.enums import ErrorLevel, Topic
from cartwright.protocol.messages import ErrorEntry, ErrorReference
from cartwright.tasks import Task, TaskState
from cartwright.traffic import BlockageError
from fleet_helpers import OrderAudit, events_of, make_fleet, settings

QUIET = settings(fleet={"park_idle": False}, traffic={"obstacle_ttl_s": 5})


@pytest.fixture
def two_aisles():
    return Warehouse("two-aisles", ["....", "...."])


def test_closing_a_node_is_published_once(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.step()
    blockage = fleet.manager.block("x3y0", 30.0)
    fleet.manager.block("x3y0", 10.0)
    [added] = events_of(events, BlockageAdded)
    assert (added.node, added.source, added.expires_s) == ("x3y0", "api", blockage.expires_s)
    assert blockage.expires_s == fleet.now_s + 30.0
    assert fleet.manager.blockages.nodes() == frozenset({"x3y0"})


def test_a_node_the_map_does_not_have_cannot_be_closed(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
    with pytest.raises(BlockageError, match="unknown node"):
        fleet.manager.block("x9y9")


def test_opening_a_node_by_hand_is_published_as_removed(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.manager.block("x3y0")
    assert fleet.manager.unblock("x3y0")
    assert not fleet.manager.unblock("x3y0")
    [expired] = events_of(events, BlockageExpired)
    assert (expired.node, expired.removed) == ("x3y0", True)
    assert fleet.manager.blockages.nodes() == frozenset()
    assert fleet.manager.traffic.closed == frozenset()
    assert fleet.manager.ctx.blocked == frozenset()


def test_a_node_opens_when_its_time_is_up(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.step()
    fleet.manager.block("x3y0", 3.0)
    fleet.run(2)
    assert fleet.manager.blockages.nodes() == frozenset({"x3y0"})
    fleet.run(2)
    assert fleet.manager.blockages.nodes() == frozenset()
    [expired] = events_of(events, BlockageExpired)
    assert (expired.node, expired.removed) == ("x3y0", False)
    assert fleet.manager.traffic.closed == frozenset()


def test_the_traffic_controller_and_the_allocator_are_told(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.manager.block("x3y0")
    assert fleet.manager.traffic.closed == frozenset({"x3y0"})
    assert fleet.manager.ctx.blocked == frozenset({"x3y0"})


def test_a_task_behind_a_closed_node_waits_and_is_done_after_it_opens(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.manager.block("x3y0")
    task = fleet.manager.submit(Task.transport("x1y0", "x6y0"))
    fleet.run(10)
    assert task.state is TaskState.QUEUED
    fleet.manager.unblock("x3y0")
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)


def test_a_task_that_ends_on_a_closed_node_is_accepted_and_waits(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.manager.block("x6y0", 20.0)
    task = fleet.manager.submit(Task.transport("x1y0", "x6y0"))
    fleet.run(10)
    assert task.state is TaskState.QUEUED
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=80)


def test_new_orders_go_round_a_closed_node(two_aisles):
    fleet, _ = make_fleet(two_aisles, {"amr-1": "x0y0"}, config=QUIET)
    fleet.manager.block("x1y0")
    task = fleet.manager.submit(Task.transport("x0y0", "x3y0"))
    audit = OrderAudit()
    for _ in range(30):
        audit(fleet.step())
    assert task.state is TaskState.DONE
    driven = {node.node_id for order in audit.sent["amr-1"] for node in order.nodes}
    assert "x1y0" not in driven
    assert audit.problems == []


def test_a_robot_that_reports_an_obstacle_closes_the_node_for_everyone(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.place_obstacle("x3y0")
    fleet.manager.submit(Task.transport("x1y0", "x6y0"))
    fleet.run_until(lambda: fleet.manager.blockages.nodes(), max_ticks=30)
    [added] = events_of(events, BlockageAdded)
    assert (added.node, added.source) == ("x3y0", "robot:amr-1")
    assert fleet.manager.traffic.closed == frozenset({"x3y0"})


def test_a_robot_that_meets_the_obstacle_again_closes_the_node_again(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.place_obstacle("x3y0")
    task = fleet.manager.submit(Task.transport("x1y0", "x6y0"))
    fleet.run(40)
    added = events_of(events, BlockageAdded)
    expired = events_of(events, BlockageExpired)
    assert len(added) >= 3
    assert len(expired) >= len(added) - 1
    assert {event.node for event in added} == {"x3y0"}
    assert task.state is TaskState.IN_PROGRESS
    assert fleet.hub.robot("amr-1").node == "x2y0"


def test_the_node_opens_a_little_after_the_obstacle_is_gone(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.place_obstacle("x3y0")
    task = fleet.manager.submit(Task.transport("x1y0", "x6y0"))
    fleet.run_until(lambda: fleet.manager.blockages.nodes(), max_ticks=30)
    fleet.clear_obstacle("x3y0")
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
    fleet.run(10)
    assert fleet.manager.blockages.nodes() == frozenset()
    assert len(events_of(events, BlockageAdded)) == 1
    [expired] = events_of(events, BlockageExpired)
    assert (expired.node, expired.removed) == ("x3y0", False)


def test_obstacle_reports_that_name_no_usable_node_are_ignored(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUIET)
    fleet.run(2)
    state = fleet.hub.robot("amr-1").snapshot(fleet.now_s + 0.5)
    state.errors.append(
        ErrorEntry(error_type="obstacle", error_level=ErrorLevel.WARNING, error_references=[])
    )
    state.errors.append(
        ErrorEntry(
            error_type="obstacle",
            error_level=ErrorLevel.WARNING,
            error_references=[ErrorReference(reference_key="nodeId", reference_value="x9y9")],
        )
    )
    fleet.manager.on_message("amr-1", Topic.STATE, state.to_wire(), fleet.now_s + 0.5)
    fleet.run(2)
    assert events_of(events, BlockageAdded) == []
    assert fleet.manager.rejected_messages == 0
