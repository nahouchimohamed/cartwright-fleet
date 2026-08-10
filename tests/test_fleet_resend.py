"""Messages a robot never received are made up for once its state shows it."""

import pytest

from cartwright.fleet import FleetManager
from cartwright.protocol.enums import Topic
from cartwright.protocol.validate import validate_order
from cartwright.sim import SimFleet
from cartwright.sim.hub import InProcessHub
from cartwright.tasks import Task, TaskState
from fleet_helpers import OrderAudit, settings


class DropHub(InProcessHub):
    """Loses the order messages at the given positions, counted from 0 over the whole run."""

    def __init__(self, lost):
        super().__init__()
        self.lost = set(lost)
        self.orders = 0

    def deliver(self, messages, now_s):
        kept = []
        for message in messages:
            if message.topic is Topic.ORDER:
                position = self.orders
                self.orders += 1
                if position in self.lost:
                    self.dropped += 1
                    continue
            kept.append(message)
        return super().deliver(kept, now_s)


def run_haul(wh, lost, *, resend_s=8.0, max_ticks=120):
    config = settings(fleet={"order_resend_s": resend_s, "park_idle": False})
    fleet = SimFleet(FleetManager(wh, config), DropHub(lost))
    fleet.add_robot("amr-1", "x0y0")
    task = fleet.manager.submit(Task.transport("x2y0", "x6y0"))
    audit = OrderAudit(lossy=bool(lost))
    while task.state is not TaskState.DONE:
        if fleet.ticks >= max_ticks:
            raise TimeoutError(f"not finished after {max_ticks} ticks")
        audit(fleet.step())
    return fleet, audit


def test_the_haul_sends_a_handful_of_orders(corridor_wh):
    fleet, audit = run_haul(corridor_wh, set())
    assert audit.problems == []
    assert fleet.hub.orders == 3


@pytest.mark.parametrize("lost", [{0}, {1}, {2}, {0, 1}, {1, 2}, {0, 2}, {0, 1, 2}])
def test_the_task_finishes_after_losing_messages(corridor_wh, lost):
    fleet, audit = run_haul(corridor_wh, lost)
    assert audit.problems == []
    assert fleet.hub.dropped == len(lost)


@pytest.mark.parametrize("lost", [{0}, {1}, {2}])
def test_without_a_resend_the_robot_waits_for_ever(corridor_wh, lost):
    with pytest.raises(TimeoutError):
        run_haul(corridor_wh, lost, resend_s=10_000, max_ticks=60)


def test_a_lost_first_order_is_sent_again_with_the_update_built_on_it(corridor_wh):
    _, audit = run_haul(corridor_wh, {0})
    messages = audit.sent["amr-1"]
    first, again = [m for m in messages if m.order_update_id == 0]
    assert again.header_id > first.header_id
    assert (again.nodes, again.edges) == (first.nodes, first.edges)
    following = messages[messages.index(again) + 1]
    assert following.order_update_id == 1
    assert validate_order(following, first) == []


def test_updates_missed_by_a_robot_are_made_up_by_one_update(corridor_wh):
    _, audit = run_haul(corridor_wh, {1})
    messages = audit.sent["amr-1"]
    assert [m.order_update_id for m in messages] == [0, 1, 2, 3]
    assert validate_order(messages[3], messages[0]) == []
    assert validate_order(messages[3], messages[1]) != []
