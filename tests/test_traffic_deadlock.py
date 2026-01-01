import itertools

import pytest

from cartwright.events import DeadlockDetected
from cartwright.map import Warehouse
from cartwright.traffic import TrafficController
from cartwright.traffic.deadlock import find_cycles
from traffic_helpers import drive, line

RING_ROUTES = {
    "r1": ["x0y0", "x1y0"],
    "r2": ["x1y0", "x1y1"],
    "r3": ["x1y1", "x0y1"],
    "r4": ["x0y1", "x0y0"],
}


@pytest.mark.parametrize(
    ("waits", "expected"),
    [
        ({}, []),
        ({"a": "b", "b": "c"}, []),
        ({"a": "b", "b": "a"}, [("a", "b")]),
        ({"c": "a", "a": "b", "b": "c"}, [("a", "b", "c")]),
        ({"z": "y", "y": "x", "x": "z"}, [("x", "z", "y")]),
        ({"t": "a", "a": "b", "b": "a"}, [("a", "b")]),
        ({"c": "d", "d": "c", "a": "b", "b": "a"}, [("a", "b"), ("c", "d")]),
        ({"a": "b", "b": "c", "c": "b", "d": "c"}, [("b", "c")]),
        ({"a": "a"}, [("a",)]),
    ],
)
def test_find_cycles(waits, expected):
    assert find_cycles(waits) == expected


def test_find_cycles_does_not_depend_on_insertion_order():
    edges = [("a", "b"), ("b", "c"), ("c", "a"), ("x", "y"), ("y", "x"), ("t", "a")]
    expected = find_cycles(dict(edges))
    assert expected == [("a", "b", "c"), ("x", "y")]
    for permutation in itertools.islice(itertools.permutations(edges), 0, 720, 37):
        assert find_cycles(dict(permutation)) == expected


def detections(events):
    return [event for event in events if isinstance(event, DeadlockDetected)]


@pytest.fixture
def head_on(corridor_wh):
    # A search depth of one cannot reach the passing bay, so the deadlock stays in place.
    traffic = TrafficController(corridor_wh, side_step_depth=1)
    traffic.add_robot("a", "x0y0")
    traffic.add_robot("b", "x6y0")
    traffic.set_route("a", line(0, 6))
    traffic.set_route("b", line(6, 0))
    return traffic


@pytest.fixture
def ring():
    traffic = TrafficController(Warehouse("ring", ["..", ".."]))
    for serial, route in RING_ROUTES.items():
        traffic.add_robot(serial, route[0])
    for serial, route in RING_ROUTES.items():
        traffic.set_route(serial, route)
    return traffic


def test_the_head_on_robots_form_a_cycle(head_on):
    drive(head_on, 12)
    assert head_on.wait_for_graph() == {"a": "b", "b": "a"}
    assert head_on.deadlocks() == [("a", "b")]


def test_no_deadlock_while_the_robots_can_still_move(head_on):
    results = drive(head_on, 3)
    assert all(result.deadlocks == () for result in results)
    assert head_on.deadlocks() == []


def test_the_deadlock_is_reported_once_when_it_forms(head_on):
    results = drive(head_on, 20)
    events = [event for result in results for event in result.events]
    assert [e.robots for e in detections(events)] == [("a", "b")]
    assert results[-1].deadlocks == (("a", "b"),)
    assert results[-1].events == ()


def test_four_robots_chasing_each_other_form_a_single_cycle(ring):
    ring.step()
    assert ring.wait_for_graph() == {"r1": "r2", "r2": "r3", "r3": "r4", "r4": "r1"}
    assert ring.deadlocks() == [("r1", "r2", "r3", "r4")]


def test_the_event_carries_the_step_time(ring):
    result = ring.step(now_s=42.5)
    assert [(e.at_s, e.robots) for e in detections(result.events)] == [
        (42.5, ("r1", "r2", "r3", "r4"))
    ]


def test_a_queue_behind_a_parked_robot_is_not_a_deadlock(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("lead", "x3y0")
    traffic.add_robot("tail", "x0y0")
    traffic.set_route("tail", line(0, 5))
    results = drive(traffic, 10)
    assert traffic.position("tail") == "x2y0"
    assert traffic.wait_for_graph() == {"tail": "lead"}
    assert all(result.deadlocks == () for result in results)


def test_a_cycle_that_dissolves_and_forms_again_is_reported_again(head_on):
    drive(head_on, 12)
    head_on.clear_route("a")
    assert head_on.step().events == ()
    assert head_on.deadlocks() == []
    assert head_on.wait_for_graph() == {"b": "a"}
    head_on.set_route("a", line(4, 6))
    result = head_on.step()
    assert [e.robots for e in detections(result.events)] == [("a", "b")]
