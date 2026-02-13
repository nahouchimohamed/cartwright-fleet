import pytest

from cartwright.allocation import Capabilities
from cartwright.events import (
    DeadlockDetected,
    DeadlockResolved,
    PickConfirmed,
    PickRequested,
)
from cartwright.fleet import NotAwaitingConfirmation, UnknownTask
from cartwright.map import Warehouse
from cartwright.protocol.enums import Topic
from cartwright.tasks import Requirements, Task, TaskState
from fleet_helpers import OrderAudit, events_of, make_fleet, nodes_of, run_audited

PICKS = [("x2y0", "SKU-1", 2), ("x4y0", "SKU-2", 1)]


def pick_list(**fields):
    return Task.pick_assist(PICKS, "x6y0", **fields)


def waiting(fleet, task):
    return lambda: fleet.manager.awaiting_confirmation(task.id) is not None


def waiting_for(fleet, task, **expected):
    """True once the robot waits at a stop with the given attributes (``location=``, ``sku=``)."""

    def check():
        stop = fleet.manager.awaiting_confirmation(task.id)
        return stop is not None and all(getattr(stop, k) == v for k, v in expected.items())

    return check


def finished(task):
    return lambda: task.state is TaskState.DONE


@pytest.fixture
def lone(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"})
    return fleet, events, fleet.manager.submit(pick_list())


class TestWaiting:
    def test_the_robot_stops_at_the_first_pick_and_waits(self, lone):
        fleet, _, task = lone
        fleet.run_until(waiting(fleet, task), max_ticks=40)
        stop = fleet.manager.awaiting_confirmation(task.id)
        assert (stop.location, stop.sku, stop.qty) == ("x2y0", "SKU-1", 2)
        fleet.run(15)
        assert nodes_of(fleet) == {"amr-1": "x2y0"}
        assert task.state is TaskState.IN_PROGRESS and task.stop_index == 0
        assert fleet.manager.awaiting_confirmation(task.id) is not None

    def test_nothing_is_awaited_before_the_robot_arrives(self, lone):
        fleet, _, task = lone
        fleet.run_until(lambda: task.robot is not None, max_ticks=10)
        assert fleet.manager.awaiting_confirmation(task.id) is None

    def test_the_picker_is_asked_once_per_pick(self, lone):
        fleet, events, task = lone
        fleet.run_until(waiting(fleet, task), max_ticks=40)
        fleet.run(10)
        (request,) = events_of(events, PickRequested)
        assert (request.task_id, request.robot) == (task.id, "amr-1")
        assert (request.location, request.sku, request.qty) == ("x2y0", "SKU-1", 2)

    def test_other_tasks_know_nothing_about_it(self, lone):
        fleet, _, task = lone
        other = fleet.manager.submit(Task.transport("x1y0", "x2y0"))
        fleet.run_until(waiting(fleet, task), max_ticks=40)
        assert fleet.manager.awaiting_confirmation(other.id) is None


class TestConfirm:
    def test_the_robot_continues_to_the_next_pick(self, lone):
        fleet, events, task = lone
        fleet.run_until(waiting(fleet, task), max_ticks=40)
        assert fleet.manager.confirm(task.id) is True
        fleet.run_until(waiting_for(fleet, task, location="x4y0"), max_ticks=20)
        assert task.stop_index == 1
        assert [e.location for e in events_of(events, PickConfirmed)] == ["x2y0"]

    def test_the_whole_pick_list_is_carried_out(self, lone):
        fleet, events, task = lone
        audit = OrderAudit()

        def picker(_):
            if fleet.manager.awaiting_confirmation(task.id) is not None:
                fleet.manager.confirm(task.id)

        run_audited(fleet, audit, until=finished(task), max_ticks=80, observe=picker)
        assert audit.problems == []
        assert [e.location for e in events_of(events, PickRequested)] == ["x2y0", "x4y0"]
        assert [e.location for e in events_of(events, PickConfirmed)] == ["x2y0", "x4y0"]
        assert nodes_of(fleet) == {"amr-1": "x6y0"}

    def test_two_picks_at_one_location_are_confirmed_one_by_one(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(Task.pick_assist([("x2y0", "A", 1), ("x2y0", "B", 3)], "x3y0"))
        fleet.run_until(waiting(fleet, task), max_ticks=40)
        assert fleet.manager.awaiting_confirmation(task.id).sku == "A"
        fleet.manager.confirm(task.id)
        fleet.run_until(waiting_for(fleet, task, sku="B"), max_ticks=10)
        assert task.stop_index == 1
        fleet.manager.confirm(task.id)
        fleet.run_until(finished(task), max_ticks=20)
        assert [e.sku for e in events_of(events, PickRequested)] == ["A", "B"]

    def test_confirming_twice_sends_a_single_instant_action(self, lone):
        fleet, _, task = lone
        fleet.run_until(waiting(fleet, task), max_ticks=40)
        assert fleet.manager.confirm(task.id) is True
        assert fleet.manager.confirm(task.id) is False
        sent = [m for m in fleet.step() if m.topic is Topic.INSTANT_ACTIONS]
        assert len(sent) == 1

    def test_the_instant_action_names_the_pick_it_confirms(self, lone):
        fleet, _, task = lone
        fleet.run_until(waiting(fleet, task), max_ticks=40)
        fleet.manager.confirm(task.id)
        (message,) = [m for m in fleet.step() if m.topic is Topic.INSTANT_ACTIONS]
        assert message.serial == "amr-1"
        (action,) = message.payload["actions"]
        assert action["actionType"] == "confirmPick"
        assert action["blockingType"] == "NONE"
        assert action["actionParameters"] == [{"key": "actionId", "value": "ord-000001-a0"}]
        assert message.payload["manufacturer"] == "cartwright"
        assert message.payload["serialNumber"] == "amr-1"

    def test_header_ids_of_instant_actions_count_up(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(pick_list())
        header_ids = []
        for _ in range(60):
            for message in fleet.step():
                if message.topic is Topic.INSTANT_ACTIONS:
                    header_ids.append(message.payload["headerId"])
            if fleet.manager.awaiting_confirmation(task.id) is not None:
                fleet.manager.confirm(task.id)
            if task.state is TaskState.DONE:
                break
        assert header_ids == [0, 1]

    def test_a_refused_confirmation_can_be_sent_again(self, lone):
        fleet, _, task = lone
        fleet.run_until(waiting(fleet, task), max_ticks=40)
        send = fleet.manager._send_instant
        fleet.manager._send_instant = lambda serial, kind, **_: send(
            serial, kind, actionId="not-a-pick"
        )
        assert fleet.manager.confirm(task.id) is True
        fleet.run(3)
        del fleet.manager._send_instant
        assert fleet.manager.awaiting_confirmation(task.id) is not None
        assert fleet.manager.confirm(task.id) is True
        fleet.run_until(lambda: task.stop_index == 1, max_ticks=10)

    def test_an_unknown_task_cannot_be_confirmed(self, lone):
        fleet, _, _ = lone
        with pytest.raises(UnknownTask):
            fleet.manager.confirm("t-99999")
        with pytest.raises(UnknownTask):
            fleet.manager.awaiting_confirmation("t-99999")

    def test_a_queued_task_cannot_be_confirmed(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {})
        task = fleet.manager.submit(pick_list())
        with pytest.raises(NotAwaitingConfirmation, match="is not waiting for a pick"):
            fleet.manager.confirm(task.id)

    def test_a_robot_on_its_way_cannot_be_confirmed(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(Task.pick_assist([("x6y0", "SKU-1", 1)], "x0y0"))
        fleet.run_until(lambda: task.state is TaskState.IN_PROGRESS, max_ticks=10)
        assert nodes_of(fleet)["amr-1"] != "x6y0"
        with pytest.raises(NotAwaitingConfirmation):
            fleet.manager.confirm(task.id)

    def test_an_assigned_task_cannot_be_confirmed(self, lone):
        fleet, _, task = lone
        fleet.run_until(lambda: task.state is TaskState.ASSIGNED, max_ticks=10)
        with pytest.raises(NotAwaitingConfirmation):
            fleet.manager.confirm(task.id)

    def test_tasks_without_picks_cannot_be_confirmed(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(Task.transport("x2y0", "x3y0"))
        fleet.run_until(lambda: nodes_of(fleet)["amr-1"] == "x2y0", max_ticks=10)
        with pytest.raises(NotAwaitingConfirmation):
            fleet.manager.confirm(task.id)

    def test_a_finished_task_cannot_be_confirmed(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(Task.transport("x1y0", "x2y0"))
        fleet.run_until(finished(task), max_ticks=30)
        with pytest.raises(NotAwaitingConfirmation):
            fleet.manager.confirm(task.id)


class TestWithTraffic:
    def test_a_pick_in_a_spur_survives_a_detour(self):
        spurs = Warehouse("spurs", [".........", "#.#.#.#.#"])
        fleet, events = make_fleet(spurs, {"amr-1": "x1y0", "amr-2": "x7y0"})
        fleet.manager.register_robot("amr-1", Capabilities.of(classes=("amr", "cold")))
        fleet.manager.register_robot("amr-2", Capabilities.of(classes=("amr", "dry")))
        east = fleet.manager.submit(
            Task.transport("x6y0", "x7y1", priority=5, requirements=Requirements(classes=["cold"]))
        )
        west = fleet.manager.submit(
            Task.pick_assist(
                [("x5y1", "SKU-9", 1)],
                "x1y0",
                priority=1,
                requirements=Requirements(classes=["dry"]),
            )
        )
        audit = OrderAudit()
        frames = []

        def picker(_):
            frames.append(nodes_of(fleet))
            if fleet.manager.awaiting_confirmation(west.id) is not None:
                fleet.manager.confirm(west.id)

        run_audited(
            fleet,
            audit,
            until=lambda: east.state is west.state is TaskState.DONE,
            max_ticks=300,
            observe=picker,
        )
        assert audit.problems == []
        assert events_of(events, DeadlockDetected) and events_of(events, DeadlockResolved)
        assert [e.location for e in events_of(events, PickConfirmed)] == ["x5y1"]
        assert all(len(set(frame.values())) == len(frame) for frame in frames)
        assert frames[-1] == {"amr-1": "x7y1", "amr-2": "x1y0"}
