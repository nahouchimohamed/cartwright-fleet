import pytest

from cartwright.allocation import (
    INFEASIBLE,
    AllocationContext,
    Capabilities,
    RobotView,
    cost_matrix,
    infeasibility,
    pair_cost,
    task_distance,
)
from cartwright.map import Warehouse
from cartwright.tasks import Requirements, Task


@pytest.fixture
def ctx(corridor_wh):
    return AllocationContext.for_warehouse(corridor_wh)


def robot(serial="amr-1", node="x0y0", **fields):
    return RobotView(serial, node, fields.pop("battery", 0.9), **fields)


def test_cost_is_route_length_plus_priority_term(ctx):
    task = Task.transport("x2y0", "x5y0", priority=9)
    assert task_distance(task, "x0y0", ctx) == 5
    assert pair_cost(robot(), task, ctx) == 5
    assert pair_cost(robot(), Task.transport("x2y0", "x5y0", priority=5), ctx) == 5 + 12
    assert pair_cost(robot(), Task.transport("x2y0", "x5y0", priority=0), ctx) == 5 + 27


def test_a_closer_robot_is_cheaper(ctx):
    task = Task.transport("x4y0", "x6y0")
    near = pair_cost(robot(node="x3y0"), task, ctx)
    far = pair_cost(robot(node="x0y0"), task, ctx)
    assert near < far
    assert far - near == 3


def test_station_names_are_resolved(ctx):
    task = Task.transport("standby-west", "standby-east")
    assert task_distance(task, "x0y0", ctx) == 6


def test_a_robot_standing_on_the_first_stop_pays_only_for_the_legs(ctx):
    task = Task.transport("x2y0", "x4y0", priority=9)
    assert pair_cost(robot(node="x2y0"), task, ctx) == 2


def test_cost_matrix_has_tasks_as_rows_and_robots_as_columns(ctx):
    robots = [robot("amr-1", "x0y0"), robot("amr-2", "x6y0")]
    tasks = [Task.transport("x1y0", "x2y0", priority=9), Task.transport("x5y0", "x4y0", priority=9)]
    assert cost_matrix(robots, tasks, ctx) == [[2, 6], [6, 2]]
    assert cost_matrix([], tasks, ctx) == [[], []]
    assert cost_matrix(robots, [], ctx) == []


def test_distances_come_from_the_shared_cache(ctx):
    robots = [robot("amr-1", "x0y0"), robot("amr-2", "x6y0")]
    tasks = [Task.transport("x1y0", "x2y0"), Task.transport("x5y0", "x4y0")]
    cost_matrix(robots, tasks, ctx)
    cost_matrix(robots, tasks, ctx)
    assert ctx.distances.hits > ctx.distances.misses


def test_unreachable_stops_are_infeasible():
    wh = Warehouse("split", [".#."])
    ctx = AllocationContext.for_warehouse(wh)
    task = Task.transport("x2y0", "x2y0")
    assert infeasibility(robot(node="x0y0"), task, ctx) == "a stop is unreachable"
    assert pair_cost(robot(node="x0y0"), task, ctx) == INFEASIBLE


def test_one_way_lanes_make_pairs_asymmetric(demo_wh):
    ctx = AllocationContext.for_warehouse(demo_wh)
    task = Task.transport("x24y2", "x24y1", priority=9)
    assert task_distance(task, "x24y2", ctx) > 1


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"automatic": False}, "robot is not in AUTOMATIC mode"),
        ({"fatal_error": True}, "robot reports a fatal error"),
    ],
)
def test_robot_state_makes_a_pair_infeasible(ctx, fields, reason):
    task = Task.transport("x1y0", "x2y0")
    assert infeasibility(robot(**fields), task, ctx) == reason
    assert pair_cost(robot(**fields), task, ctx) == INFEASIBLE
    assert infeasibility(robot(), task, ctx) is None


def test_capability_mismatch_is_infeasible(ctx):
    task = Task.transport("x1y0", "x2y0", requirements=Requirements(totes=3))
    assert infeasibility(robot(), task, ctx) == "needs 3 totes, robot has 1"
    big = robot(capabilities=Capabilities(totes=3))
    assert infeasibility(big, task, ctx) is None


def test_low_battery_is_infeasible_once_the_trip_is_counted(demo_wh):
    ctx = AllocationContext.for_warehouse(demo_wh)
    task = Task.transport("x0y0", "x25y13")
    length = task_distance(task, "x0y0", ctx)
    assert length == 38
    needed = 0.2 + 38 * 0.002
    low = robot(node="x0y0", battery=needed - 0.01)
    high = robot(node="x0y0", battery=needed + 0.01)
    assert "battery" in infeasibility(low, task, ctx)
    assert pair_cost(low, task, ctx) == INFEASIBLE
    assert infeasibility(high, task, ctx) is None


def test_charge_tasks_do_not_need_the_task_reserve(ctx):
    task = Task.charge("x3y0")
    assert infeasibility(robot(battery=0.05), task, ctx) is None
    assert "battery" in infeasibility(robot(battery=0.05), Task.park("x3y0"), ctx)


def test_the_battery_settings_are_configurable(corridor_wh):
    ctx = AllocationContext.for_warehouse(corridor_wh, min_task_battery=0.5, drain_per_node=0.1)
    task = Task.transport("x1y0", "x2y0")
    assert infeasibility(robot(battery=0.6), task, ctx) == (
        "battery 0.60 is below the 0.70 the task needs"
    )
    assert infeasibility(robot(battery=0.9), task, ctx) is None
