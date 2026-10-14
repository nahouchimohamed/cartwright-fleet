"""A robot that was offline is brought up to date as soon as it is back."""

import pytest

from cartwright.events import PickRequested, RobotStateChanged
from cartwright.protocol.enums import Topic
from cartwright.sim import Fault, FaultKind, FaultPlan
from cartwright.tasks import Task, TaskState
from fleet_helpers import OrderAudit, events_of, make_fleet, settings

SLOW_RESEND = settings(fleet={"order_resend_s": 60.0, "park_idle": False})


def outage(start, ticks, serial="amr-1"):
    return Fault(start, serial, FaultKind.OFFLINE, ticks)


def haul():
    return Task.transport("x8y4", "x20y12")


def state_requests(fleet, audit, ticks):
    """Step ``ticks`` times and note when ``stateRequest`` goes out."""
    sent = []
    for _ in range(ticks):
        messages = fleet.step()
        audit(messages)
        for message in messages:
            if message.topic is Topic.INSTANT_ACTIONS and any(
                a["actionType"] == "stateRequest" for a in message.payload["actions"]
            ):
                sent.append(fleet.manager.now_s)
    return sent


def came_back_at(events):
    """When the manager saw each robot return from offline."""
    return [
        e.at_s
        for e in events_of(events, RobotStateChanged)
        if e.old == "offline" and e.new != "offline"
    ]


class TestStateRequest:
    def test_a_robot_that_comes_back_is_asked_for_its_state(self, corridor_wh):
        fleet, events = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, faults=FaultPlan([outage(3, 14)])
        )
        audit = OrderAudit()
        sent = state_requests(fleet, audit, 40)
        assert len(sent) == 1
        assert came_back_at(events) == sent

    def test_a_robot_that_is_only_silent_for_a_moment_is_left_alone(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, faults=FaultPlan([outage(3, 4)]))
        audit = OrderAudit()
        assert state_requests(fleet, audit, 30) == []

    def test_a_robot_is_not_asked_when_it_shows_up_for_the_first_time(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x4y0"})
        audit = OrderAudit()
        assert state_requests(fleet, audit, 20) == []

    def test_every_return_is_followed_by_a_request(self, corridor_wh):
        plan = FaultPlan([outage(3, 14), outage(40, 14)])
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, faults=plan)
        sent = state_requests(fleet, OrderAudit(), 80)
        assert len(sent) == 2 and came_back_at(events) == sent

    def test_each_robot_is_asked_on_its_own(self, corridor_wh):
        fleet, _ = make_fleet(
            corridor_wh,
            {"amr-1": "x0y0", "amr-2": "x6y0"},
            faults=FaultPlan([outage(3, 14, "amr-2")]),
        )
        audit = OrderAudit()
        state_requests(fleet, audit, 40)
        assert audit.instants["amr-1"] == []
        assert audit.instants["amr-2"] == ["stateRequest"]


class TestResendOnReturn:
    @staticmethod
    def delivery_time(demo_wh, plan):
        fleet, _ = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=SLOW_RESEND, faults=plan)
        task = fleet.manager.submit(haul())
        return fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=150)

    def test_an_order_lost_in_an_outage_is_sent_again_the_moment_the_robot_is_back(self, demo_wh):
        baseline = self.delivery_time(demo_wh, FaultPlan())
        with_outage = self.delivery_time(demo_wh, FaultPlan([outage(6, 14)]))
        assert baseline < with_outage <= baseline + 14 + 2, "no 60 s wait for the next resend"

    def test_a_pick_confirmation_lost_in_an_outage_is_sent_again_the_moment_the_robot_is_back(
        self, corridor_wh
    ):
        fleet, events = make_fleet(
            corridor_wh,
            {"amr-1": "x0y0"},
            config=SLOW_RESEND,
            faults=FaultPlan([outage(8, 14)]),
        )
        asked = []
        fleet.manager.bus.subscribe(PickRequested, asked.append)
        task = fleet.manager.submit(Task.pick_assist([("x2y0", "SKU-1", 1)], "x6y0"))
        fleet.run_until(
            lambda: fleet.manager.awaiting_confirmation(task.id) is not None, max_ticks=40
        )
        fleet.run_until(lambda: fleet.ticks >= 9, max_ticks=40)
        assert fleet.manager.confirm(task.id) is True, "the robot is offline, it cannot hear it"
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
        (back,) = came_back_at(events)
        assert fleet.manager.now_s <= back + 12
        assert len(asked) == 1


@pytest.mark.parametrize("length", [11, 20, 45])
def test_a_long_outage_costs_about_as_much_time_as_it_lasts(demo_wh, length):
    baseline = TestResendOnReturn.delivery_time(demo_wh, FaultPlan())
    lost = TestResendOnReturn.delivery_time(demo_wh, FaultPlan([outage(6, length)]))
    assert lost <= baseline + length + 3


def test_a_pause_sent_during_an_outage_is_applied_the_moment_the_robot_is_back(corridor_wh):
    fleet, events = make_fleet(
        corridor_wh,
        {"amr-1": "x0y0"},
        config=SLOW_RESEND,
        faults=FaultPlan([outage(3, 14)]),
    )
    fleet.run(5)
    fleet.manager.pause("amr-1")
    fleet.run_until(lambda: fleet.hub.robot("amr-1").paused, max_ticks=40)
    (back,) = came_back_at(events)
    assert fleet.manager.now_s <= back + 2
