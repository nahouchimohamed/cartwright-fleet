"""Whole runs over bad links: every task is still done, whatever the seed."""

import pytest

from cartwright.sim import FaultKind, FaultPlan, LinkQuality, LossyHub, Scenario
from cartwright.sim.scenarios import ScenarioRun

BAD_LINK = LinkQuality(drop=0.15, duplicate=0.05, reorder=0.05, jitter_s=1.0)


def run_over(wh, seed, *, link=BAD_LINK, robots=4, tasks=15, rate=0.004):
    hub = LossyHub(down=link, up=link, seed=seed)
    serials = [f"amr-{n:02d}" for n in range(1, robots + 1)]
    plan = FaultPlan.seeded(
        serials, seed=seed, ticks=3000, rate=rate, kinds=(FaultKind.OFFLINE,), max_duration=15
    )
    scenario = Scenario(robots=robots, tasks=tasks, seed=seed, max_ticks=6000)
    run = ScenarioRun(wh, scenario, hub=hub, faults=plan)
    while not run.done:
        run.step()
    return run.result(), plan, hub


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_every_task_is_done_over_a_lossy_link_with_dropouts(demo_wh, seed):
    result, plan, hub = run_over(demo_wh, seed)
    assert len(plan) > 20, "the run really was disturbed"
    assert hub.down.dropped > 100 and hub.up.dropped > 100
    assert result.completed == 15
    assert result.deadlocks_unresolved == 0


def test_the_same_seed_gives_the_same_run(demo_wh):
    first, _, _ = run_over(demo_wh, 5, tasks=6)
    second, _, _ = run_over(demo_wh, 5, tasks=6)
    assert first == second
