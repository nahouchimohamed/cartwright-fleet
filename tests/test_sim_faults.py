import pytest

from cartwright.fleet import OrderBuilder
from cartwright.protocol.enums import ConnectionState
from cartwright.sim import Fault, FaultKind, FaultPlan, SimRobot
from sim_helpers import connections_of, errors_of, run, send_order, states_of

ROUTE = [f"x{i}y0" for i in range(7)]


@pytest.fixture
def builder(corridor_wh):
    return OrderBuilder(corridor_wh)


@pytest.fixture
def driver(corridor_wh, builder):
    robot = SimRobot("amr-1", corridor_wh, "x0y0")
    send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE, 6, {}, 0.0))
    return robot


class TestFault:
    def test_a_fault_needs_a_valid_start_and_length(self):
        with pytest.raises(ValueError, match="before tick 1"):
            Fault(0, "amr-1", FaultKind.STALL)
        with pytest.raises(ValueError, match="at least one tick"):
            Fault(1, "amr-1", FaultKind.STALL, 0)
        with pytest.raises(ValueError, match="needs a duration"):
            Fault(1, "amr-1", FaultKind.OFFLINE, None)

    def test_only_a_fatal_fault_can_last_forever(self):
        assert Fault(1, "amr-1", FaultKind.FATAL, None).duration is None


class TestPlan:
    def test_faults_are_ordered_by_tick_then_robot(self):
        plan = FaultPlan(
            [
                Fault(5, "amr-2", FaultKind.STALL),
                Fault(2, "amr-9", FaultKind.OFFLINE, 3),
                Fault(5, "amr-1", FaultKind.STALL),
            ]
        )
        assert [(f.tick, f.serial) for f in plan.faults] == [
            (2, "amr-9"),
            (5, "amr-1"),
            (5, "amr-2"),
        ]
        assert len(plan) == 3

    def test_due_returns_the_faults_of_one_tick(self):
        plan = FaultPlan([Fault(5, "amr-1", FaultKind.STALL), Fault(6, "amr-1", FaultKind.STALL)])
        assert [f.tick for f in plan.due(5)] == [5]
        assert plan.due(7) == []

    def test_an_empty_plan_has_no_faults(self):
        assert len(FaultPlan()) == 0 and FaultPlan().due(1) == []

    def test_the_same_seed_gives_the_same_plan(self):
        make = lambda seed: FaultPlan.seeded(["amr-1", "amr-2"], seed=seed, ticks=500, rate=0.02)  # noqa: E731
        assert make(7).faults == make(7).faults
        assert make(7).faults != make(8).faults

    def test_the_order_of_the_serials_does_not_matter(self):
        one = FaultPlan.seeded(["amr-1", "amr-2", "amr-3"], seed=3, ticks=300, rate=0.05)
        two = FaultPlan.seeded(["amr-3", "amr-1", "amr-2"], seed=3, ticks=300, rate=0.05)
        assert one.faults == two.faults

    def test_the_rate_sets_how_many_faults_to_expect(self):
        plan = FaultPlan.seeded(["amr-1", "amr-2"], seed=1, ticks=1000, rate=0.02)
        assert 20 <= len(plan) <= 60
        assert len(FaultPlan.seeded(["amr-1"], seed=1, ticks=100, rate=0.0)) == 0
        assert len(FaultPlan.seeded(["amr-1", "amr-2"], seed=1, ticks=10, rate=1.0)) == 20

    def test_kinds_and_durations_stay_within_bounds(self):
        plan = FaultPlan.seeded(
            ["amr-1"], seed=2, ticks=400, rate=0.1, kinds=[FaultKind.FATAL], max_duration=4
        )
        assert {f.kind for f in plan.faults} == {FaultKind.FATAL}
        assert {f.duration for f in plan.faults} <= {1, 2, 3, 4}
        assert all(1 <= f.tick <= 400 for f in plan.faults)

    def test_the_default_mix_has_no_fatal_faults(self):
        plan = FaultPlan.seeded(["amr-1"], seed=2, ticks=400, rate=0.1)
        assert {f.kind for f in plan.faults} == {FaultKind.STALL, FaultKind.OFFLINE}

    def test_bad_arguments_are_refused(self):
        with pytest.raises(ValueError, match="between 0 and 1"):
            FaultPlan.seeded(["amr-1"], seed=1, ticks=10, rate=1.5)
        with pytest.raises(ValueError, match="max_duration"):
            FaultPlan.seeded(["amr-1"], seed=1, ticks=10, max_duration=0)
        with pytest.raises(ValueError, match="fault kind"):
            FaultPlan.seeded(["amr-1"], seed=1, ticks=10, kinds=[])


