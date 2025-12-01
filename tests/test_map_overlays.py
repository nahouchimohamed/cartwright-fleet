import pytest

from cartwright.map import MapError, OneWay, Station, Warehouse, node_id, parse_warehouse


def station(name, x, y, kind="standby"):
    return Station(name, kind, node_id(x, y))


def test_one_way_rule_removes_the_opposite_edges():
    wh = Warehouse("m", ["....."], one_way=[OneWay((0, 0, 4, 0), "E")])
    assert wh.neighbors("x1y0") == ("x2y0",)
    assert wh.predecessors("x1y0") == ("x0y0",)
    assert wh.has_edge("x0y0", "x1y0")
    assert not wh.has_edge("x1y0", "x0y0")


def test_one_way_keeps_edges_that_leave_the_rectangle():
    grid = ["...", "..."]
    wh = Warehouse("m", grid, one_way=[OneWay((0, 0, 2, 0), "E")])
    assert wh.has_edge("x1y0", "x1y1")
    assert wh.has_edge("x1y1", "x1y0")


def test_demo_map_lanes_are_directed(demo_wh):
    assert demo_wh.has_edge("x24y5", "x24y6")
    assert not demo_wh.has_edge("x24y5", "x24y4")
    assert demo_wh.has_edge("x25y5", "x25y4")
    assert not demo_wh.has_edge("x25y5", "x25y6")
    assert demo_wh.has_edge("x24y5", "x25y5")
    assert demo_wh.has_edge("x25y5", "x24y5")


def test_stations_must_reach_each_other_in_both_directions():
    wh_kwargs = {"one_way": [OneWay((0, 0, 2, 0), "E")]}
    stations = [station("a", 0, 0), station("b", 2, 0)]
    with pytest.raises(MapError, match="'b' cannot reach 'a'"):
        Warehouse("m", ["..."], stations, **wh_kwargs)


def test_bad_one_way_rules_are_reported():
    with pytest.raises(MapError) as info:
        Warehouse("m", ["..."], one_way=[OneWay((2, 0, 1, 0), "E"), OneWay((0, 0, 1, 0), "Q")])
    assert len(info.value.errors) == 2


def test_blocked_cells_have_no_edges():
    wh = Warehouse("m", ["..."], blocked=["x1y0"])
    assert wh.is_blocked("x1y0")
    assert wh.neighbors("x0y0") == ()
    assert wh.neighbors("x1y0") == ()
    assert wh.predecessors("x1y0") == ()


def test_unknown_blocked_cell_is_rejected():
    with pytest.raises(MapError, match="blocked cell x9y9"):
        Warehouse("m", ["..."], blocked=["x9y9"])


def test_station_on_a_blocked_cell_is_rejected():
    with pytest.raises(MapError, match="not on a free cell"):
        Warehouse("m", ["..."], [station("a", 1, 0)], blocked=["x1y0"])


def test_overlays_are_empty_by_default(corridor_wh):
    assert corridor_wh.blocked == frozenset()
    assert corridor_wh.one_way == ()


def test_parse_reads_overlays_from_yaml_data():
    wh = parse_warehouse(
        {
            "grid": ["...."],
            "one_way": [{"rect": [0, 0, 3, 0], "direction": "W"}],
            "blocked": ["x3y0"],
        }
    )
    assert wh.is_blocked("x3y0")
    assert wh.has_edge("x2y0", "x1y0")
    assert not wh.has_edge("x1y0", "x2y0")


def test_parse_rejects_malformed_overlays():
    with pytest.raises(MapError, match=r"one_way\[0\].rect"):
        parse_warehouse({"grid": ["."], "one_way": [{"rect": [0, 0], "direction": "E"}]})
    with pytest.raises(MapError, match="blocked must be"):
        parse_warehouse({"grid": ["."], "blocked": "x0y0"})
