"""Orders are replaced when a node on their way is closed."""

import pytest

from cartwright.events import BlockageAdded
from cartwright.map import Warehouse
from cartwright.tasks import Task, TaskState
from fleet_helpers import OrderAudit, events_of, make_fleet, nodes_of, run_audited, settings

CONFIG = settings(fleet={"park_idle": False}, traffic={"obstacle_ttl_s": 5})


@pytest.fixture
def two_aisles():
    return Warehouse("two-aisles", ["......", "......"])


def drive_task(fleet, task, audit, *, before=None, max_ticks=150):
    """Run until the task is done, writing down every node the robots stand on."""
    visited = set()

    def observe(f):
        visited.update(nodes_of(f).values())
        if before is not None:
            before(f)

    run_audited(
        fleet,
        audit,
        until=lambda: task.state is TaskState.DONE,
        max_ticks=max_ticks,
        observe=observe,
    )
    return visited


def test_a_closed_node_in_the_horizon_is_avoided_with_an_order_update(two_aisles):
    config = settings(fleet={"park_idle": False}, traffic={"lookahead": 2})
    fleet, _ = make_fleet(two_aisles, {"amr-1": "x0y0"}, config=config)
    task = fleet.manager.submit(Task.transport("x0y0", "x5y0"))
    audit = OrderAudit()
    for _ in range(2):
        audit(fleet.step())
    fleet.manager.block("x4y0")
    visited = drive_task(fleet, task, audit)
    assert audit.problems == []
    assert "x4y0" not in visited
    orders = audit.sent["amr-1"]
    assert {order.order_id for order in orders} == {"ord-000001"}
    assert any(order.order_update_id > 0 for order in orders)
    assert audit.instants["amr-1"] == []


def test_a_closed_node_in_the_released_base_makes_the_robot_drop_its_order(two_aisles):
    fleet, _ = make_fleet(two_aisles, {"amr-1": "x0y0"}, config=CONFIG)
    task = fleet.manager.submit(Task.transport("x0y0", "x5y0"))
    audit = OrderAudit()
    for _ in range(2):
        audit(fleet.step())
    assert fleet.manager.traffic.released("amr-1")[-1] == "x4y0"
    fleet.manager.block("x3y0")
    visited = drive_task(fleet, task, audit)
    assert audit.problems == []
    assert "x3y0" not in visited
    assert audit.instants["amr-1"].count("cancelOrder") == 1
    assert {order.order_id for order in audit.sent["amr-1"]} == {"ord-000001", "ord-000002"}


def test_the_new_order_starts_where_the_robot_stands_and_keeps_to_the_stops_left():
    wh = Warehouse("long", ["..........", ".........."])
    fleet, _ = make_fleet(wh, {"amr-1": "x0y0"}, config=CONFIG)
    task = fleet.manager.submit(Task.transport("x1y0", "x9y0"))
    audit = OrderAudit()
    for _ in range(4):
        audit(fleet.step())
    assert fleet.manager.task_of("amr-1").stop_index == 1
    fleet.manager.block("x6y0")
    drive_task(fleet, task, audit)
    first, second = [o for o in audit.sent["amr-1"] if o.order_update_id == 0]
    assert first.order_id != second.order_id
    assert second.nodes[0].node_id == "x3y0"  # where it stood when the order was dropped
    assert second.nodes[-1].node_id == "x9y0"
    assert [a.action_type for node in second.nodes for a in node.actions] == ["unload"]


def test_a_robot_that_meets_an_obstacle_takes_another_way(two_aisles):
    fleet, events = make_fleet(two_aisles, {"amr-1": "x0y0"}, config=CONFIG)
    fleet.place_obstacle("x3y0")
    task = fleet.manager.submit(Task.transport("x0y0", "x5y0"))
    audit = OrderAudit()
    visited = drive_task(fleet, task, audit)
    assert audit.problems == []
    assert "x3y0" not in visited
    [added] = events_of(events, BlockageAdded)
    assert (added.node, added.source) == ("x3y0", "robot:amr-1")


def test_with_no_other_way_the_robot_waits_until_the_obstacle_is_gone(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
    fleet.place_obstacle("x3y0")
    task = fleet.manager.submit(Task.transport("x0y0", "x6y0"))
    audit = OrderAudit()
    for _ in range(25):
        audit(fleet.step())
    assert task.state is TaskState.IN_PROGRESS
    assert nodes_of(fleet) == {"amr-1": "x2y0"}
    fleet.clear_obstacle("x3y0")
    drive_task(fleet, task, audit)
    assert audit.problems == []
    assert nodes_of(fleet) == {"amr-1": "x6y0"}


def test_a_node_that_is_opened_by_hand_lets_the_waiting_robot_go_on(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
    task = fleet.manager.submit(Task.transport("x0y0", "x6y0"))
    audit = OrderAudit()
    for _ in range(2):
        audit(fleet.step())
    fleet.manager.block("x4y0")
    for _ in range(15):
        audit(fleet.step())
    assert task.state is TaskState.IN_PROGRESS
    fleet.manager.unblock("x4y0")
    drive_task(fleet, task, audit)
    assert audit.problems == []


def test_a_task_cancelled_while_the_robot_stops_is_let_go(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
    task = fleet.manager.submit(Task.transport("x0y0", "x6y0"))
    for _ in range(2):
        fleet.step()
    fleet.manager.block("x3y0")
    fleet.step()
    fleet.manager.cancel(task.id)
    fleet.run(5)
    assert task.state is TaskState.CANCELLED
    assert fleet.manager.task_of("amr-1") is None
