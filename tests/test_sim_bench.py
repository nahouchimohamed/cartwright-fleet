import json

import pytest

import cartwright.cli as cli
from cartwright.cli import main
from cartwright.sim import (
    Fault,
    FaultKind,
    FaultPlan,
    LinkQuality,
    LossyHub,
    Scenario,
    ScenarioRun,
    run_scenario,
    start_nodes,
)
from cartwright.sim.scenarios import percentile

SMALL = Scenario(robots=3, tasks=12, seed=1)


class TestPercentile:
    def test_it_uses_the_nearest_rank(self):
        values = list(range(1, 21))
        assert percentile(values, 95) == 19
        assert percentile(values, 50) == 10
        assert percentile(values, 100) == 20

    def test_the_order_of_the_input_does_not_matter(self):
        assert percentile([9, 1, 5, 3], 50) == 3

    def test_an_empty_list_gives_zero(self):
        assert percentile([], 95) == 0.0

    def test_a_single_value_is_every_percentile(self):
        assert percentile([7.5], 1) == percentile([7.5], 99) == 7.5


class TestStartNodes:
    def test_robots_start_on_standby_cells_first(self, demo_wh):
        nodes = start_nodes(demo_wh, 6)
        assert nodes == [
            s.node for s in sorted(demo_wh.stations_of("standby"), key=lambda s: s.name)
        ]

    def test_more_robots_than_standby_cells_spill_onto_chargers(self, demo_wh):
        nodes = start_nodes(demo_wh, 8)
        chargers = {s.node for s in demo_wh.stations_of("charger")}
        assert set(nodes[6:]) <= chargers

    def test_no_node_is_used_twice(self, demo_wh):
        nodes = start_nodes(demo_wh, 40)
        assert len(set(nodes)) == 40

    def test_a_map_without_room_is_refused(self, corridor_wh):
        with pytest.raises(ValueError, match="room for"):
            start_nodes(corridor_wh, 50)


class TestScenarioRun:
    @pytest.mark.parametrize("strategy", ["hungarian", "greedy", "auction"])
    def test_every_strategy_clears_a_small_workload(self, demo_wh, strategy):
        result = run_scenario(demo_wh, Scenario(robots=3, tasks=12, seed=1, strategy=strategy))
        assert result.completed == 12 and result.failed == 0
        assert result.strategy == strategy and result.map == "demo-dc"

    def test_the_results_make_sense(self, demo_wh):
        result = run_scenario(demo_wh, SMALL)
        assert 0 < result.robot_utilization <= 1
        assert 0 < result.mean_wait_ticks < result.ticks
        assert result.p95_task_ticks <= result.ticks
        assert result.deadlocks_resolved <= result.deadlocks_detected

    @pytest.mark.parametrize("strategy", ["greedy", "auction"])
    def test_a_cycle_that_cleared_is_not_counted_as_unresolved(self, demo_wh, strategy):
        # In these runs traffic control met a cycle with no free node to step into, and the
        # cycle cleared a few ticks later when other robots had moved.
        result = run_scenario(demo_wh, Scenario(robots=6, tasks=20, seed=1, strategy=strategy))
        assert result.completed == 20
        assert result.deadlocks_unresolved == 0

    def test_the_same_seed_gives_the_same_numbers(self, demo_wh):
        assert run_scenario(demo_wh, SMALL).to_dict() == run_scenario(demo_wh, SMALL).to_dict()

    def test_a_different_seed_changes_the_work(self, demo_wh):
        other = Scenario(robots=3, tasks=12, seed=2)
        assert run_scenario(demo_wh, SMALL).ticks != run_scenario(demo_wh, other).ticks

    def test_more_robots_finish_sooner(self, demo_wh):
        few = run_scenario(demo_wh, Scenario(robots=1, tasks=12, seed=1))
        many = run_scenario(demo_wh, Scenario(robots=4, tasks=12, seed=1))
        assert few.completed == many.completed == 12
        assert many.ticks < few.ticks

    def test_a_run_stops_at_the_tick_limit(self, demo_wh):
        result = run_scenario(demo_wh, Scenario(robots=1, tasks=30, seed=1, max_ticks=50))
        assert result.ticks == 50 and result.completed < 30

    def test_a_scenario_can_run_over_a_hub_of_its_own(self, demo_wh):
        # Robots whose first messages are lost are not known to the manager yet, and the run
        # has to cope with that.
        hub = LossyHub(up=LinkQuality(drop=0.5), seed=3)
        run = ScenarioRun(demo_wh, Scenario(robots=2, tasks=4, max_ticks=30), hub=hub)
        while not run.done:
            run.step()
        assert run.fleet.hub is hub and hub.up.dropped > 0

    def test_a_scenario_can_inject_faults(self, demo_wh):
        plan = FaultPlan([Fault(3, "amr-01", FaultKind.OFFLINE, 5)])
        run = ScenarioRun(demo_wh, Scenario(robots=1, tasks=2, max_ticks=20), faults=plan)
        robot = run.fleet.hub.robot("amr-01")
        seen = []
        for _ in range(10):
            run.step()
            seen.append(robot.offline)
        assert seen == [False, False, True, True, True, True, True, False, False, False]

    def test_the_run_can_be_stepped_by_hand(self, demo_wh):
        run = ScenarioRun(demo_wh, SMALL)
        assert not run.done
        for _ in range(5):
            run.step()
        assert run.fleet.ticks == 5
        assert len(run.ids) == 12

    def test_settings_other_than_the_strategy_are_kept(self, demo_wh):
        from cartwright.config import Settings

        settings = Settings.model_validate({"fleet": {"allocation_window": 4}})
        run = ScenarioRun(demo_wh, SMALL, settings)
        assert run.manager.settings.fleet.allocation_window == 4
        assert run.manager.settings.fleet.strategy == "hungarian"

    def test_the_result_is_plain_json(self, demo_wh):
        document = run_scenario(demo_wh, SMALL).to_dict()
        assert json.loads(json.dumps(document)) == document


class TestBenchCommand:
    def run(self, capsys, *argv):
        code = main(["bench", "--map", cli_demo(), *argv])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def test_it_prints_one_result_as_json(self, capsys):
        code, out, _ = self.run(capsys, "--robots", "3", "--tasks", "12")
        document = json.loads(out)
        assert code == 0
        assert document["completed"] == 12 and document["strategy"] == "hungarian"
        assert set(document) >= {
            "ticks",
            "completed",
            "mean_wait_ticks",
            "p95_task_ticks",
            "deadlocks_detected",
            "deadlocks_resolved",
            "robot_utilization",
        }

    def test_all_compares_the_strategies(self, capsys):
        code, out, _ = self.run(capsys, "--robots", "3", "--tasks", "12", "--strategy", "all")
        document = json.loads(out)
        assert code == 0
        assert list(document) == ["hungarian", "greedy", "auction"]
        assert all(entry["completed"] == 12 for entry in document.values())

    def test_a_stuck_run_exits_with_one_and_says_so(self, capsys):
        code, out, err = self.run(capsys, "--robots", "1", "--tasks", "30", "--max-ticks", "40")
        assert code == 1
        assert json.loads(out)["completed"] < 30
        assert "left work undone" in err

    def test_an_unknown_strategy_is_a_usage_error(self, capsys):
        with pytest.raises(SystemExit) as exit_info:
            self.run(capsys, "--strategy", "random")
        assert exit_info.value.code == 2


def cli_demo() -> str:
    return str(cli.Path(__file__).resolve().parent.parent / "maps" / "demo-dc.yaml")
