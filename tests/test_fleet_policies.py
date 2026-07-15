from cartwright.events import RobotStateChanged
from cartwright.map import Station, Warehouse, Zone
from cartwright.protocol.enums import Topic
from cartwright.sim import SimRobot
from cartwright.tasks import Task, TaskKind, TaskState
from fleet_helpers import OrderAudit, events_of, make_fleet, nodes_of, run_audited, settings


def yard(chargers=("x0y1", "x2y1"), standby=("x7y1", "x8y1")):
    stations = [Station(f"charger-{i}", "charger", n) for i, n in enumerate(chargers, 1)]
    stations += [Station(f"standby-{i}", "standby", n) for i, n in enumerate(standby, 1)]
    return Warehouse("yard", ["." * 9, "." * 9], stations=stations)


def low(serial="amr-1", battery=0.2):
    return {serial: {"battery": battery}}


def charging(fleet, serial="amr-1"):
    def check():
        record = fleet.manager.registry.get(serial)
        return bool(record and record.charging)

    return check


def status(fleet, serial="amr-1"):
    return fleet.manager.robot_status(serial)


def battery(fleet, serial="amr-1"):
    return fleet.hub.robot(serial).battery


def auto_tasks(fleet, kind):
    return [t for t in fleet.manager.tasks() if t.auto and t.kind is kind]


