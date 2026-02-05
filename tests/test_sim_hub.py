import pytest

from cartwright.fleet import OrderBuilder
from cartwright.fleet.outbound import Outbound
from cartwright.protocol.enums import Topic
from cartwright.sim import InProcessHub, SimRobot


@pytest.fixture
def hub(corridor_wh):
    hub = InProcessHub()
    hub.add(SimRobot("amr-2", corridor_wh, "x6y0"))
    hub.add(SimRobot("amr-1", corridor_wh, "x0y0"))
    return hub


def order_for(wh, serial, route, released):
    order = OrderBuilder(wh).new_order(serial, f"ord-{serial}", route, released, {}, 0.0)
    return Outbound(serial, Topic.ORDER, order.to_wire())


def test_robots_are_listed_in_serial_order(hub):
    assert [r.serial for r in hub.robots] == ["amr-1", "amr-2"]
    assert hub.robot("amr-2").node == "x6y0"


def test_a_serial_can_only_connect_once(hub, corridor_wh):
    with pytest.raises(ValueError, match="already connected"):
        hub.add(SimRobot("amr-1", corridor_wh, "x1y0"))


def test_step_gathers_messages_from_every_robot_in_serial_order(hub):
    uplinks = hub.step(1.0)
    assert [(u.serial, u.topic) for u in uplinks] == [
        ("amr-1", Topic.CONNECTION),
        ("amr-1", Topic.STATE),
        ("amr-2", Topic.CONNECTION),
        ("amr-2", Topic.STATE),
    ]
    assert [(u.serial, u.topic) for u in hub.step(2.0)] == [
        ("amr-1", Topic.STATE),
        ("amr-2", Topic.STATE),
    ]


def test_messages_reach_only_their_robot(hub, corridor_wh):
    route = ["x0y0", "x1y0", "x2y0"]
    assert hub.deliver([order_for(corridor_wh, "amr-1", route, 2)], 0.0) == 1
    hub.step(1.0)
    hub.step(2.0)
    assert hub.robot("amr-1").node == "x2y0"
    assert hub.robot("amr-2").node == "x6y0"


def test_messages_for_unknown_robots_are_dropped_and_counted(hub, corridor_wh):
    ghost = order_for(corridor_wh, "amr-9", ["x0y0", "x1y0"], 1)
    assert hub.deliver([ghost], 0.0) == 0
    assert hub.dropped == 1


def test_a_run_is_reproducible(corridor_wh):
    def run_once():
        hub = InProcessHub()
        hub.add(SimRobot("amr-1", corridor_wh, "x0y0"))
        hub.deliver([order_for(corridor_wh, "amr-1", ["x0y0", "x1y0", "x2y0", "x3y0"], 3)], 0.0)
        return [u.payload for t in range(1, 6) for u in hub.step(float(t))]

    assert run_once() == run_once()
