"""Head-on conflict on the one-wide corridor map.

Releasing nodes through locks keeps the robots apart but cannot make either of them give way:
they meet nose to nose and wait on each other.
"""

import pytest

from cartwright.traffic import TrafficController
from traffic_helpers import drive, line


@pytest.fixture
def traffic(corridor_wh):
    controller = TrafficController(corridor_wh)
    controller.add_robot("a", "x0y0")
    controller.add_robot("b", "x6y0")
    controller.set_route("a", line(0, 6))
    controller.set_route("b", line(6, 0))
    return controller


def test_robots_meet_in_the_middle_and_stop(traffic):
    drive(traffic, 12)
    assert traffic.position("a") == "x4y0"
    assert traffic.position("b") == "x5y0"


def test_each_robot_waits_on_the_other(traffic):
    drive(traffic, 12)
    assert traffic.blocked_by("a") == "b"
    assert traffic.blocked_by("b") == "a"
    assert traffic.released("a") == ("x4y0",)
    assert traffic.released("b") == ("x5y0",)


def test_waiting_time_keeps_growing(traffic):
    drive(traffic, 12)
    before = (traffic.wait_ticks("a"), traffic.wait_ticks("b"))
    drive(traffic, 5)
    assert (traffic.wait_ticks("a"), traffic.wait_ticks("b")) == (before[0] + 5, before[1] + 5)


def test_the_robots_never_share_a_node_on_the_way(traffic):
    for _ in range(12):
        drive(traffic, 1)
        assert traffic.position("a") != traffic.position("b")
        a_col = int(traffic.position("a")[1:].split("y")[0])
        b_col = int(traffic.position("b")[1:].split("y")[0])
        assert a_col < b_col


def test_the_blocked_robot_is_released_as_far_as_the_other_allows(traffic):
    traffic.step()
    assert traffic.released("a") == tuple(line(0, 4))
    assert traffic.released("b") == ("x6y0", "x5y0")
