import heapq
import random

from cartwright.map import Warehouse
from cartwright.routing import astar, route_length


def cheapest_cost(wh, start, goal, occupied, penalty):
    """Reference Dijkstra with the same cost model."""
    best = {start: 0}
    heap = [(0, start)]
    while heap:
        cost, node = heapq.heappop(heap)
        if node == goal:
            return cost
        if cost > best[node]:
            continue
        for nxt in wh.neighbors(node):
            step = cost + 1 + (penalty if nxt in occupied else 0)
            if step < best.get(nxt, step + 1):
                best[nxt] = step
                heapq.heappush(heap, (step, nxt))
    return None


def route_cost(route, occupied, penalty):
    return sum(1 + (penalty if node in occupied else 0) for node in route[1:])


def test_short_detour_beats_an_occupied_cell():
    wh = Warehouse("open", ["...", "...", "..."])
    route = astar(wh, "x0y1", "x2y1", occupied={"x1y1"})
    assert "x1y1" not in route
    assert route_length(route) == 4


def test_long_detour_loses_to_a_cheap_penalty():
    wh = Warehouse("open", ["...", "...", "..."])
    route = astar(wh, "x0y1", "x2y1", occupied={"x1y1"}, occupied_cost=1)
    assert route == ["x0y1", "x1y1", "x2y1"]


def test_route_passes_through_traffic_when_there_is_no_alternative(corridor_wh):
    route = astar(corridor_wh, "x0y0", "x6y0", occupied={"x3y0"})
    assert route == [f"x{i}y0" for i in range(7)]


def test_start_cell_is_never_penalised():
    wh = Warehouse("open", ["..."])
    assert astar(wh, "x0y0", "x2y0", occupied={"x0y0"}) == ["x0y0", "x1y0", "x2y0"]


def test_costs_match_a_reference_search(demo_wh):
    rng = random.Random(11)
    for _ in range(40):
        a, b = rng.choice(demo_wh.nodes), rng.choice(demo_wh.nodes)
        occupied = set(rng.sample(demo_wh.nodes, 25))
        route = astar(demo_wh, a, b, occupied=occupied)
        expected = cheapest_cost(demo_wh, a, b, occupied, 8)
        assert route_cost(route, occupied, 8) == expected
