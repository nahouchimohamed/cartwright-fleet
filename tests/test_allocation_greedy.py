import itertools
import random
from typing import get_args

import pytest

from cartwright.allocation import (
    AllocationContext,
    GreedyStrategy,
    HungarianStrategy,
    RobotView,
    UnknownStrategy,
    cost_matrix,
    get_strategy,
    strategy_names,
)
from cartwright.config import FleetConfig
from cartwright.tasks import Task


@pytest.fixture
def ctx(corridor_wh):
    return AllocationContext.for_warehouse(corridor_wh)


def robot(serial, node, battery=0.9):
    return RobotView(serial, node, battery)


def task(task_id, node, priority=5, **fields):
    return Task.transport(node, node, id=task_id, priority=priority, **fields)


def test_each_task_takes_the_nearest_robot_in_priority_order(ctx):
    robots = [robot("a", "x1y0"), robot("b", "x3y0")]
    tasks = [task("t-1", "x2y0", priority=9), task("t-2", "x0y0", priority=8)]
    # t-1 is served first and ties between a and b, so the lower serial wins; b is left for t-2.
    assert GreedyStrategy().assign(robots, tasks, ctx) == {"t-1": "a", "t-2": "b"}


def test_high_priority_tasks_are_served_before_nearer_low_priority_ones(ctx):
    robots = [robot("a", "x0y0")]
    tasks = [task("near-low", "x1y0", priority=1), task("far-high", "x6y0", priority=9)]
    assert GreedyStrategy().assign(robots, tasks, ctx) == {"far-high": "a"}


def test_older_tasks_win_among_equal_priorities(ctx):
    robots = [robot("a", "x0y0")]
    new = task("t-new", "x1y0", created_at_s=50.0)
    old = task("t-old", "x1y0", created_at_s=10.0)
    assert GreedyStrategy().assign(robots, [new, old], ctx) == {"t-old": "a"}


def test_infeasible_robots_are_skipped(ctx):
    robots = [robot("flat", "x1y0", battery=0.05), robot("ok", "x6y0")]
    assert GreedyStrategy().assign(robots, [task("t-1", "x1y0")], ctx) == {"t-1": "ok"}


def test_tasks_nobody_can_serve_are_left_out(ctx):
    assert (
        GreedyStrategy().assign([robot("flat", "x1y0", battery=0.0)], [task("t-1", "x2y0")], ctx)
        == {}
    )
    assert GreedyStrategy().assign([], [task("t-1", "x2y0")], ctx) == {}


def test_a_robot_serves_one_task(ctx):
    robots = [robot("a", "x0y0")]
    tasks = [task("t-1", "x1y0"), task("t-2", "x2y0")]
    assert len(GreedyStrategy().assign(robots, tasks, ctx)) == 1


def test_the_result_does_not_depend_on_input_order(ctx):
    robots = [robot("a", "x0y0"), robot("b", "x2y0"), robot("c", "x6y0")]
    tasks = [task("t-1", "x1y0"), task("t-2", "x5y0", priority=8), task("t-3", "x3y0")]
    expected = GreedyStrategy().assign(robots, tasks, ctx)
    for r_order in itertools.permutations(robots):
        for t_order in itertools.permutations(tasks):
            assert GreedyStrategy().assign(list(r_order), list(t_order), ctx) == expected


def spend(costs, assignment):
    return sum(costs[(task_id, serial)] for task_id, serial in assignment.items())


def test_hungarian_never_costs_more_than_greedy_on_the_demo_layout(demo_wh):
    ctx = AllocationContext.for_warehouse(demo_wh)
    nodes = [n for n in demo_wh.nodes if demo_wh.coords(n)[1] in (0, 4, 8)]
    rng = random.Random(7)
    for round_ in range(20):
        robots = [robot(f"r{i}", rng.choice(nodes)) for i in range(5)]
        tasks = [task(f"t-{i}", rng.choice(nodes), priority=rng.randint(0, 9)) for i in range(5)]
        costs = {(t.id, r.serial): cost_matrix([r], [t], ctx)[0][0] for t in tasks for r in robots}
        greedy = GreedyStrategy().assign(robots, tasks, ctx)
        optimal = HungarianStrategy().assign(robots, tasks, ctx)
        assert len(optimal) == len(greedy) == 5, round_
        assert spend(costs, optimal) <= spend(costs, greedy), round_


def test_registry_builds_strategies_by_name():
    assert isinstance(get_strategy("hungarian"), HungarianStrategy)
    assert isinstance(get_strategy("greedy"), GreedyStrategy)
    assert strategy_names() == ["auction", "greedy", "hungarian"]


def test_unknown_strategy_lists_the_choices():
    with pytest.raises(
        UnknownStrategy, match="unknown allocation strategy 'nearest'.*auction, greedy, hungarian"
    ):
        get_strategy("nearest")


def test_every_configurable_strategy_is_registered():
    configurable = get_args(FleetConfig.model_fields["strategy"].annotation)
    assert sorted(configurable) == strategy_names()
