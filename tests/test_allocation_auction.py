import itertools
import random

import pytest
from scipy.optimize import linear_sum_assignment

from cartwright.allocation import (
    AllocationContext,
    AuctionStrategy,
    HungarianStrategy,
    RobotView,
    cost_matrix,
)
from cartwright.allocation.auction import solve_assignment
from cartwright.tasks import Task


@pytest.fixture
def ctx(corridor_wh):
    return AllocationContext.for_warehouse(corridor_wh)


def robot(serial, node, battery=0.9):
    return RobotView(serial, node, battery)


def task(task_id, node, priority=5, **fields):
    return Task.transport(node, node, id=task_id, priority=priority, **fields)


def total(benefit, columns):
    return sum(benefit[row][col] for row, col in enumerate(columns))


def test_empty_and_single_problems():
    assert solve_assignment([]) == []
    assert solve_assignment([[3.0]]) == [0]


def test_known_optimum():
    benefit = [[7, 5, 11], [5, 4, 1], [9, 3, 2]]
    columns = solve_assignment(benefit)
    assert sorted(columns) == [0, 1, 2]
    assert total(benefit, columns) == 24


def test_matrix_must_be_square():
    with pytest.raises(ValueError, match="square"):
        solve_assignment([[1, 2, 3], [4, 5, 6]])


def test_epsilon_must_be_positive():
    with pytest.raises(ValueError, match="final_eps"):
        solve_assignment([[1]], final_eps=0)


def test_equal_benefits_resolve_the_same_way_every_time():
    benefit = [[1.0] * 4 for _ in range(4)]
    first = solve_assignment(benefit)
    assert sorted(first) == [0, 1, 2, 3]
    assert all(solve_assignment(benefit) == first for _ in range(5))


@pytest.mark.parametrize("size", [2, 3, 5, 8, 13])
def test_matches_the_exact_optimum_on_integer_matrices(size):
    rng = random.Random(size)
    for _ in range(25):
        benefit = [[rng.randint(-60, 60) for _ in range(size)] for _ in range(size)]
        columns = solve_assignment(benefit)
        assert sorted(columns) == list(range(size))
        rows, cols = linear_sum_assignment(benefit, maximize=True)
        assert total(benefit, columns) == sum(
            benefit[r][c] for r, c in zip(rows, cols, strict=True)
        )


def test_hard_penalties_do_not_stall_the_bidding():
    big = 1_000_000
    benefit = [[-5, -big, -big], [-big, -7, -big], [-big, -big, -2]]
    assert solve_assignment(benefit) == [0, 1, 2]


def test_non_integer_benefits_stay_within_the_epsilon_bound():
    rng = random.Random(3)
    size = 9
    benefit = [[rng.uniform(0, 50) for _ in range(size)] for _ in range(size)]
    columns = solve_assignment(benefit)
    rows, cols = linear_sum_assignment(benefit, maximize=True)
    best = sum(benefit[r][c] for r, c in zip(rows, cols, strict=True))
    assert best - total(benefit, columns) <= size * (1 / (size + 1)) + 1e-9


def test_strategy_beats_nearest_robot_first(ctx):
    robots = [robot("a", "x1y0"), robot("b", "x3y0")]
    tasks = [task("t-1", "x2y0", priority=9), task("t-2", "x0y0", priority=8)]
    assert AuctionStrategy().assign(robots, tasks, ctx) == {"t-1": "b", "t-2": "a"}


def test_nothing_to_assign(ctx):
    assert AuctionStrategy().assign([], [task("t-1", "x1y0")], ctx) == {}
    assert AuctionStrategy().assign([robot("a", "x1y0")], [], ctx) == {}


def test_tasks_nobody_can_serve_stay_unassigned(ctx):
    flat = [robot("flat", "x1y0", battery=0.0)]
    assert AuctionStrategy().assign(flat, [task("t-1", "x2y0")], ctx) == {}


def test_infeasible_robots_are_never_used(ctx):
    robots = [robot("flat", "x0y0", battery=0.05), robot("ok", "x6y0")]
    tasks = [task("t-1", "x1y0"), task("t-2", "x5y0")]
    assert AuctionStrategy().assign(robots, tasks, ctx) == {"t-2": "ok"}


def test_more_tasks_than_robots_serves_the_cheapest_set(ctx):
    robots = [robot("a", "x0y0")]
    tasks = [task("low", "x1y0", priority=1), task("high", "x1y0", priority=9)]
    assert AuctionStrategy().assign(robots, tasks, ctx) == {"high": "a"}


def test_more_robots_than_tasks_uses_the_closest(ctx):
    robots = [robot("a", "x0y0"), robot("b", "x6y0"), robot("c", "x3y0")]
    assert AuctionStrategy().assign(robots, [task("t-1", "x4y0")], ctx) == {"t-1": "c"}


def test_the_result_does_not_depend_on_input_order(ctx):
    robots = [robot("a", "x0y0"), robot("b", "x2y0"), robot("c", "x6y0")]
    tasks = [task("t-1", "x1y0"), task("t-2", "x5y0", priority=8), task("t-3", "x3y0")]
    expected = AuctionStrategy().assign(robots, tasks, ctx)
    for r_order in itertools.permutations(robots):
        for t_order in itertools.permutations(tasks):
            assert AuctionStrategy().assign(list(r_order), list(t_order), ctx) == expected


def spend(costs, assignment):
    return sum(costs[pair] for pair in assignment.items())


def test_same_total_cost_and_coverage_as_hungarian_on_the_demo_layout(demo_wh):
    ctx = AllocationContext.for_warehouse(demo_wh)
    nodes = [n for n in demo_wh.nodes if demo_wh.coords(n)[1] in (0, 4, 8)]
    rng = random.Random(11)
    for round_ in range(40):
        robots = [
            robot(f"r{i}", rng.choice(nodes), battery=rng.choice([0.05, 0.6, 0.9]))
            for i in range(rng.randint(1, 9))
        ]
        tasks = [
            task(f"t-{i}", rng.choice(nodes), priority=rng.randint(0, 9))
            for i in range(rng.randint(1, 9))
        ]
        by_pair = {
            (t.id, r.serial): cost_matrix([r], [t], ctx)[0][0] for t in tasks for r in robots
        }
        auction = AuctionStrategy().assign(robots, tasks, ctx)
        hungarian = HungarianStrategy().assign(robots, tasks, ctx)
        assert len(auction) == len(hungarian), round_
        assert spend(by_pair, auction) == spend(by_pair, hungarian), round_
        assert len(set(auction.values())) == len(auction), round_


def test_large_instance_agrees_with_hungarian(demo_wh):
    ctx = AllocationContext.for_warehouse(demo_wh)
    nodes = list(demo_wh.nodes)
    rng = random.Random(5)
    robots = [robot(f"r{i:02d}", rng.choice(nodes)) for i in range(24)]
    tasks = [task(f"t-{i:02d}", rng.choice(nodes), priority=rng.randint(0, 9)) for i in range(36)]
    by_pair = {(t.id, r.serial): cost_matrix([r], [t], ctx)[0][0] for t in tasks for r in robots}
    auction = AuctionStrategy().assign(robots, tasks, ctx)
    hungarian = HungarianStrategy().assign(robots, tasks, ctx)
    assert len(auction) == len(hungarian) == 24
    assert spend(by_pair, auction) == spend(by_pair, hungarian)
