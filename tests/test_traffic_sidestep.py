import pytest

from cartwright.events import DeadlockDetected, DeadlockResolved, DeadlockUnresolved
from cartwright.map import Station, Warehouse
from cartwright.traffic import TrafficController, find_side_step
from traffic_helpers import drive, line, trace


def free_everywhere(node: str) -> bool:
    return True


class TestFindSideStep:
    def test_nearest_free_node_off_every_route(self, corridor_wh):
        path = find_side_step(
            corridor_wh,
            "x4y0",
            usable=lambda node: node != "x5y0",
            avoid=set(line(0, 6)),
        )
        assert path == ["x4y0", "x3y0", "x3y1"]

    def test_nothing_to_find_when_every_neighbour_is_blocked_or_on_a_route(self, corridor_wh):
        path = find_side_step(
            corridor_wh,
            "x5y0",
            usable=lambda node: node != "x4y0",
            avoid=set(line(0, 6)),
        )
        assert path is None

    def test_the_depth_limit_bounds_the_search(self, corridor_wh):
        kwargs = {"usable": free_everywhere, "avoid": set(line(0, 6))}
        assert find_side_step(corridor_wh, "x4y0", max_depth=1, **kwargs) is None
        assert find_side_step(corridor_wh, "x4y0", max_depth=2, **kwargs) == [
            "x4y0",
            "x3y0",
            "x3y1",
        ]

    def test_neighbour_order_makes_the_result_deterministic(self):
        wh = Warehouse("open", ["...", "...", "..."])
        path = find_side_step(wh, "x1y1", usable=free_everywhere, avoid={"x1y1"})
        assert path == ["x1y1", "x2y1"]

    def test_the_start_node_is_never_the_target(self, corridor_wh):
        assert find_side_step(corridor_wh, "x0y0", usable=free_everywhere, avoid=set()) == [
            "x0y0",
            "x1y0",
        ]


@pytest.fixture
def cross_aisle(open_demo_wh):
    """Two robots head-on along row 0 of the demo layout, which has side aisles to step into."""
    traffic = TrafficController(open_demo_wh)
    traffic.add_robot("amr-1", "x2y0", priority=5)
    traffic.add_robot("amr-2", "x10y0", priority=1)
    traffic.set_route("amr-1", line(2, 10))
    traffic.set_route("amr-2", line(10, 2))
    return traffic


def test_the_lowest_priority_robot_is_the_one_that_steps_aside(cross_aisle):
    _, events = trace(cross_aisle, 40)
    resolved = [e for e in events if isinstance(e, DeadlockResolved)]
    assert [(e.victim, e.partner) for e in resolved] == [("amr-2", "amr-1")]
    assert resolved[0].bay.endswith(("y1",))


def test_both_robots_finish_after_the_detour(cross_aisle):
    frames, _ = trace(cross_aisle, 60)
    assert frames[-1] == {"amr-1": "x10y0", "amr-2": "x2y0"}


def test_the_detour_state_is_visible_while_it_lasts(cross_aisle):
    detours = []
    for _ in range(40):
        drive(cross_aisle, 1)
        detours.append(cross_aisle.detour("amr-2"))
    active = [d for d in detours if d is not None]
    assert active
    assert {d.partner for d in active} == {"amr-1"}
    assert {d.goal for d in active} == {"x2y0"}
    assert detours[-1] is None


def test_the_side_step_is_reported_as_a_reroute(cross_aisle):
    rerouted = []
    for _ in range(40):
        rerouted.extend(drive(cross_aisle, 1)[0].rerouted)
    assert rerouted[0] == "amr-2"
    assert rerouted.count("amr-2") == 2


def test_a_deadlock_with_no_free_node_is_reported_unresolved_once():
    ring = TrafficController(Warehouse("ring", ["..", ".."]))
    routes = {
        "r1": ["x0y0", "x1y0"],
        "r2": ["x1y0", "x1y1"],
        "r3": ["x1y1", "x0y1"],
        "r4": ["x0y1", "x0y0"],
    }
    for serial, route in routes.items():
        ring.add_robot(serial, route[0])
    for serial, route in routes.items():
        ring.set_route(serial, route)
    results = [ring.step() for _ in range(5)]
    events = [event for result in results for event in result.events]
    assert [type(e) for e in events] == [DeadlockDetected, DeadlockUnresolved]
    assert events[1].robots == ("r1", "r2", "r3", "r4")
    assert all(ring.remaining(serial) == tuple(route) for serial, route in routes.items())


def t_junction(stations=()):
    wh = Warehouse("t-junction", ["...", "#.#"], stations=stations)
    traffic = TrafficController(wh)
    traffic.add_robot("a", "x0y0")
    traffic.add_robot("b", "x2y0")
    traffic.set_route("a", ["x0y0", "x1y0", "x2y0"])
    traffic.set_route("b", ["x2y0", "x1y0", "x0y0"])
    return traffic


def test_a_free_cell_beside_the_aisle_is_used_as_the_bay():
    _, events = trace(t_junction(), 6)
    resolved = [e for e in events if isinstance(e, DeadlockResolved)]
    assert [(e.victim, e.bay) for e in resolved] == [("a", "x1y1")]


def test_stations_are_never_used_as_bays():
    traffic = t_junction(stations=[Station("standby-1", "standby", "x1y1")])
    _, events = trace(traffic, 6)
    assert [type(e) for e in events] == [DeadlockDetected, DeadlockUnresolved]


def test_side_step_depth_must_be_positive(corridor_wh):
    assert TrafficController(corridor_wh).side_step_depth == 6
    with pytest.raises(ValueError, match="side_step_depth"):
        TrafficController(corridor_wh, side_step_depth=0)


def test_a_new_route_cancels_a_detour(cross_aisle):
    for _ in range(40):
        drive(cross_aisle, 1)
        if cross_aisle.detour("amr-2") is not None:
            break
    assert cross_aisle.detour("amr-2") is not None
    cross_aisle.clear_route("amr-2")
    assert cross_aisle.detour("amr-2") is None


def test_the_victim_resumes_at_once_when_its_partner_disappears(cross_aisle):
    for _ in range(40):
        drive(cross_aisle, 1)
        track = cross_aisle.detour("amr-2")
        if track is not None and cross_aisle.position("amr-2") == track.bay:
            break
    cross_aisle.remove_robot("amr-1")
    result = cross_aisle.step()
    assert "amr-2" in result.rerouted
    assert cross_aisle.remaining("amr-2")[-1] == "x2y0"
