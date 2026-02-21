import pytest

from cartwright.fleet import OrderBuilder
from cartwright.map import Station, Warehouse
from cartwright.protocol.enums import ActionStatus
from cartwright.sim import SimRobot
from sim_helpers import errors_of, instant, run, send_order, status_of

ROUTE = [f"x{i}y0" for i in range(7)]


@pytest.fixture
def depot():
    return Warehouse(
        "depot",
        ["......."],
        stations=[Station("charger-1", "charger", "x0y0"), Station("standby-1", "standby", "x6y0")],
    )


@pytest.fixture
def builder(depot):
    return OrderBuilder(depot)


def drive(robot, builder, route=ROUTE, released=6):
    send_order(robot, builder.new_order(robot.serial, "ord-1", route, released, {}, 0.0))


def charge_of(state):
    return state.battery_state.battery_charge


class TestDrain:
    def test_driving_costs_two_thousandths_per_node(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x0y0")
        drive(robot, builder)
        run(robot, 5)
        assert robot.battery == pytest.approx(0.99)

    def test_the_state_reports_the_charge_in_percent(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.5)
        drive(robot, builder)
        steps = run(robot, 3)
        assert [round(charge_of(s), 1) for s in steps] == [49.8, 49.6, 49.4]

    def test_standing_still_costs_nothing(self, depot):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.7)
        run(robot, 20)
        assert robot.battery == 0.7

    def test_an_order_that_has_not_been_released_costs_nothing(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x0y0")
        drive(robot, builder, released=0)
        run(robot, 5)
        assert robot.battery == 1.0

    def test_the_rate_is_configurable(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x0y0", drain_per_node=0.01)
        drive(robot, builder, released=4)
        run(robot, 4)
        assert robot.battery == pytest.approx(0.96)

    def test_an_empty_battery_stops_the_robot_with_a_fatal_error(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.003)
        drive(robot, builder)
        steps = run(robot, 6)
        assert steps[-1].last_node_id == "x2y0"
        assert robot.battery == 0.0
        assert errors_of(steps[0]) == []
        assert errors_of(steps[-1]) == ["batteryEmpty"]
        assert steps[-1].errors[0].error_level.value == "FATAL"
        assert not steps[-1].driving

    def test_the_battery_never_goes_below_zero(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.001)
        drive(robot, builder)
        run(robot, 3)
        assert robot.battery == 0.0


class TestCharging:
    def test_a_parked_robot_at_a_charger_gains_one_percent_per_tick(self, depot):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.5)
        instant(robot, "startCharging", 1.0)
        steps = run(robot, 3)
        assert [round(charge_of(s), 1) for s in steps] == [51.0, 52.0, 53.0]
        assert all(s.battery_state.charging for s in steps)
        assert status_of(steps[0], "i-1") is ActionStatus.FINISHED

    def test_charging_ends_by_itself_when_the_battery_is_full(self, depot):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.98)
        instant(robot, "startCharging", 1.0)
        steps = run(robot, 4)
        assert charge_of(steps[-1]) == 100.0
        assert [s.battery_state.charging for s in steps] == [True, False, False, False]

    def test_stop_charging_ends_it_at_once(self, depot):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.5)
        instant(robot, "startCharging", 1.0)
        run(robot, 2)
        instant(robot, "stopCharging", 3.0, action_id="i-2")
        steps = run(robot, 2, start_s=3.0)
        assert [s.battery_state.charging for s in steps] == [False, False]
        assert round(charge_of(steps[-1]), 1) == 52.0
        assert status_of(steps[0], "i-2") is ActionStatus.FINISHED

    def test_stopping_when_not_charging_is_harmless(self, depot):
        robot = SimRobot("amr-1", depot, "x0y0")
        instant(robot, "stopCharging", 1.0)
        (state,) = run(robot, 1)
        assert status_of(state, "i-1") is ActionStatus.FINISHED
        assert not state.battery_state.charging

    def test_only_a_charger_node_can_charge(self, depot):
        robot = SimRobot("amr-1", depot, "x3y0", battery=0.5)
        instant(robot, "startCharging", 1.0)
        (state,) = run(robot, 1)
        assert status_of(state, "i-1") is ActionStatus.FAILED
        assert "x3y0 is not a charger" in state.action_states[0].result_description
        assert not state.battery_state.charging and robot.battery == 0.5

    def test_a_robot_with_an_order_cannot_start_charging(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.5)
        drive(robot, builder, released=0)
        instant(robot, "startCharging", 1.0)
        (state,) = run(robot, 1)
        assert status_of(state, "i-1") is ActionStatus.FAILED
        assert "busy" in state.action_states[0].result_description

    def test_a_charging_robot_stays_put_until_it_is_told_to_stop(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.5)
        instant(robot, "startCharging", 1.0)
        run(robot, 1)
        drive(robot, builder, route=ROUTE[:3], released=2)
        assert {s.last_node_id for s in run(robot, 3, start_s=2.0)} == {"x0y0"}
        instant(robot, "stopCharging", 5.0, action_id="i-2")
        steps = run(robot, 2, start_s=5.0)
        assert steps[-1].last_node_id == "x2y0"

    def test_charging_can_start_on_the_tick_the_robot_arrives(self, depot, builder):
        robot = SimRobot("amr-1", depot, "x3y0", battery=0.5)
        send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE[3::-1], 3, {}, 0.0))
        arrival = run(robot, 3)[-1]
        assert arrival.last_node_id == "x0y0" and arrival.driving
        instant(robot, "startCharging", 4.0)
        (state,) = run(robot, 1, start_s=4.0)
        assert status_of(state, "i-1") is ActionStatus.FINISHED
        assert state.battery_state.charging

    def test_a_dead_robot_can_charge(self, depot):
        robot = SimRobot("amr-1", depot, "x0y0", battery=0.0)
        instant(robot, "startCharging", 1.0)
        steps = run(robot, 2)
        assert errors_of(steps[0]) == [] and robot.battery == pytest.approx(0.02)


def test_construction_checks_the_battery_arguments(depot):
    with pytest.raises(ValueError, match="fraction"):
        SimRobot("amr-1", depot, "x0y0", battery=1.5)
    with pytest.raises(ValueError, match="cannot be negative"):
        SimRobot("amr-1", depot, "x0y0", drain_per_node=-0.1)
