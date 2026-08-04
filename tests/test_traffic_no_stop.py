import pytest

from cartwright.events import DeadlockDetected
from cartwright.map import Warehouse, Zone
from cartwright.traffic import TrafficController
from traffic_helpers import drive, line, trace

GRID = ["..........", "#.########"]
"""A corridor with one parking pocket under x1: the mouth is x1y0, the pocket x1y1."""

WEST = ["x6y0", "x5y0", "x4y0", "x3y0", "x2y0", "x1y0", "x1y1"]
OUT = ["x1y1", "x1y0", "x0y0"]


@pytest.fixture
def pocket():
    return Warehouse("pocket", GRID, zones=[Zone("pocket", (1, 0, 1, 1), no_stop=True)])


def occupied_pocket(wh):
    traffic = TrafficController(wh)
    traffic.add_robot("parked", "x1y1")
    traffic.add_robot("arriving", "x6y0")
    traffic.set_route("arriving", WEST)
    return traffic


def test_a_robot_does_not_take_the_mouth_while_the_pocket_is_taken(pocket):
    traffic = occupied_pocket(pocket)
    drive(traffic, 10)
    assert traffic.position("arriving") == "x2y0"
    assert traffic.holder("x1y0") is None
    assert traffic.blocked_by("arriving") == "parked"


def test_the_waiting_robot_reports_the_node_it_is_blocked_on(pocket):
    traffic = occupied_pocket(pocket)
    drive(traffic, 10)
    assert traffic.waiting_for("arriving") == "x1y1"
    assert traffic.wait_ticks("arriving") > 0


def test_the_robot_in_the_pocket_can_leave_while_another_waits(pocket):
    traffic = occupied_pocket(pocket)
    drive(traffic, 10)
    traffic.set_route("parked", OUT)
    frames, events = trace(traffic, 12)
    assert not any(isinstance(e, DeadlockDetected) for e in events)
    assert frames[-1] == {"parked": "x0y0", "arriving": "x1y1"}


def test_without_the_zone_the_arriving_robot_blocks_the_way_out():
    wh = Warehouse("pocket", GRID)
    traffic = occupied_pocket(wh)
    drive(traffic, 10)
    assert traffic.position("arriving") == "x1y0"
    traffic.set_route("parked", OUT)
    _, events = trace(traffic, 3)
    assert any(isinstance(e, DeadlockDetected) for e in events)


def test_a_zone_is_claimed_whole_even_beyond_the_lookahead():
    wh = Warehouse("lane", ["........."], zones=[Zone("lane", (2, 0, 7, 0), no_stop=True)])
    traffic = TrafficController(wh, lookahead=2)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 8))
    traffic.step()
    assert traffic.held_end("amr-1") == 7
    assert all(traffic.holder(f"x{i}y0") == "amr-1" for i in range(8))


def test_a_robot_that_cannot_claim_the_whole_zone_takes_none_of_it():
    wh = Warehouse("lane", ["........."], zones=[Zone("lane", (2, 0, 6, 0), no_stop=True)])
    traffic = TrafficController(wh)
    traffic.add_robot("amr-1", "x0y0")
    traffic.add_robot("blocker", "x6y0")
    traffic.set_route("amr-1", line(0, 8))
    traffic.step()
    assert traffic.held_end("amr-1") == 1
    assert [traffic.holder(f"x{i}y0") for i in range(2, 6)] == [None] * 4
    assert traffic.blocked_by("amr-1") == "blocker"


def test_only_the_stretch_inside_the_zone_is_claimed_together():
    wh = Warehouse("lane", ["........."], zones=[Zone("lane", (3, 0, 5, 0), no_stop=True)])
    traffic = TrafficController(wh, lookahead=8)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 8))
    traffic.step()
    assert traffic.held_end("amr-1") == 8


def test_a_robot_already_inside_keeps_going_through_the_zone():
    wh = Warehouse("lane", ["........."], zones=[Zone("lane", (2, 0, 5, 0), no_stop=True)])
    traffic = TrafficController(wh)
    traffic.add_robot("amr-1", "x3y0")
    traffic.set_route("amr-1", line(3, 8))
    frames, _ = trace(traffic, 8)
    assert frames[-1] == {"amr-1": "x8y0"}
