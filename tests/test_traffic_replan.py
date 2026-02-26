import pytest

from cartwright.map import Warehouse
from cartwright.traffic import TrafficController
from traffic_helpers import drive, line, trace


@pytest.fixture
def yard():
    """Two parallel aisles joined at both ends and in the middle."""
    return Warehouse("yard", ["........."] * 2)


def row(y: int, a: int, b: int) -> list[str]:
    step = 1 if b >= a else -1
    return [f"x{i}y{y}" for i in range(a, b + step, step)]


@pytest.fixture
def blocked_aisle(yard):
    """amr-2 drives west along row 1 and finds amr-1 parked in its way."""
    traffic = TrafficController(yard)
    traffic.add_robot("amr-1", "x2y1")
    traffic.add_robot("amr-2", "x6y1")
    traffic.set_route("amr-2", row(1, 6, 0))
    return traffic


def test_a_robot_waits_a_few_steps_before_it_looks_for_a_way_around(blocked_aisle):
    results = drive(blocked_aisle, 6)
    assert [bool(r.rerouted) for r in results] == [False] * 5 + [True]
    assert blocked_aisle.position("amr-2") == "x3y0"


def test_after_that_it_takes_the_other_aisle(blocked_aisle):
    frames, _ = trace(blocked_aisle, 20)
    visited = [frame["amr-2"] for frame in frames]
    assert visited[-1] == "x0y1"
    assert "x2y1" not in visited
    assert any(node.endswith("y0") for node in visited)
    assert all(frame["amr-1"] == "x2y1" for frame in frames)


def test_the_reroute_is_reported_once(blocked_aisle):
    reroutes = [r.rerouted for r in drive(blocked_aisle, 20) if r.rerouted]
    assert reroutes == [("amr-2",)]


def test_the_threshold_is_configurable(yard):
    traffic = TrafficController(yard, replan_after=6)
    traffic.add_robot("amr-1", "x2y1")
    traffic.add_robot("amr-2", "x6y1")
    traffic.set_route("amr-2", row(1, 6, 0))
    results = drive(traffic, 12)
    first = next(i for i, r in enumerate(results, 1) if r.rerouted)
    assert first == 3 + 6


def test_a_corridor_with_no_way_around_keeps_waiting(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("amr-1", "x3y0")
    traffic.add_robot("amr-2", "x0y0")
    traffic.set_route("amr-2", line(0, 6))
    results = drive(traffic, 30)
    assert not any(r.rerouted for r in results)
    assert traffic.position("amr-2") == "x2y0"
    assert traffic.wait_ticks("amr-2") > 20


def test_a_robot_behind_a_moving_one_just_waits(yard):
    traffic = TrafficController(yard)
    traffic.add_robot("amr-1", "x2y1")
    traffic.add_robot("amr-2", "x5y1")
    traffic.set_route("amr-1", row(1, 2, 0))
    traffic.set_route("amr-2", row(1, 5, 0))
    results = drive(traffic, 10)
    assert not any(r.rerouted for r in results)


def test_stops_still_ahead_are_visited_on_the_new_route(yard):
    traffic = TrafficController(yard)
    traffic.add_robot("amr-1", "x2y1")
    traffic.add_robot("amr-2", "x6y1")
    stops = ["x0y1", "x8y0"]
    route = [*row(1, 6, 0), *row(0, 0, 8)]
    traffic.set_route("amr-2", route, waypoints=stops)
    frames, _ = trace(traffic, 40)
    visited = [frame["amr-2"] for frame in frames]
    assert visited.index("x0y1") < visited.index("x8y0")
    assert visited[-1] == "x8y0"
    assert "x2y1" not in visited


def test_a_parked_robot_on_the_goal_cannot_be_avoided(yard):
    traffic = TrafficController(yard)
    traffic.add_robot("amr-1", "x2y1")
    traffic.add_robot("amr-2", "x6y1")
    traffic.set_route("amr-2", row(1, 6, 2))
    results = drive(traffic, 20)
    assert not any(r.rerouted for r in results)
    assert traffic.position("amr-2") == "x3y1"


def test_the_released_base_never_shrinks_when_replanning(blocked_aisle):
    sizes = []
    for _ in range(12):
        drive(blocked_aisle, 1)
        sizes.append(len(blocked_aisle.released("amr-2")))
    assert min(sizes) >= 1
    assert blocked_aisle.position("amr-2") != "x6y1"


def test_the_threshold_must_be_positive(yard):
    with pytest.raises(ValueError, match="replan_after"):
        TrafficController(yard, replan_after=0)
