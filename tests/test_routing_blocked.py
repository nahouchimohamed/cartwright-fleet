"""Obstacles that are not part of the map: nodes a route may not enter."""

import pytest

from cartwright.map import Warehouse
from cartwright.routing import DistanceFieldCache, astar, build_distance_field, route_through


@pytest.fixture
def two_aisles():
    return Warehouse("two-aisles", ["...", "..."])


def test_a_route_goes_round_a_blocked_node(two_aisles):
    route = astar(two_aisles, "x0y0", "x2y0", blocked={"x1y0"})
    assert route == ["x0y0", "x0y1", "x1y1", "x2y1", "x2y0"]


def test_a_route_without_a_detour_is_unchanged_by_blocks_elsewhere(two_aisles):
    assert astar(two_aisles, "x0y0", "x2y0", blocked={"x1y1"}) == ["x0y0", "x1y0", "x2y0"]


def test_a_blocked_goal_cannot_be_reached(two_aisles):
    assert astar(two_aisles, "x0y0", "x2y0", blocked={"x2y0"}) is None


def test_a_blocked_corridor_cuts_the_route(corridor_wh):
    assert astar(corridor_wh, "x0y0", "x6y0", blocked={"x3y0"}) is None


def test_a_robot_that_stands_on_a_blocked_node_can_leave_it(two_aisles):
    assert astar(two_aisles, "x1y0", "x2y0", blocked={"x1y0"}) == ["x1y0", "x2y0"]


def test_staying_put_is_fine_even_when_the_node_is_blocked(two_aisles):
    assert astar(two_aisles, "x1y0", "x1y0", blocked={"x1y0"}) == ["x1y0"]


def test_a_blocked_node_is_forbidden_while_an_occupied_one_only_costs(two_aisles):
    assert astar(two_aisles, "x0y0", "x2y0", occupied={"x1y0"}, occupied_cost=1) == [
        "x0y0",
        "x1y0",
        "x2y0",
    ]
    assert "x1y0" not in astar(two_aisles, "x0y0", "x2y0", occupied={"x1y0"}, blocked={"x1y0"})


def test_a_blocked_stop_makes_the_whole_itinerary_impossible(two_aisles):
    assert route_through(two_aisles, "x0y0", ["x1y0", "x2y0"], blocked={"x1y0"}) is None


def test_every_leg_of_an_itinerary_avoids_the_block(two_aisles):
    itinerary = route_through(two_aisles, "x0y0", ["x2y0", "x0y0"], blocked={"x1y0"})
    assert itinerary is not None
    assert "x1y0" not in itinerary.nodes
    assert itinerary.stop_indices == (4, 8)


def test_a_distance_field_gives_a_robot_on_a_blocked_node_a_way_out(corridor_wh):
    field = build_distance_field(corridor_wh, "x0y0", blocked={"x3y0"})
    assert field.get("x3y0") == 3
    assert field.get("x4y0") is None


def test_a_blocked_node_with_no_free_neighbour_has_no_distance(corridor_wh):
    field = build_distance_field(corridor_wh, "x0y0", blocked={"x2y0", "x3y0"})
    assert field.get("x2y0") == 2
    assert field.get("x3y0") is None


def test_the_cache_answers_for_a_robot_standing_on_the_block(corridor_wh):
    cache = DistanceFieldCache(corridor_wh)
    assert cache.distance("x3y0", "x0y0", blocked={"x3y0"}) == 3
    assert cache.distance("x5y0", "x0y0", blocked={"x3y0"}) is None