class TestCharging:
    def test_a_low_robot_drives_to_the_nearest_charger_and_charges(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x5y0"}, robot_options=low())
        fleet.run_until(charging(fleet), max_ticks=40)
        assert nodes_of(fleet) == {"amr-1": "x2y1"}
        (trip,) = auto_tasks(fleet, TaskKind.CHARGE)
        assert trip.state is TaskState.DONE and trip.priority == 7
        assert trip.stops[0].location == "charger-2"
        assert status(fleet) == "charging"

    def test_charging_goes_on_until_the_resume_level(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x5y0"}, robot_options=low())
        fleet.run_until(charging(fleet), max_ticks=40)
        fleet.run_until(lambda: not charging(fleet)(), max_ticks=100)
        assert 0.8 <= battery(fleet) < 0.83

    def test_a_robot_standing_on_a_charger_charges_without_travelling(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x0y1"}, robot_options=low())
        fleet.run_until(charging(fleet), max_ticks=10)
        assert auto_tasks(fleet, TaskKind.CHARGE) == []
        assert nodes_of(fleet) == {"amr-1": "x0y1"}

    def test_robots_above_the_threshold_are_left_alone(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x7y1"}, robot_options=low(battery=0.3))
        fleet.run(10)
        assert fleet.manager.tasks() == []
        assert status(fleet) == "idle"

    def test_a_robot_charges_when_queued_work_does_not_fit_its_battery(self):
        config = settings(battery={"min_task": 0.4})
        fleet, _ = make_fleet(
            yard(), {"amr-1": "x7y1"}, config=config, robot_options=low(battery=0.35)
        )
        task = fleet.manager.submit(Task.transport("x4y0", "x5y0"))
        fleet.run_until(charging(fleet), max_ticks=40)
        assert task.state is TaskState.QUEUED
        fleet.run_until(lambda: task.state is TaskState.ASSIGNED, max_ticks=300)
        assert battery(fleet) >= 0.97
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=100)

    def test_a_robot_between_the_limits_charges_only_while_work_is_waiting(self):
        config = settings(battery={"min_task": 0.4})
        fleet, _ = make_fleet(
            yard(), {"amr-1": "x7y1"}, config=config, robot_options=low(battery=0.35)
        )
        fleet.run(20)
        assert fleet.manager.tasks() == []
        assert status(fleet) == "idle"

    def test_work_a_full_battery_could_not_do_does_not_send_a_robot_to_charge(self):
        config = settings(battery={"min_task": 0.4, "drain_per_node": 0.5})
        fleet, _ = make_fleet(
            yard(), {"amr-1": "x7y1"}, config=config, robot_options=low(battery=0.35)
        )
        task = fleet.manager.submit(Task.transport("x1y0", "x2y0"))
        fleet.run(30)
        assert task.state is TaskState.QUEUED
        assert auto_tasks(fleet, TaskKind.CHARGE) == []

    def test_the_status_follows_the_trip(self):
        fleet, events = make_fleet(yard(), {"amr-1": "x5y0"}, robot_options=low())
        fleet.run_until(charging(fleet), max_ticks=40)
        fleet.run_until(lambda: status(fleet) == "idle", max_ticks=100)
        changes = [(e.old, e.new) for e in events_of(events, RobotStateChanged)]
        assert changes[:4] == [
            ("unknown", "working"),
            ("working", "charging"),
            ("charging", "working"),
            ("working", "idle"),
        ]

    def test_a_charging_robot_gets_no_other_work(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x5y0"}, robot_options=low())
        task = fleet.manager.submit(Task.transport("x4y0", "x5y0"))
        fleet.run_until(charging(fleet), max_ticks=40)
        fleet.run(20)
        assert task.state is TaskState.QUEUED
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=120)
        assert battery(fleet) >= 0.78

    def test_a_charged_robot_is_free_for_work_again(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x5y0", "amr-2": "x6y0"}, robot_options=low())
        task = fleet.manager.submit(Task.transport("x4y0", "x5y0"))
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
        assert task.robot == "amr-2"

    def test_two_low_robots_use_two_chargers(self):
        options = {**low("amr-1"), **low("amr-2")}
        fleet, _ = make_fleet(yard(), {"amr-1": "x4y0", "amr-2": "x5y0"}, robot_options=options)
        fleet.run_until(
            lambda: charging(fleet, "amr-1")() and charging(fleet, "amr-2")(), max_ticks=60
        )
        assert set(nodes_of(fleet).values()) == {"x0y1", "x2y1"}

    def test_with_one_charger_the_second_robot_waits_its_turn(self):
        wh = yard(chargers=("x2y1",))
        options = {**low("amr-1"), **low("amr-2")}
        fleet, _ = make_fleet(wh, {"amr-1": "x3y0", "amr-2": "x5y0"}, robot_options=options)
        audit = OrderAudit()
        frames = []
        peak = {"amr-1": 0.0, "amr-2": 0.0}

        def watch(f):
            frames.append(nodes_of(f))
            for serial in peak:
                peak[serial] = max(peak[serial], battery(f, serial))

        run_audited(
            fleet, audit, until=lambda: min(peak.values()) >= 0.8, max_ticks=400, observe=watch
        )
        assert audit.problems == []
        assert all(len(set(frame.values())) == len(frame) for frame in frames)

    def test_a_robot_that_refuses_to_charge_is_not_asked_every_tick(self):
        wh = yard()
        fleet, _ = make_fleet(wh, {}, robot_options={})
        deaf = Warehouse("deaf", ["." * 9, "." * 9])
        fleet.hub.add(SimRobot("amr-1", deaf, "x0y1", battery=0.2))
        asked = []
        for _ in range(25):
            asked += [
                m for m in fleet.step() if m.topic is Topic.INSTANT_ACTIONS and m.serial == "amr-1"
            ]
        assert len(asked) == 1

    def test_charge_trips_are_marked_as_automatic(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x5y0"}, robot_options=low())
        fleet.run(3)
        assert all(task.auto for task in fleet.manager.tasks())
        submitted = fleet.manager.submit(Task.transport("x1y0", "x2y0"))
        assert submitted.auto is False


class TestParking:
    def test_an_idle_robot_goes_to_the_nearest_free_standby_cell(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x4y0"})
        fleet.run_until(lambda: nodes_of(fleet)["amr-1"] == "x7y1", max_ticks=30)
        (trip,) = auto_tasks(fleet, TaskKind.PARK)
        assert trip.priority == 0 and trip.stops[0].location == "standby-1"

    def test_a_robot_on_a_standby_cell_stays_there(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x7y1"})
        fleet.run(10)
        assert fleet.manager.tasks() == []
        assert nodes_of(fleet) == {"amr-1": "x7y1"}

    def test_robots_take_different_standby_cells(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x4y0", "amr-2": "x5y0"})
        fleet.run_until(lambda: set(nodes_of(fleet).values()) == {"x7y1", "x8y1"}, max_ticks=40)

    def test_a_robot_stays_put_when_no_standby_cell_is_free(self):
        wh = yard(standby=("x7y1",))
        fleet, _ = make_fleet(wh, {"amr-1": "x7y1", "amr-2": "x4y0"})
        fleet.run(15)
        assert nodes_of(fleet) == {"amr-1": "x7y1", "amr-2": "x4y0"}
        assert fleet.manager.tasks() == []

    def test_an_idle_robot_steps_aside_for_one_that_needs_its_dock(self):
        stations = [Station("standby-1", "standby", "x8y1"), Station("dock-1", "dock", "x4y0")]
        wh = Warehouse("dock", ["." * 9, "." * 9], stations=stations)
        fleet, _ = make_fleet(wh, {"amr-1": "x8y1", "amr-2": "x4y0", "amr-3": "x0y0"})
        task = fleet.manager.submit(Task.transport("x1y0", "dock-1"))
        audit = OrderAudit()
        run_audited(fleet, audit, until=lambda: task.state is TaskState.DONE, max_ticks=200)
        assert audit.problems == []
        assert task.robot == "amr-3"
        (trip,) = [t for t in auto_tasks(fleet, TaskKind.PARK) if t.robot == "amr-2"]
        assert trip.state is TaskState.DONE and trip.stops[0].location not in {"standby-1"}
        assert nodes_of(fleet)["amr-2"] != "x4y0"

    def test_idle_robots_in_a_dead_end_step_aside_for_each_other(self):
        grid = ["." * 12, "#" * 5 + "." + "#" * 6]
        zones = [Zone("pocket", (5, 0, 5, 1), no_stop=True)]
        wh = Warehouse("pocket", grid, [Station("dock-1", "dock", "x5y1")], zones=zones)
        fleet, _ = make_fleet(wh, {"amr-1": "x5y1", "amr-2": "x5y0", "amr-3": "x11y0"})
        task = fleet.manager.submit(Task.transport("x10y0", "dock-1"))
        audit = OrderAudit()
        run_audited(fleet, audit, until=lambda: task.state is TaskState.DONE, max_ticks=300)
        assert audit.problems == []
        assert task.robot == "amr-3"
        assert nodes_of(fleet)["amr-3"] == "x5y1"
        moved = {t.robot for t in auto_tasks(fleet, TaskKind.PARK)}
        assert moved == {"amr-1", "amr-2"}

    def test_an_idle_robot_nobody_waits_for_is_left_where_it_is(self):
        stations = [Station("standby-1", "standby", "x8y1"), Station("dock-1", "dock", "x4y0")]
        wh = Warehouse("dock", ["." * 9, "." * 9], stations=stations)
        fleet, _ = make_fleet(wh, {"amr-1": "x8y1", "amr-2": "x4y0"})
        fleet.run(20)
        assert nodes_of(fleet) == {"amr-1": "x8y1", "amr-2": "x4y0"}
        assert fleet.manager.tasks() == []

    def test_parking_can_be_switched_off(self):
        config = settings(fleet={"park_idle": False})
        fleet, _ = make_fleet(yard(), {"amr-1": "x4y0"}, config=config)
        fleet.run(10)
        assert nodes_of(fleet) == {"amr-1": "x4y0"}

    def test_queued_work_goes_before_parking(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x4y0"})
        task = fleet.manager.submit(Task.transport("x4y0", "x5y0"))
        fleet.run_until(lambda: task.state is TaskState.ASSIGNED, max_ticks=5)
        assert auto_tasks(fleet, TaskKind.PARK) == []

    def test_a_robot_goes_back_to_standby_after_its_task(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x7y1"})
        task = fleet.manager.submit(Task.transport("x1y0", "x2y0"))
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
        assert nodes_of(fleet)["amr-1"] not in {"x7y1", "x8y1"}
        fleet.run_until(lambda: nodes_of(fleet)["amr-1"] in {"x7y1", "x8y1"}, max_ticks=40)

    def test_robots_leave_the_chargers_when_they_are_done(self):
        fleet, _ = make_fleet(yard(), {"amr-1": "x0y1"}, robot_options=low())
        fleet.run_until(charging(fleet), max_ticks=10)
        fleet.run_until(lambda: nodes_of(fleet)["amr-1"] in {"x7y1", "x8y1"}, max_ticks=200)
        assert battery(fleet) >= 0.78

    def test_a_parked_robot_no_longer_blocks_a_corridor(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"})
        tasks = [
            fleet.manager.submit(Task.transport("x2y0", "x4y0")),
            fleet.manager.submit(Task.transport("x5y0", "x1y0")),
        ]
        fleet.run_until(lambda: all(t.state is TaskState.DONE for t in tasks), max_ticks=300)
        fleet.run(20)
        assert set(nodes_of(fleet).values()) == {"x0y0", "x6y0"}

    def test_the_demo_map_parks_in_the_depot_pockets(self, demo_wh):
        fleet, _ = make_fleet(demo_wh, {"amr-1": "x0y0", "amr-2": "x4y4"})
        fleet.run_until(
            lambda: all(n.endswith("y14") for n in nodes_of(fleet).values()), max_ticks=80
        )
        assert len(set(nodes_of(fleet).values())) == 2