class TestStall:
    def test_the_robot_waits_out_the_obstacle_and_then_drives_on(self, driver):
        run(driver, 2)
        driver.inject(Fault(3, "amr-1", FaultKind.STALL, 3))
        steps = run(driver, 5, start_s=3.0)
        assert [s.last_node_id for s in steps] == ["x2y0", "x2y0", "x2y0", "x3y0", "x4y0"]
        assert [s.driving for s in steps] == [False, False, False, True, True]

    def test_the_obstacle_is_reported_as_a_warning(self, driver):
        driver.inject(Fault(1, "amr-1", FaultKind.STALL, 2))
        steps = run(driver, 4)
        assert [errors_of(s) for s in steps] == [
            ["obstacleDetected"],
            ["obstacleDetected"],
            [],
            [],
        ]
        assert steps[0].errors[0].error_level.value == "WARNING"

    def test_a_stall_does_not_cut_the_link(self, driver):
        driver.inject(Fault(1, "amr-1", FaultKind.STALL, 2))
        assert len(states_of(driver.step(1.0))) == 1

    def test_overlapping_stalls_extend_each_other(self, driver):
        driver.inject(Fault(1, "amr-1", FaultKind.STALL, 4))
        run(driver, 1)
        driver.inject(Fault(2, "amr-1", FaultKind.STALL, 1))
        assert driver.node == "x0y0"
        steps = run(driver, 4, start_s=2.0)
        assert [s.last_node_id for s in steps] == ["x0y0", "x0y0", "x0y0", "x1y0"]


class TestFatal:
    def test_a_fatal_fault_stops_the_robot_until_it_clears(self, driver):
        driver.inject(Fault(1, "amr-1", FaultKind.FATAL, 3))
        steps = run(driver, 5)
        assert [s.last_node_id for s in steps] == ["x0y0", "x0y0", "x0y0", "x1y0", "x2y0"]
        assert [bool(s.errors) for s in steps] == [True, True, True, False, False]
        assert steps[0].errors[0].error_level.value == "FATAL"

    def test_a_fault_without_an_end_never_clears(self, driver):
        driver.inject(Fault(1, "amr-1", FaultKind.FATAL, None))
        steps = run(driver, 30)
        assert {s.last_node_id for s in steps} == {"x0y0"}
        assert all(errors_of(s) == ["hardwareFault"] for s in steps)


class TestOffline:
    def test_nothing_is_published_during_the_outage(self, driver):
        run(driver, 1)
        driver.inject(Fault(2, "amr-1", FaultKind.OFFLINE, 3))
        assert [driver.step(float(t)) for t in (2, 3, 4)] == [[], [], []]
        assert len(states_of(driver.step(5.0))) == 1

    def test_the_robot_announces_itself_again_when_it_is_back(self, driver):
        run(driver, 1)
        driver.inject(Fault(2, "amr-1", FaultKind.OFFLINE, 2))
        driver.step(2.0)
        driver.step(3.0)
        back = driver.step(4.0)
        assert [c.connection_state for c in connections_of(back)] == [ConnectionState.ONLINE]
        assert connections_of(back)[0].header_id == 1

    def test_the_robot_keeps_driving_its_order_while_offline(self, driver):
        run(driver, 1)
        driver.inject(Fault(2, "amr-1", FaultKind.OFFLINE, 3))
        for tick in (2, 3, 4):
            driver.step(float(tick))
        assert driver.node == "x4y0"
        assert driver.offline is True
        driver.step(5.0)
        assert driver.offline is False

    def test_messages_sent_during_the_outage_are_lost(self, corridor_wh, builder):
        robot = SimRobot("amr-1", corridor_wh, "x0y0")
        run(robot, 1)
        robot.inject(Fault(2, "amr-1", FaultKind.OFFLINE, 2))
        send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE, 6, {}, 0.0))
        steps = run(robot, 4, start_s=2.0)
        assert robot.node == "x0y0" and robot.order_id == ""
        assert len(steps) == 2

    def test_messages_after_the_outage_arrive(self, corridor_wh, builder):
        robot = SimRobot("amr-1", corridor_wh, "x0y0")
        run(robot, 1)
        robot.inject(Fault(2, "amr-1", FaultKind.OFFLINE, 1))
        run(robot, 1, start_s=2.0)
        send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE, 6, {}, 0.0))
        run(robot, 2, start_s=3.0)
        assert robot.order_id == "ord-1" and robot.node == "x2y0"
