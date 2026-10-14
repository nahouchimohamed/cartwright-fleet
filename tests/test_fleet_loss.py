"""Messages that never arrive must not leave a robot or a task waiting for ever."""

import pytest

from cartwright.events import PickRequested
from cartwright.fleet import FleetManager
from cartwright.protocol.enums import Topic
from cartwright.sim import SimFleet
from cartwright.sim.hub import InProcessHub
from cartwright.tasks import Task, TaskState
from fleet_helpers import settings, yard


class DropActions(InProcessHub):
    """Loses the first ``count`` instant actions of one kind sent to robots."""

    def __init__(self, action_type, count):
        super().__init__()
        self.action_type = action_type
        self.count = count
        self.sent = 0

    def is_wanted(self, message):
        return message.topic is Topic.INSTANT_ACTIONS and any(
            action["actionType"] == self.action_type for action in message.payload["actions"]
        )

    def deliver(self, messages, now_s):
        kept = []
        for message in messages:
            if self.is_wanted(message):
                self.sent += 1
                if self.count > 0:
                    self.count -= 1
                    self.dropped += 1
                    continue
            kept.append(message)
        return super().deliver(kept, now_s)


def pick_run(wh, lost, resend_s=5.0):
    hub = DropActions("confirmPick", lost)
    config = settings(fleet={"order_resend_s": resend_s, "park_idle": False})
    fleet = SimFleet(FleetManager(wh, config), hub)
    fleet.asked = []
    fleet.manager.bus.subscribe(PickRequested, fleet.asked.append)
    fleet.add_robot("amr-1", "x0y0")
    task = fleet.manager.submit(Task.pick_assist([("x2y0", "SKU-1", 1)], "x6y0"))
    fleet.run_until(lambda: fleet.manager.awaiting_confirmation(task.id) is not None, max_ticks=40)
    assert fleet.manager.confirm(task.id) is True
    return fleet, hub, task


def test_a_confirmation_that_arrives_is_sent_once(corridor_wh):
    fleet, hub, task = pick_run(corridor_wh, 0)
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
    assert hub.sent == 1


def test_a_lost_pick_confirmation_is_sent_again(corridor_wh):
    fleet, hub, task = pick_run(corridor_wh, 1)
    fleet.run(3)
    assert fleet.manager.awaiting_confirmation(task.id) is not None
    assert fleet.manager.confirm(task.id) is False, "one is on its way as far as the manager knows"
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
    assert (hub.sent, hub.dropped) == (2, 1)


@pytest.mark.parametrize("lost", [2, 3])
def test_a_confirmation_is_sent_again_until_the_robot_has_it(corridor_wh, lost):
    fleet, hub, task = pick_run(corridor_wh, lost)
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=120)
    assert (hub.sent, hub.dropped) == (lost + 1, lost)


def test_the_picker_is_not_asked_again_when_a_confirmation_is_sent_again(corridor_wh):
    fleet, hub, task = pick_run(corridor_wh, 1)
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
    assert hub.sent == 2 and len(fleet.asked) == 1


def charging_run(action_type, lost):
    hub = DropActions(action_type, lost)
    fleet = SimFleet(FleetManager(yard(), settings()), hub)
    fleet.add_robot("amr-1", "x0y1", battery=0.2)
    return fleet, hub


def amr(fleet):
    return fleet.hub.robot("amr-1")


def held(fleet):
    return fleet.manager.policy.holds("amr-1")


def test_a_charge_order_that_arrives_is_sent_once():
    fleet, hub = charging_run("startCharging", 0)
    fleet.run_until(lambda: amr(fleet).charging, max_ticks=20)
    fleet.run(30)
    assert hub.sent == 1


@pytest.mark.parametrize("lost", [1, 2, 3])
def test_a_lost_charge_order_is_sent_again(lost):
    fleet, hub = charging_run("startCharging", lost)
    fleet.run_until(lambda: amr(fleet).charging, max_ticks=100)
    assert (hub.sent, hub.dropped) == (lost + 1, lost)


def test_a_robot_that_never_heard_the_charge_order_still_ends_up_charged():
    fleet, _ = charging_run("startCharging", 2)
    fleet.run_until(lambda: amr(fleet).charging, max_ticks=100)
    fleet.run_until(lambda: not held(fleet), max_ticks=200)
    assert 0.78 <= amr(fleet).battery < 0.85
    assert not amr(fleet).charging


def test_a_robot_that_took_the_charge_order_but_is_not_charging_is_released(monkeypatch):
    fleet, hub = charging_run("startCharging", 0)
    monkeypatch.setattr(amr(fleet), "_start_charging", lambda: (True, None))
    fleet.run_until(lambda: held(fleet), max_ticks=10)
    fleet.run_until(lambda: not held(fleet), max_ticks=30)
    assert hub.sent == 1, "it answered, there is nothing to send again"


def test_a_lost_stop_order_is_sent_again():
    fleet, hub = charging_run("stopCharging", 1)
    fleet.run_until(lambda: amr(fleet).battery >= 0.8, max_ticks=200)
    fleet.run_until(lambda: not amr(fleet).charging, max_ticks=40)
    assert (hub.sent, hub.dropped) == (2, 1)
    assert amr(fleet).battery < 0.95, "it did not go on until it was full"
    fleet.run_until(lambda: not held(fleet), max_ticks=10)


def pause_run(wh, action_type, lost):
    hub = DropActions(action_type, lost)
    fleet = SimFleet(FleetManager(wh, settings(fleet={"park_idle": False})), hub)
    fleet.add_robot("amr-1", "x0y0")
    fleet.run(3)
    return fleet, hub


def test_a_pause_that_arrives_is_sent_once(corridor_wh):
    fleet, hub = pause_run(corridor_wh, "startPause", 0)
    fleet.manager.pause("amr-1")
    fleet.run(30)
    assert amr(fleet).paused
    assert hub.sent == 1


@pytest.mark.parametrize("lost", [1, 2])
def test_a_lost_pause_is_sent_again(corridor_wh, lost):
    fleet, hub = pause_run(corridor_wh, "startPause", lost)
    fleet.manager.pause("amr-1")
    fleet.run_until(lambda: amr(fleet).paused, max_ticks=60)
    assert (hub.sent, hub.dropped) == (lost + 1, lost)


def test_a_lost_resume_is_sent_again(corridor_wh):
    fleet, hub = pause_run(corridor_wh, "stopPause", 1)
    fleet.manager.pause("amr-1")
    fleet.run(3)
    assert amr(fleet).paused
    fleet.manager.resume("amr-1")
    fleet.run(3)
    assert amr(fleet).paused, "the first stopPause is lost"
    fleet.run_until(lambda: not amr(fleet).paused, max_ticks=60)
    assert (hub.sent, hub.dropped) == (2, 1)


def test_a_robot_that_someone_resumed_by_hand_is_not_paused_again(corridor_wh):
    fleet, hub = pause_run(corridor_wh, "startPause", 0)
    fleet.manager.pause("amr-1")
    fleet.run(3)
    amr(fleet).paused = False
    fleet.run(40)
    assert not amr(fleet).paused
    assert hub.sent == 1
