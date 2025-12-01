import random
from collections import deque

import pytest

from cartwright.map import Warehouse
from cartwright.routing import astar, route_length


def bfs_distance(wh, start, goal):
    seen = {start: 0}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        if node == goal:
            return seen[node]
        for nxt in wh.neighbors(node):
            if nxt not in seen:
                seen[nxt] = seen[node] + 1
                queue.append(nxt)
    return None


def test_start_equals_goal():
    wh = Warehouse("m", ["..."])
    assert astar(wh, "x1y0", "x1y0") == ["x1y0"]
    assert route_length(["x1y0"]) == 0


def test_straight_corridor(corridor_wh):
    route = astar(corridor_wh, "x0y0", "x6y0")
    assert route == [f"x{i}y0" for i in range(7)]
    assert route_length(route) == 6


def test_route_goes_around_shelves(demo_wh):
    route = astar(demo_wh, "x0y1", "x4y1")
    assert route_length(route) == 6
    assert all(not demo_wh.is_shelf(*demo_wh.coords(n)) for n in route)


def test_routes_are_valid_and_optimal_on_the_demo_map(demo_wh):
    rng = random.Random(7)
    for _ in range(60):
        a, b = rng.choice(demo_wh.nodes), rng.choice(demo_wh.nodes)
        route = astar(demo_wh, a, b)
        assert route[0] == a and route[-1] == b
        assert all(demo_wh.has_edge(u, v) for u, v in zip(route, route[1:], strict=False))
        assert route_length(route) == bfs_distance(demo_wh, a, b)


def test_one_way_lane_forces_a_detour(demo_wh):
    direct = demo_wh.manhattan("x25y5", "x25y6")
    route = astar(demo_wh, "x25y5", "x25y6")
    assert direct == 1
    assert route_length(route) > direct


def test_unreachable_goal_returns_none():
    wh = Warehouse("m", ["..#.."])
    assert astar(wh, "x0y0", "x4y0") is None


def test_unknown_node_is_an_error():
    wh = Warehouse("m", ["..."])
    with pytest.raises(ValueError, match="unknown node 'x9y9'"):
        astar(wh, "x0y0", "x9y9")


def test_routing_is_deterministic(demo_wh):
    first = astar(demo_wh, "x1y13", "x25y2")
    second = astar(demo_wh, "x1y13", "x25y2")
    assert first == second
