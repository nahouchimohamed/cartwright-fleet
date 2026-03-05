import pytest

from cartwright.allocation import Capabilities
from cartwright.config import ConfigError, load_settings
from cartwright.events import TaskStateChanged
from cartwright.fleet import ClaimRejected, UnknownRobot, UnknownTask
from cartwright.tasks import Requirements, Task, TaskState
from fleet_helpers import events_of, make_fleet, nodes_of, settings

CLAIM = settings(fleet={"dispatch": "claim"})


def haul(**fields):
    return Task.transport("x3y0", "x5y0", **fields)


@pytest.fixture
def claim_fleet(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"}, config=CLAIM)
    fleet.run(2)
    return fleet, events


class TestClaimMode:
    def test_the_allocator_stays_out_of_it(self, claim_fleet):
        fleet, _ = claim_fleet
        task = fleet.manager.submit(haul())
        fleet.run(10)
        assert task.state is TaskState.QUEUED and task.robot is None

    def test_a_claim_gives_the_task_to_the_chosen_robot(self, claim_fleet):
        fleet, events = claim_fleet
        task = fleet.manager.submit(haul())
        assert fleet.manager.claim(task.id, "amr-1") is task
        assert (task.state, task.robot) == (TaskState.ASSIGNED, "amr-1")
        changes = [(e.old, e.new, e.robot) for e in events_of(events, TaskStateChanged)]
        assert changes[-1] == ("QUEUED", "ASSIGNED", "amr-1")

    def test_the_robot_need_not_be_the_nearest(self, claim_fleet):
        fleet, _ = claim_fleet
        task = fleet.manager.submit(Task.transport("x5y0", "x4y0"))
        fleet.manager.claim(task.id, "amr-1")
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
        assert task.robot == "amr-1"

    def test_two_claims_run_side_by_side(self, claim_fleet):
        fleet, _ = claim_fleet
        first = fleet.manager.submit(Task.transport("x1y0", "x2y0"))
        second = fleet.manager.submit(Task.transport("x5y0", "x4y0"))
        fleet.manager.claim(first.id, "amr-1")
        fleet.manager.claim(second.id, "amr-2")
        fleet.run_until(lambda: first.state is second.state is TaskState.DONE, max_ticks=60)

    def test_a_robot_without_a_task_still_parks(self, claim_fleet):
        fleet, _ = claim_fleet
        task = fleet.manager.submit(Task.transport("x1y0", "x2y0"))
        fleet.manager.claim(task.id, "amr-1")
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=40)
        fleet.run_until(lambda: nodes_of(fleet)["amr-1"] == "x0y0", max_ticks=20)

    def test_claims_also_work_in_auto_mode_before_the_next_tick(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"})
        fleet.run(2)
        task = fleet.manager.submit(Task.transport("x5y0", "x4y0"))
        fleet.manager.claim(task.id, "amr-1")
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
        assert task.robot == "amr-1"


class TestRejections:
    def test_an_unknown_task(self, claim_fleet):
        fleet, _ = claim_fleet
        with pytest.raises(UnknownTask):
            fleet.manager.claim("t-99999", "amr-1")

    def test_an_unknown_robot(self, claim_fleet):
        fleet, _ = claim_fleet
        task = fleet.manager.submit(haul())
        with pytest.raises(UnknownRobot):
            fleet.manager.claim(task.id, "amr-9")
        assert task.state is TaskState.QUEUED

    def test_a_task_that_is_already_taken(self, claim_fleet):
        fleet, _ = claim_fleet
        task = fleet.manager.submit(haul())
        fleet.manager.claim(task.id, "amr-1")
        with pytest.raises(ClaimRejected, match="is ASSIGNED, not QUEUED"):
            fleet.manager.claim(task.id, "amr-2")

    def test_a_robot_that_is_busy(self, claim_fleet):
        fleet, _ = claim_fleet
        first = fleet.manager.submit(haul())
        second = fleet.manager.submit(Task.transport("x1y0", "x2y0"))
        fleet.manager.claim(first.id, "amr-1")
        with pytest.raises(ClaimRejected, match="amr-1 is not available"):
            fleet.manager.claim(second.id, "amr-1")

    def test_a_robot_that_has_not_reported_yet(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CLAIM)
        fleet.manager.register_robot("amr-2")
        task = fleet.manager.submit(haul())
        with pytest.raises(ClaimRejected, match="amr-2 is not available"):
            fleet.manager.claim(task.id, "amr-2")

    def test_a_robot_that_is_charging(self, corridor_wh):
        from cartwright.map import Station, Warehouse

        depot = Warehouse("depot", ["......."], stations=[Station("charger-1", "charger", "x0y0")])
        fleet, _ = make_fleet(
            depot, {"amr-1": "x0y0"}, config=CLAIM, robot_options={"amr-1": {"battery": 0.2}}
        )
        task = fleet.manager.submit(haul())
        fleet.run(3)
        with pytest.raises(ClaimRejected, match="not available"):
            fleet.manager.claim(task.id, "amr-1")

    def test_a_robot_that_does_not_fit_the_task(self, claim_fleet):
        fleet, _ = claim_fleet
        task = fleet.manager.submit(haul(requirements=Requirements(classes=["cold"])))
        with pytest.raises(ClaimRejected, match="cannot take task"):
            fleet.manager.claim(task.id, "amr-1")
        assert task.state is TaskState.QUEUED

    def test_a_robot_that_can_serve_it_is_accepted(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {}, config=CLAIM)
        fleet.add_robot("amr-1", "x0y0", capabilities=Capabilities.of(classes=("amr", "cold")))
        fleet.run(2)
        task = fleet.manager.submit(haul(requirements=Requirements(classes=["cold"])))
        assert fleet.manager.claim(task.id, "amr-1").robot == "amr-1"

    def test_a_battery_too_low_for_the_trip(self, corridor_wh):
        fleet, _ = make_fleet(
            corridor_wh,
            {"amr-1": "x0y0"},
            config=CLAIM,
            robot_options={"amr-1": {"battery": 0.21}},
        )
        fleet.run(2)
        far = fleet.manager.submit(Task.transport("x6y0", "x0y0"))
        with pytest.raises(ClaimRejected, match="battery"):
            fleet.manager.claim(far.id, "amr-1")


class TestConfiguration:
    def test_auto_is_the_default(self):
        assert load_settings(env={}).fleet.dispatch == "auto"

    def test_the_environment_can_switch_modes(self):
        settings_ = load_settings(env={"CARTWRIGHT_FLEET__DISPATCH": "claim"})
        assert settings_.fleet.dispatch == "claim"

    def test_other_modes_are_refused(self):
        with pytest.raises(ConfigError, match="fleet.dispatch"):
            load_settings(env={"CARTWRIGHT_FLEET__DISPATCH": "random"})
