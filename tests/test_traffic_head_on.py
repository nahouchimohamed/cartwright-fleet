"""Head-on conflict on the one-wide corridor map.

Neither robot can pass the other, so one of them backs into the passing bay off the middle of
the corridor, lets the other through and then carries on.
"""

import pytest

from cartwright.events import DeadlockDetected, DeadlockResolved, DeadlockUnresolved
from cartwright.traffic import TrafficController
from traffic_helpers import line, trace


def make(corridor_wh, *, a_priority=0, b_priority=0):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("a", "x0y0", priority=a_priority)
    traffic.add_robot("b", "x6y0", priority=b_priority)
    traffic.set_route("a", line(0, 6))
    traffic.set_route("b", line(6, 0))
    return traffic


def column(node: str) -> int:
    return int(node[1:].split("y")[0])


@pytest.fixture
def traffic(corridor_wh):
    return make(corridor_wh)


def test_both_robots_reach_their_goals(traffic):
    frames, _ = trace(traffic, 40)
    assert frames[-1] == {"a": "x6y0", "b": "x0y0"}


def test_the_conflict_is_reported_and_resolved_through_the_bay(traffic):
    _, events = trace(traffic, 40)
    assert [type(e) for e in events] == [DeadlockDetected, DeadlockResolved]
    assert events[0].robots == ("a", "b")
    resolved = events[1]
    assert (resolved.victim, resolved.partner, resolved.bay) == ("a", "b", "x3y1")


def test_the_robots_never_occupy_the_same_node(traffic):
    frames, _ = trace(traffic, 40)
    for frame in frames:
        assert frame["a"] != frame["b"]


def test_the_other_robot_is_never_delayed_by_the_detour(traffic):
    frames, _ = trace(traffic, 40)
    columns = [column(frame["b"]) for frame in frames]
    assert columns == sorted(columns, reverse=True)
    assert columns[-1] == 0


def test_the_yielding_robot_leaves_the_bay_only_after_the_other_has_passed(traffic):
    frames, _ = trace(traffic, 40)
    in_bay = [i for i, frame in enumerate(frames) if frame["a"] == "x3y1"]
    assert in_bay, "robot a never used the bay"
    leaving = in_bay[-1] + 1
    assert frames[leaving]["a"] == "x3y0"
    assert column(frames[leaving]["b"]) <= 2


def test_a_victim_without_room_is_skipped_for_the_next_one(corridor_wh):
    # b has the lower priority but is pinned against the east end of the corridor.
    traffic = make(corridor_wh, a_priority=6, b_priority=1)
    frames, events = trace(traffic, 40)
    resolved = [e for e in events if isinstance(e, DeadlockResolved)]
    assert [(e.victim, e.bay) for e in resolved] == [("a", "x3y1")]
    assert not any(isinstance(e, DeadlockUnresolved) for e in events)
    assert frames[-1] == {"a": "x6y0", "b": "x0y0"}


def test_the_robot_that_won_the_middle_steps_aside_when_the_other_is_pinned(corridor_wh):
    # a has the lower priority but is stopped one node from the west end, with no room.
    traffic = make(corridor_wh, a_priority=1, b_priority=5)
    frames, events = trace(traffic, 40)
    resolved = [e for e in events if isinstance(e, DeadlockResolved)]
    assert [(e.victim, e.partner, e.bay) for e in resolved] == [("b", "a", "x3y1")]
    assert frames[-1] == {"a": "x6y0", "b": "x0y0"}
