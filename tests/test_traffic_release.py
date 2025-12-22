import pytest

from cartwright.traffic import TrafficController, TrafficError


def line(a: int, b: int) -> list[str]:
    """Corridor nodes from column ``a`` to column ``b`` on row 0."""
    step = 1 if b >= a else -1
    return [f"x{i}y0" for i in range(a, b + step, step)]


@pytest.fixture
def traffic(corridor_wh):
    return TrafficController(corridor_wh)


def test_a_robot_locks_its_start_node(traffic):
    traffic.add_robot("a", "x0y0")
    assert traffic.holder("x0y0") == "a"
    assert traffic.released("a") == ("x0y0",)


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        (lambda t: t.add_robot("a", "x0y0"), "a is already tracked"),
        (lambda t: t.add_robot("b", "x9y9"), "unknown node 'x9y9'"),
        (lambda t: t.add_robot("b", "x0y0"), "x0y0 is held by a"),
    ],
)
def test_add_robot_rejects_bad_registrations(traffic, setup, message):
    traffic.add_robot("a", "x0y0")
    with pytest.raises(TrafficError, match=message):
        setup(traffic)


def test_release_stops_at_the_lookahead(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    result = traffic.step()
    assert traffic.released("a") == tuple(line(0, 4))
    assert result.changed == ("a",)
    assert traffic.blocked_by("a") is None


def test_lookahead_is_configurable(corridor_wh):
    traffic = TrafficController(corridor_wh, lookahead=2)
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    traffic.step()
    assert traffic.released("a") == tuple(line(0, 2))
    with pytest.raises(ValueError, match="lookahead"):
        TrafficController(corridor_wh, lookahead=0)


def test_a_short_route_is_released_in_full(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 2))
    traffic.step()
    assert traffic.released("a") == tuple(line(0, 2))


def test_a_step_without_progress_reports_no_change(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    traffic.step()
    assert traffic.step().changed == ()


def test_the_base_slides_forward_as_the_robot_advances(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    traffic.step()
    traffic.advance("a", "x1y0")
    assert traffic.holder("x0y0") is None
    assert traffic.step().changed == ("a",)
    assert traffic.released("a") == tuple(line(1, 5))
    traffic.advance("a", "x2y0")
    traffic.step()
    assert traffic.released("a") == tuple(line(2, 6))
    assert traffic.position("a") == "x2y0"


def test_advancing_several_nodes_at_once_unlocks_all_passed(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    traffic.step()
    traffic.advance("a", "x3y0")
    assert [traffic.holder(f"x{i}y0") for i in range(5)] == [None, None, None, "a", "a"]


def test_advance_to_the_current_node_changes_nothing(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 3))
    traffic.step()
    traffic.advance("a", "x0y0")
    assert traffic.released("a") == tuple(line(0, 3))


def test_advance_rejects_nodes_off_the_route_or_beyond_the_base(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    traffic.step()
    with pytest.raises(TrafficError, match="not on its route"):
        traffic.advance("a", "x3y1")
    with pytest.raises(TrafficError, match="beyond its released nodes"):
        traffic.advance("a", "x6y0")
    assert traffic.position("a") == "x0y0"


def test_a_follower_is_held_back_by_the_robot_ahead(traffic):
    traffic.add_robot("lead", "x2y0")
    traffic.add_robot("tail", "x0y0")
    traffic.set_route("lead", line(2, 6))
    traffic.set_route("tail", line(0, 6))
    traffic.step()
    assert traffic.released("lead") == tuple(line(2, 6))
    assert traffic.released("tail") == ("x0y0", "x1y0")
    assert traffic.blocked_by("tail") == "lead"
    traffic.advance("lead", "x4y0")
    traffic.step()
    assert traffic.released("tail") == tuple(line(0, 3))
    assert traffic.blocked_by("tail") == "lead"


def test_a_robot_reports_who_blocks_it(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.add_robot("b", "x6y0")
    traffic.set_route("a", line(0, 6))
    traffic.set_route("b", line(6, 0))
    traffic.step()
    assert traffic.released("a") == tuple(line(0, 4))
    assert traffic.released("b") == ("x6y0", "x5y0")
    assert traffic.blocked_by("b") == "a"
    assert traffic.blocked_by("a") is None


def test_set_route_keeps_the_shared_prefix_and_frees_the_rest(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    traffic.step()
    traffic.set_route("a", [*line(0, 3), "x3y1"])
    assert traffic.released("a") == tuple(line(0, 3))
    assert traffic.holder("x4y0") is None
    traffic.step()
    assert traffic.released("a") == (*line(0, 3), "x3y1")


def test_set_route_must_start_at_the_robot_and_follow_edges(traffic):
    traffic.add_robot("a", "x1y0")
    with pytest.raises(TrafficError, match="must start at its node x1y0"):
        traffic.set_route("a", line(0, 3))
    with pytest.raises(TrafficError, match="no edge from x1y0 to x3y0"):
        traffic.set_route("a", ["x1y0", "x3y0"])
    with pytest.raises(TrafficError, match="must start"):
        traffic.set_route("a", [])


def test_set_route_can_change_the_priority(traffic):
    traffic.add_robot("a", "x0y0", priority=2)
    traffic.set_route("a", line(0, 2))
    traffic.set_route("a", line(0, 3), priority=7)
    assert traffic.step().changed == ("a",)


def test_routes_cannot_run_against_one_way_lanes(demo_wh):
    traffic = TrafficController(demo_wh)
    traffic.add_robot("a", "x24y1")
    with pytest.raises(TrafficError, match="no edge from x24y1 to x24y0"):
        traffic.set_route("a", ["x24y1", "x24y0"])
    traffic.set_route("a", ["x24y1", "x24y2"])


def test_clear_route_drops_the_locks_ahead(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    traffic.step()
    traffic.clear_route("a")
    assert traffic.released("a") == ("x0y0",)
    assert len(traffic.locks) == 1


def test_remove_robot_frees_its_locks(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 6))
    traffic.step()
    traffic.remove_robot("a")
    assert len(traffic.locks) == 0
    assert not traffic.has_robot("a")
    with pytest.raises(TrafficError, match="unknown robot a"):
        traffic.position("a")


def test_remaining_route_starts_at_the_robot(traffic):
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 4))
    traffic.step()
    traffic.advance("a", "x2y0")
    assert traffic.remaining("a") == tuple(line(2, 4))
    assert traffic.robots() == ["a"]
