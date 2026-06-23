"""Robots crossing the junction of the row 4 and column 8 aisles of the demo layout."""

from itertools import combinations

import pytest

from cartwright.events import DeadlockDetected, DeadlockResolved, DeadlockUnresolved
from cartwright.routing import astar
from cartwright.traffic import TrafficController
from traffic_helpers import trace


@pytest.fixture
def demo_wh(open_demo_wh):
    """These scenarios send robots at each other, so the aisles are two-way."""
    return open_demo_wh


def build(demo_wh, jobs, priorities=None):
    traffic = TrafficController(demo_wh)
    for serial, (start, _) in jobs.items():
        traffic.add_robot(serial, start, priority=(priorities or {}).get(serial, 0))
    for serial, (start, goal) in jobs.items():
        traffic.set_route(serial, astar(demo_wh, start, goal))
    return traffic


def assert_no_collisions(frames):
    for frame in frames:
        assert len(set(frame.values())) == len(frame)
    for before, after in zip(frames, frames[1:], strict=False):
        for a, b in combinations(before, 2):
            assert not (before[a] == after[b] and before[b] == after[a]), f"{a} and {b} swapped"


def finished_at(frames, goals):
    for index, frame in enumerate(frames):
        if frame == goals:
            return index + 1
    return None


THREE_WAY = {
    "amr-1": ("x4y4", "x12y4"),
    "amr-2": ("x8y0", "x8y8"),
    "amr-3": ("x8y8", "x8y0"),
}


def test_three_robots_cross_the_junction_without_colliding(demo_wh):
    traffic = build(demo_wh, THREE_WAY)
    frames, events = trace(traffic, 40)
    goals = {serial: goal for serial, (_, goal) in THREE_WAY.items()}
    assert finished_at(frames, goals) is not None
    assert_no_collisions(frames)


def test_the_head_on_pair_in_the_aisle_is_resolved_in_the_cross_aisle(demo_wh):
    traffic = build(demo_wh, THREE_WAY)
    _, events = trace(traffic, 40)
    assert [type(e) for e in events] == [DeadlockDetected, DeadlockResolved]
    assert events[0].robots == ("amr-2", "amr-3")
    assert (events[1].victim, events[1].partner, events[1].bay) == ("amr-2", "amr-3", "x9y4")


def test_the_crossing_finishes_quickly(demo_wh):
    traffic = build(demo_wh, THREE_WAY)
    frames, _ = trace(traffic, 40)
    goals = {serial: goal for serial, (_, goal) in THREE_WAY.items()}
    assert finished_at(frames, goals) <= 16


def test_every_lock_is_released_once_the_robots_have_parked(demo_wh):
    traffic = build(demo_wh, THREE_WAY)
    frames, _ = trace(traffic, 40)
    assert len(traffic.locks) == 3
    assert set(traffic.locks.snapshot()) == set(frames[-1].values())


def test_perpendicular_traffic_takes_turns_by_priority(demo_wh):
    jobs = {"amr-1": ("x4y4", "x12y4"), "amr-2": ("x8y0", "x8y8")}
    traffic = build(demo_wh, jobs, priorities={"amr-1": 2, "amr-2": 7})
    frames, events = trace(traffic, 30)
    assert events == []
    assert_no_collisions(frames)
    first_at_junction = {
        serial: next(i for i, f in enumerate(frames) if f[serial] == "x8y4") for serial in jobs
    }
    assert first_at_junction["amr-2"] < first_at_junction["amr-1"]
    assert frames[-1] == {"amr-1": "x12y4", "amr-2": "x8y8"}


def test_the_lower_priority_robot_waits_for_the_crossing(demo_wh):
    jobs = {"amr-1": ("x4y4", "x12y4"), "amr-2": ("x8y0", "x8y8")}
    traffic = build(demo_wh, jobs, priorities={"amr-1": 2, "amr-2": 7})
    longest_wait = 0
    for _ in range(30):
        trace(traffic, 1)
        longest_wait = max(longest_wait, traffic.wait_ticks("amr-1"))
    assert longest_wait >= 1


def test_no_unresolved_deadlocks_with_six_robots_on_the_cross_aisles(demo_wh):
    jobs = {
        "amr-1": ("x2y4", "x14y4"),
        "amr-2": ("x14y8", "x2y8"),
        "amr-3": ("x8y0", "x8y8"),
        "amr-4": ("x12y0", "x12y8"),
        "amr-5": ("x4y8", "x4y0"),
        "amr-6": ("x16y4", "x6y4"),
    }
    traffic = build(demo_wh, jobs)
    frames, events = trace(traffic, 120)
    goals = {serial: goal for serial, (_, goal) in jobs.items()}
    assert not any(isinstance(e, DeadlockUnresolved) for e in events)
    assert [e.victim for e in events if isinstance(e, DeadlockResolved)] == ["amr-6"]
    assert_no_collisions(frames)
    assert finished_at(frames, goals) <= 30
