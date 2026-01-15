import itertools

import pytest

from cartwright.allocation import AllocationContext, RobotView, cost_matrix
from cartwright.allocation.strategies import HungarianStrategy
from cartwright.tasks import Task


@pytest.fixture
def ctx(corridor_wh):
    return AllocationContext.for_warehouse(corridor_wh)


def robot(serial, node, battery=0.9):
    return RobotView(serial, node, battery)


def task(task_id, node, priority=5, **fields):
    return Task.transport(node, node, id=task_id, priority=priority, **fields)


def total(assignment, robots, tasks, ctx):
    by_serial = {r.serial: r for r in robots}
    by_id = {t.id: t for t in tasks}
    return sum(cost_matrix([by_serial[s]], [by_id[i]], ctx)[0][0] for i, s in assignment.items())


def test_the_strategy_is_named_for_the_registry():
    assert HungarianStrategy.name == "hungarian"


def test_nothing_to_assign(ctx):
    strategy = HungarianStrategy()
    assert strategy.assign([], [task("t-1", "x1y0")], ctx) == {}
    assert strategy.assign([robot("a", "x0y0")], [], ctx) == {}


def test_a_single_pair(ctx):
    assert HungarianStrategy().assign([robot("amr-1", "x0y0")], [task("t-1", "x2y0")], ctx) == {
        "t-1": "amr-1"
    }


def test_it_beats_nearest_robot_first_when_that_blocks_a_cheaper_pairing(ctx):
    robots = [robot("a", "x1y0"), robot("b", "x3y0")]
    tasks = [task("t-1", "x2y0", priority=9), task("t-2", "x0y0", priority=8)]
    assignment = HungarianStrategy().assign(robots, tasks, ctx)
    assert assignment == {"t-1": "b", "t-2": "a"}
    greedy_total = total({"t-1": "a", "t-2": "b"}, robots, tasks, ctx)
    assert total(assignment, robots, tasks, ctx) < greedy_total


def test_more_tasks_than_robots_serves_the_cheapest_set(ctx):
    robots = [robot("a", "x0y0")]
    tasks = [task("low", "x1y0", priority=1), task("high", "x1y0", priority=9)]
    assert HungarianStrategy().assign(robots, tasks, ctx) == {"high": "a"}


def test_more_robots_than_tasks_uses_the_closest_robots(ctx):
    robots = [robot("a", "x0y0"), robot("b", "x6y0"), robot("c", "x3y0")]
    tasks = [task("t-1", "x4y0")]
    assert HungarianStrategy().assign(robots, tasks, ctx) == {"t-1": "c"}


def test_infeasible_pairs_are_dropped_but_the_rest_is_assigned(ctx):
    robots = [robot("flat", "x0y0", battery=0.05), robot("ok", "x6y0")]
    tasks = [task("t-1", "x1y0"), task("t-2", "x5y0")]
    assert HungarianStrategy().assign(robots, tasks, ctx) == {"t-2": "ok"}


def test_a_task_nobody_can_serve_stays_unassigned(ctx):
    robots = [robot("a", "x0y0", battery=0.1)]
    assert HungarianStrategy().assign(robots, [task("t-1", "x2y0")], ctx) == {}


def test_the_result_does_not_depend_on_input_order(ctx):
    robots = [robot("a", "x0y0"), robot("b", "x2y0"), robot("c", "x6y0")]
    tasks = [task("t-1", "x1y0"), task("t-2", "x5y0", priority=8), task("t-3", "x3y0")]
    expected = HungarianStrategy().assign(robots, tasks, ctx)
    for r_order in itertools.permutations(robots):
        for t_order in itertools.permutations(tasks):
            assert HungarianStrategy().assign(list(r_order), list(t_order), ctx) == expected


def test_each_robot_and_task_is_used_at_most_once(ctx):
    robots = [robot(f"r{i}", f"x{i}y0") for i in range(4)]
    tasks = [task(f"t-{i}", f"x{6 - i}y0") for i in range(6)]
    assignment = HungarianStrategy().assign(robots, tasks, ctx)
    assert len(assignment) == 4
    assert len(set(assignment.values())) == 4
