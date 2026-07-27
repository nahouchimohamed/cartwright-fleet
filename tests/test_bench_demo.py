"""The reference workload of the demo center: twelve robots, three hundred tasks."""

import pytest

from cartwright.sim import Scenario, run_scenario

pytestmark = pytest.mark.slow


@pytest.mark.parametrize("strategy", ["hungarian", "greedy", "auction"])
def test_twelve_robots_finish_three_hundred_tasks_with_every_strategy(demo_wh, strategy):
    scenario = Scenario(robots=12, tasks=300, seed=1, strategy=strategy, max_ticks=6000)
    result = run_scenario(demo_wh, scenario)
    assert result.completed == 300 and result.failed == 0
    assert result.deadlocks_unresolved == 0
    assert result.ticks < 4500
