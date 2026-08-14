"""A robot that keeps losing a contested lock must get it in the end."""

import pytest

from cartwright.map import Warehouse
from cartwright.traffic import TrafficController
from traffic_helpers import drive, line

WIDTH = 61
CROSSING = 40
STREAM = 20
ROW = 3


@pytest.fixture(scope="module")
def crossing_wh():
    """A long row with one side street, so the two flows meet on a single node."""
    rows = []
    for y in range(7):
        if y == ROW:
            rows.append("." * WIDTH)
        else:
            rows.append("#" * CROSSING + "." + "#" * (WIDTH - CROSSING - 1))
    return Warehouse("crossing", rows)


def on_row(first, last):
    return [f"x{x}y{ROW}" for x in range(first, last + 1)]


def run_stream(wh, aging_ticks):
    """Twenty priority 5 robots, two nodes apart, drive east through the crossing.

    A priority 0 robot drives south through the same node. Returns the tick at which it got
    there and the tick at which the last of the stream did.
    """
    traffic = TrafficController(wh, aging_ticks=aging_ticks)
    traffic.add_robot("low", f"x{CROSSING}y0", priority=0)
    traffic.set_route("low", [f"x{CROSSING}y{y}" for y in range(7)])
    for i in range(STREAM):
        # every robot has its own destination, in the order they queue up at the east end
        serial = f"h{i:02d}"
        traffic.add_robot(serial, f"x{2 * i}y{ROW}", priority=5)
        traffic.set_route(serial, on_row(2 * i, WIDTH - (STREAM - i)))
    crossed = {}
    for tick in range(1, 400):
        drive(traffic, 1)
        for serial in traffic.robots():
            if traffic.position(serial) == f"x{CROSSING}y{ROW}":
                crossed.setdefault(serial, tick)
        if len(crossed) == STREAM + 1:
            break
    last_of_stream = max(tick for serial, tick in crossed.items() if serial != "low")
    return crossed["low"], last_of_stream


def test_without_aging_the_stream_goes_first(crossing_wh):
    low, last_of_stream = run_stream(crossing_wh, aging_ticks=10_000)
    assert low > last_of_stream


def test_aging_lets_the_low_priority_robot_in_before_the_stream_ends(crossing_wh):
    low, last_of_stream = run_stream(crossing_wh, aging_ticks=5)
    assert low < last_of_stream


def test_a_long_aging_period_leaves_the_order_alone(crossing_wh):
    """Forty ticks of waiting are two periods here, which is not enough to pass priority 5."""
    low, last_of_stream = run_stream(crossing_wh, aging_ticks=20)
    assert low > last_of_stream


def test_the_stream_still_gets_through_when_the_low_priority_robot_cuts_in(crossing_wh):
    _, last_of_stream = run_stream(crossing_wh, aging_ticks=5)
    assert last_of_stream < 100


def waiting_for_the_same_node(corridor_wh, aging_ticks):
    """Both robots wait next to x3, which a third robot sits on.

    ``low`` has been waiting for thirty ticks, ``high`` has just arrived.
    """
    traffic = TrafficController(corridor_wh, aging_ticks=aging_ticks)
    traffic.add_robot("blocker", "x3y0")
    traffic.add_robot("low", "x2y0", priority=1)
    traffic.set_route("low", line(2, 4))
    for _ in range(30):
        traffic.step()
    traffic.add_robot("high", "x4y0", priority=6)
    traffic.set_route("high", line(4, 2))
    traffic.step()
    assert traffic.blocked_by("low") == traffic.blocked_by("high") == "blocker"
    return traffic


def test_the_robot_that_waited_longest_wins_the_node_once_it_has_aged_enough(corridor_wh):
    traffic = waiting_for_the_same_node(corridor_wh, aging_ticks=5)
    assert traffic.priority("low") == 7
    assert traffic.priority("high") == 6
    traffic.remove_robot("blocker")
    traffic.step()
    assert traffic.released("low") == ("x2y0", "x3y0")
    assert traffic.blocked_by("high") == "low"


def test_without_aging_the_higher_base_priority_wins_the_node(corridor_wh):
    traffic = waiting_for_the_same_node(corridor_wh, aging_ticks=10_000)
    assert traffic.priority("low") == 1
    traffic.remove_robot("blocker")
    traffic.step()
    assert traffic.released("high") == ("x4y0", "x3y0")
    assert traffic.blocked_by("low") == "high"
