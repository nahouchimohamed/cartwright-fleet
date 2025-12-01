import random

import pytest

from cartwright.map import Warehouse
from cartwright.routing import astar, route_length
from cartwright.routing.distance_fields import DistanceFieldCache, build_distance_field


def test_field_matches_astar_lengths_on_the_demo_map(demo_wh):
    rng = random.Random(3)
    for _ in range(20):
        goal = rng.choice(demo_wh.nodes)
        field = build_distance_field(demo_wh, goal)
        for start in rng.sample(demo_wh.nodes, 15):
            assert field.get(start) == route_length(astar(demo_wh, start, goal))


def test_field_respects_one_way_lanes(demo_wh):
    field = build_distance_field(demo_wh, "x25y6")
    assert field.get("x25y5") > 1
    assert field.get("x25y7") == 1


def test_goal_distance_is_zero(corridor_wh):
    assert build_distance_field(corridor_wh, "x3y0").get("x3y0") == 0


def test_unreachable_nodes_are_absent():
    wh = Warehouse("m", ["..#.."])
    field = build_distance_field(wh, "x0y0")
    assert field.get("x1y0") == 1
    assert field.get("x4y0") is None
    assert "x4y0" not in field
    assert len(field) == 2


def test_blocked_nodes_cut_the_field(corridor_wh):
    field = build_distance_field(corridor_wh, "x0y0", blocked={"x3y0"})
    assert field.get("x2y0") == 2
    assert field.get("x4y0") is None
    assert field.get("x3y1") is None


def test_blocked_goal_gives_an_empty_field(corridor_wh):
    assert len(build_distance_field(corridor_wh, "x3y0", blocked={"x3y0"})) == 0


def test_unknown_goal_is_an_error(corridor_wh):
    with pytest.raises(ValueError, match="unknown node"):
        build_distance_field(corridor_wh, "nowhere")


def test_cache_counts_hits_and_misses(corridor_wh):
    cache = DistanceFieldCache(corridor_wh)
    assert cache.distance("x0y0", "x6y0") == 6
    assert cache.distance("x2y0", "x6y0") == 4
    assert (cache.hits, cache.misses) == (1, 1)
    assert cache.distance("x0y0", "x0y0") == 0
    assert (cache.hits, cache.misses) == (1, 2)


def test_cache_is_keyed_by_blocked_set(corridor_wh):
    cache = DistanceFieldCache(corridor_wh)
    assert cache.distance("x0y0", "x6y0") == 6
    assert cache.distance("x0y0", "x6y0", blocked={"x3y0"}) is None
    assert cache.distance("x0y0", "x6y0", blocked=["x3y0"]) is None
    assert cache.misses == 2
    assert cache.hits == 1


def test_cache_evicts_least_recently_used(corridor_wh):
    cache = DistanceFieldCache(corridor_wh, capacity=2)
    cache.field("x0y0")
    cache.field("x1y0")
    cache.field("x0y0")
    cache.field("x2y0")
    assert len(cache) == 2
    cache.field("x0y0")
    assert cache.hits == 2
    cache.field("x1y0")
    assert cache.misses == 4


def test_cache_rejects_bad_capacity_and_unknown_start(corridor_wh):
    with pytest.raises(ValueError, match="capacity"):
        DistanceFieldCache(corridor_wh, capacity=0)
    with pytest.raises(ValueError, match="unknown node"):
        DistanceFieldCache(corridor_wh).distance("nowhere", "x0y0")
