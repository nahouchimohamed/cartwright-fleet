"""Messages that never arrive must not leave a robot or a task waiting for ever."""

import pytest

from cartwright.events import PickRequested
from cartwright.fleet import FleetManager
from cartwright.protocol.enums import Topic
from cartwright.sim import SimFleet
from cartwright.sim.hub import InProcessHub
from cartwright.tasks import Task, TaskState
from fleet_helpers import settings


def is_confirmation(message):
    return message.topic is Topic.INSTANT_ACTIONS and any(
        action["actionType"] == "confirmPick" for action in message.payload["actions"]
    )


class DropConfirmations(InProcessHub):
    """Loses the first ``count`` pick confirmations sent to robots."""

    def __init__(self, count):
        super().__init__()
        self.count = count
        self.sent = 0

    def deliver(self, messages, now_s):
        kept = []
        for message in messages:
            if is_confirmation(message):
                self.sent += 1
                if self.count > 0:
                    self.count -= 1
                    self.dropped += 1
                    continue
            kept.append(message)
        return super().deliver(kept, now_s)


def pick_run(wh, lost, resend_s=5.0):
    hub = DropConfirmations(lost)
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
