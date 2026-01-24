"""Situations a dispatcher meets on the floor, run against every strategy."""

import pytest

from cartwright.allocation import (
    AllocationContext,
    Capabilities,
    RobotView,
    get_strategy,
    strategy_names,
)
from cartwright.tasks import Requirements, Task

strategies = pytest.mark.parametrize("strategy", strategy_names())


@pytest.fixture
def ctx(demo_wh):
    return AllocationContext.for_warehouse(demo_wh)


def robot(serial, node, battery=0.9, **fields):
    return RobotView(serial, node, battery, **fields)


def haul(task_id, pickup, dropoff, priority=5, **requirements):
    return Task.transport(
        pickup,
        dropoff,
        id=task_id,
        priority=priority,
        requirements=Requirements(**requirements),
    )


@strategies
def test_a_heavy_load_waits_for_the_heavy_lifter(strategy, ctx):
    light = robot("amr-1", "x5y0")
    heavy = robot("amr-2", "x20y0", capabilities=Capabilities.of(max_payload_kg=120))
    tasks = [haul("t-1", "pick-1", "dock-1", payload_kg=60)]
    assert get_strategy(strategy).assign([light, heavy], tasks, ctx) == {"t-1": "amr-2"}


@strategies
def test_a_task_nobody_can_lift_is_not_assigned(strategy, ctx):
    robots = [robot("amr-1", "x5y0"), robot("amr-2", "x20y0")]
    tasks = [haul("t-1", "pick-1", "dock-1", payload_kg=60)]
    assert get_strategy(strategy).assign(robots, tasks, ctx) == {}


@strategies
def test_class_requirements_pick_the_matching_robot(strategy, ctx):
    plain = robot("amr-1", "x2y0")
    cold = robot("amr-2", "x20y0", capabilities=Capabilities.of(classes=("amr", "cold-chain")))
    tasks = [haul("t-1", "x3y0", "dock-1", classes=["cold-chain"])]
    assert get_strategy(strategy).assign([plain, cold], tasks, ctx) == {"t-1": "amr-2"}


@strategies
def test_two_tote_orders_need_a_two_tote_robot(strategy, ctx):
    single = robot("amr-1", "x2y0")
    double = robot("amr-2", "x20y0", capabilities=Capabilities.of(totes=2))
    tasks = [haul("t-1", "x3y0", "dock-1", totes=2)]
    assert get_strategy(strategy).assign([single, double], tasks, ctx) == {"t-1": "amr-2"}


@strategies
def test_robots_that_are_not_automatic_or_faulted_are_skipped(strategy, ctx):
    robots = [
        robot("amr-1", "x2y0", automatic=False),
        robot("amr-2", "x2y0", fatal_error=True),
        robot("amr-3", "x20y0"),
    ]
    tasks = [haul("t-1", "x3y0", "dock-1")]
    assert get_strategy(strategy).assign(robots, tasks, ctx) == {"t-1": "amr-3"}


@strategies
def test_a_robot_on_a_thin_battery_only_takes_short_jobs(strategy, ctx):
    tired = robot("amr-1", "x0y0", battery=0.22)
    near = haul("near", "x1y0", "x2y0")
    far = haul("far", "pick-4", "dock-2")
    assert get_strategy(strategy).assign([tired], [near], ctx) == {"near": "amr-1"}
    assert get_strategy(strategy).assign([tired], [far], ctx) == {}


@strategies
def test_a_nearly_flat_robot_can_still_be_sent_to_a_charger(strategy, ctx):
    task = Task.charge("charger-1", id="charge-1")
    flat = robot("amr-1", "x1y12", battery=0.001)
    assert get_strategy(strategy).assign([flat], [task], ctx) == {}
    nearly = robot("amr-1", "x1y12", battery=0.02)
    assert get_strategy(strategy).assign([nearly], [task], ctx) == {"charge-1": "amr-1"}
    assert get_strategy(strategy).assign([nearly], [haul("t-1", "x1y12", "x3y12")], ctx) == {}


@strategies
def test_scarce_robots_go_to_the_highest_priorities(strategy, ctx):
    robots = [robot("amr-1", "x4y0"), robot("amr-2", "x6y0")]
    tasks = [
        haul("p3", "x5y0", "x5y0", priority=3),
        haul("p9", "x5y0", "x5y0", priority=9),
        haul("p5", "x5y0", "x5y0", priority=5),
        haul("p7", "x5y0", "x5y0", priority=7),
    ]
    assignment = get_strategy(strategy).assign(robots, tasks, ctx)
    assert set(assignment) == {"p9", "p7"}
    assert set(assignment.values()) == {"amr-1", "amr-2"}


@strategies
def test_a_blocked_aisle_makes_the_task_unreachable(strategy, demo_wh):
    open_ctx = AllocationContext.for_warehouse(demo_wh)
    walled = AllocationContext.for_warehouse(
        demo_wh, blocked=frozenset(f"x4y{y}" for y in range(14))
    )
    robots = [robot("amr-1", "x1y13")]
    tasks = [haul("t-1", "standby-2", "dock-1")]
    assert get_strategy(strategy).assign(robots, tasks, open_ctx) == {"t-1": "amr-1"}
    assert get_strategy(strategy).assign(robots, tasks, walled) == {}


@strategies
def test_more_robots_than_tasks_leaves_the_rest_idle(strategy, ctx):
    robots = [robot(f"amr-{i}", f"x{2 * i}y0") for i in range(1, 6)]
    tasks = [haul("t-1", "x4y0", "x4y0"), haul("t-2", "x10y0", "x10y0")]
    assignment = get_strategy(strategy).assign(robots, tasks, ctx)
    assert assignment == {"t-1": "amr-2", "t-2": "amr-5"}


@strategies
def test_no_robot_ever_gets_two_tasks(strategy, ctx):
    robots = [robot(f"amr-{i}", f"x{i}y0") for i in range(3)]
    tasks = [haul(f"t-{i}", f"x{i + 5}y0", "dock-1", priority=i) for i in range(8)]
    assignment = get_strategy(strategy).assign(robots, tasks, ctx)
    assert len(assignment) == 3
    assert len(set(assignment.values())) == 3
