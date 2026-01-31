from cartwright.map import Warehouse
from cartwright.routing import astar, route_through


def test_single_stop_matches_astar(demo_wh):
    itinerary = route_through(demo_wh, "x0y0", ["x4y4"])
    assert list(itinerary.nodes) == astar(demo_wh, "x0y0", "x4y4")
    assert itinerary.stop_indices == (len(itinerary.nodes) - 1,)
    assert itinerary.moves == 8


def test_legs_are_joined_without_repeating_the_stop_node(corridor_wh):
    itinerary = route_through(corridor_wh, "x0y0", ["x3y0", "x6y0"])
    assert itinerary.nodes == tuple(f"x{i}y0" for i in range(7))
    assert itinerary.stop_indices == (3, 6)


def test_going_back_revisits_nodes(corridor_wh):
    itinerary = route_through(corridor_wh, "x2y0", ["x5y0", "x1y0"])
    assert itinerary.nodes == ("x2y0", "x3y0", "x4y0", "x5y0", "x4y0", "x3y0", "x2y0", "x1y0")
    assert itinerary.stop_indices == (3, 7)


def test_a_stop_on_the_start_node_has_index_zero(corridor_wh):
    itinerary = route_through(corridor_wh, "x2y0", ["x2y0", "x4y0"])
    assert itinerary.stop_indices == (0, 2)
    assert itinerary.nodes == ("x2y0", "x3y0", "x4y0")


def test_stops_on_the_same_node_share_an_index(corridor_wh):
    itinerary = route_through(corridor_wh, "x0y0", ["x3y0", "x3y0", "x5y0"])
    assert itinerary.stop_indices == (3, 3, 5)


def test_no_stops_gives_the_start_only(corridor_wh):
    itinerary = route_through(corridor_wh, "x1y0", [])
    assert itinerary.nodes == ("x1y0",)
    assert itinerary.stop_indices == ()
    assert itinerary.moves == 0


def test_an_unreachable_leg_gives_none():
    split = Warehouse("split", [".#."])
    assert route_through(split, "x0y0", ["x2y0"]) is None
    assert route_through(split, "x0y0", ["x0y0"]).stop_indices == (0,)


def test_occupied_cells_are_avoided_when_the_detour_is_cheaper():
    ring = Warehouse("ring", ["...", ".#.", "..."])
    direct = ("x0y0", "x1y0", "x2y0")
    assert route_through(ring, "x0y0", ["x2y0"]).nodes == direct
    assert route_through(ring, "x0y0", ["x2y0"], occupied={"x1y0"}, occupied_cost=1).nodes == direct
    around = route_through(ring, "x0y0", ["x2y0"], occupied={"x1y0"})
    assert "x1y0" not in around.nodes
    assert around.moves == 6
