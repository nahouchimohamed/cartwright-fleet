"""A robot that keeps waiting for a lock gains priority."""

import pytest

from cartwright.traffic import TrafficController
from traffic_helpers import line


def held_up(corridor_wh, **options):
    """amr-1 waits behind amr-2, which sits on the way and has nothing to do."""
    traffic = TrafficController(corridor_wh, **options)
    traffic.add_robot("amr-1", "x0y0", priority=1)
    traffic.add_robot("amr-2", "x2y0", priority=4)
    traffic.set_route("amr-1", line(0, 5))
    traffic.step()
    traffic.advance("amr-1", "x1y0")  # the end of what it may drive
    return traffic


def test_a_robot_that_is_not_waiting_keeps_its_priority(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("amr-1", "x0y0", priority=3)
    traffic.set_route("amr-1", line(0, 2))
    traffic.step()
    assert traffic.priority("amr-1") == 3


def test_every_aging_period_adds_one_to_the_priority(corridor_wh):
    traffic = held_up(corridor_wh, aging_ticks=10)
    for _ in range(35):
        traffic.step()
    assert traffic.wait_ticks("amr-1") == 35
    assert traffic.priority("amr-1") == 1 + 3


def test_priority_stops_rising_at_nine(corridor_wh):
    traffic = held_up(corridor_wh, aging_ticks=2)
    for _ in range(60):
        traffic.step()
    assert traffic.priority("amr-1") == 9


def test_the_default_period_is_fifty_ticks(corridor_wh):
    traffic = held_up(corridor_wh)
    for _ in range(49):
        traffic.step()
    assert traffic.priority("amr-1") == 1
    traffic.step()
    assert traffic.priority("amr-1") == 2


def test_the_priority_falls_back_once_the_robot_moves(corridor_wh):
    traffic = held_up(corridor_wh, aging_ticks=5)
    for _ in range(20):
        traffic.step()
    assert traffic.priority("amr-1") > 1
    traffic.remove_robot("amr-2")
    traffic.step()
    traffic.step()
    assert traffic.wait_ticks("amr-1") == 0
    assert traffic.priority("amr-1") == 1


@pytest.mark.parametrize("ticks", [0, -3])
def test_the_aging_period_must_be_positive(corridor_wh, ticks):
    with pytest.raises(ValueError, match="aging_ticks"):
        TrafficController(corridor_wh, aging_ticks=ticks)
