import pytest

from cartwright.map import Station, Warehouse, Zone
from cartwright.traffic import TrafficController
from traffic_helpers import drive, line, trace

NARROW = Zone("narrow", (3, 0, 5, 0), capacity=1)


@pytest.fixture
def corridor():
    return Warehouse("corridor", ["........."], zones=[NARROW])


def inside(frame, wh, zone="narrow"):
    cells = wh.zone_nodes(zone)
    return [serial for serial, node in frame.items() if node in cells]


def test_a_zone_at_capacity_holds_the_next_robot_back(corridor):
    traffic = TrafficController(corridor)
    traffic.add_robot("amr-1", "x2y0")
    traffic.add_robot("amr-2", "x0y0")
    traffic.set_route("amr-1", line(2, 8))
    traffic.set_route("amr-2", line(0, 8))
    frames, events = trace(traffic, 30)
    assert events == []
    assert all(len(inside(frame, corridor)) <= 1 for frame in frames)
    assert frames[-1] == {"amr-1": "x8y0", "amr-2": "x7y0"}
    assert {"amr-1", "amr-2"} == {s for frame in frames for s in inside(frame, corridor)}


def test_the_robot_that_waits_for_a_zone_waits_for_one_inside(corridor):
    traffic = TrafficController(corridor)
    traffic.add_robot("amr-1", "x2y0")
    traffic.add_robot("amr-2", "x0y0")
    traffic.set_route("amr-1", line(2, 8))
    traffic.set_route("amr-2", line(0, 8))
    seen = []
    for _ in range(12):
        drive(traffic, 1)
        if traffic.blocked_by("amr-2") is not None:
            seen.append((traffic.blocked_by("amr-2"), traffic.waiting_for("amr-2")))
    assert ("amr-1", "x3y0") in seen


def test_the_zone_waiter_is_released_once_the_zone_is_empty(corridor):
    traffic = TrafficController(corridor)
    traffic.add_robot("amr-1", "x2y0")
    traffic.add_robot("amr-2", "x1y0")
    traffic.set_route("amr-1", line(2, 6))
    traffic.set_route("amr-2", line(1, 6))
    frames, _ = trace(traffic, 40)
    assert frames[-1] == {"amr-1": "x6y0", "amr-2": "x5y0"}


def test_waiters_enter_in_priority_order():
    grid = ["....."] * 3
    wh = Warehouse("fork", grid, zones=[Zone("z", (2, 0, 3, 2), capacity=1)])
    traffic = TrafficController(wh)
    traffic.add_robot("holder", "x2y1")
    traffic.add_robot("low", "x1y0", priority=1)
    traffic.add_robot("high", "x1y2", priority=8)
    traffic.set_route("holder", ["x2y1", "x3y1", "x4y1"])
    traffic.set_route("low", ["x1y0", "x2y0", "x3y0", "x4y0"])
    traffic.set_route("high", ["x1y2", "x2y2", "x3y2", "x4y2"])
    traffic.step()
    assert traffic.held_end("low") == 0 and traffic.held_end("high") == 0
    assert traffic.blocked_by("low") == "holder" and traffic.blocked_by("high") == "holder"
    traffic.advance("holder", "x4y1")
    traffic.step()
    assert traffic.held_end("high") > 0
    assert traffic.held_end("low") == 0
    assert traffic.blocked_by("low") == "high"


def test_robots_placed_in_a_full_zone_are_accepted():
    wh = Warehouse("zone", ["....."], zones=[Zone("z", (0, 0, 4, 0), capacity=1)])
    traffic = TrafficController(wh)
    traffic.add_robot("amr-1", "x0y0")
    traffic.add_robot("amr-2", "x2y0")
    traffic.add_robot("amr-3", "x4y0")
    assert traffic.locks.occupants("z") == ("amr-1", "amr-2", "amr-3")


def test_a_zone_without_a_capacity_does_not_limit_anything():
    wh = Warehouse("open", ["....."], zones=[Zone("z", (0, 0, 4, 0))])
    traffic = TrafficController(wh)
    assert traffic.locks.zones() == ()


def test_cells_with_a_station_do_not_count_towards_the_capacity():
    wh = Warehouse(
        "bay",
        ["......", "......"],
        stations=[Station("parking", "standby", "x3y0")],
        zones=[Zone("z", (2, 0, 4, 1), capacity=1)],
    )
    traffic = TrafficController(wh)
    traffic.add_robot("parked", "x3y0")
    traffic.add_robot("amr-1", "x0y1")
    traffic.set_route("amr-1", [f"x{i}y1" for i in range(6)])
    assert traffic.locks.occupants("z") == ()
    frames, _ = trace(traffic, 15)
    assert frames[-1]["amr-1"] == "x5y1"
