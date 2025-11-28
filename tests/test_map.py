from collections import Counter

import pytest

from cartwright.map import MapError, Warehouse, node_id, parse_warehouse


def test_demo_map_dimensions(demo_wh):
    assert demo_wh.width >= 26
    assert demo_wh.height >= 14
    assert demo_wh.name == "demo-dc"


def test_demo_station_counts(demo_wh):
    kinds = Counter(s.kind for s in demo_wh.stations.values())
    assert kinds == {"charger": 4, "standby": 6, "dock": 2, "pick_bay": 4}


def test_shelves_are_not_nodes(demo_wh):
    assert not demo_wh.has_node("x1y1")
    assert demo_wh.has_node("x0y1")
    assert demo_wh.is_shelf(1, 1)
    assert not demo_wh.is_shelf(0, 1)
    assert not demo_wh.is_shelf(-1, 0)


def test_node_ids_and_coordinates_round_trip(demo_wh):
    assert node_id(12, 4) == "x12y4"
    for node in demo_wh.nodes:
        assert node_id(*demo_wh.coords(node)) == node


def test_neighbors_follow_east_south_west_north_order(demo_wh):
    assert demo_wh.neighbors("x4y4") == ("x5y4", "x4y5", "x3y4", "x4y3")
    assert demo_wh.neighbors("x0y0") == ("x1y0", "x0y1")


def test_adjacency_is_symmetric_on_a_two_way_map(corridor_wh):
    for node in corridor_wh.nodes:
        for other in corridor_wh.neighbors(node):
            assert node in corridor_wh.neighbors(other)


def test_corridor_shape(corridor_wh):
    assert len(corridor_wh.nodes) == 8
    assert corridor_wh.neighbors("x3y1") == ("x3y0",)
    assert "x3y1" in corridor_wh.neighbors("x3y0")
    assert corridor_wh.neighbors("x0y0") == ("x1y0",)


def test_position_uses_cell_size():
    wh = Warehouse("tiny", ["..", ".."], cell_size_m=0.5)
    assert wh.position_m("x1y1") == (0.5, 0.5)


def test_manhattan_distance(demo_wh):
    assert demo_wh.manhattan("x0y0", "x4y4") == 8


def test_resolve_station_name_and_node(demo_wh):
    assert demo_wh.resolve("dock-1") == "x23y13"
    assert demo_wh.resolve("x4y4") == "x4y4"
    with pytest.raises(MapError, match="unknown location"):
        demo_wh.resolve("nowhere")


def test_stations_of_kind(demo_wh):
    names = [s.name for s in demo_wh.stations_of("dock")]
    assert names == ["dock-1", "dock-2"]


@pytest.mark.parametrize(
    ("grid", "message"),
    [
        ([], "empty"),
        (["..", "."], "row 1 has width 1"),
        (["..", ".x"], "unknown characters"),
    ],
)
def test_bad_grids_are_rejected(grid, message):
    with pytest.raises(MapError, match=message):
        Warehouse("bad", grid)


def test_parse_reports_unknown_keys_and_bad_station_shapes():
    with pytest.raises(MapError, match="unknown map keys"):
        parse_warehouse({"grid": ["."], "colour": "red"})
    with pytest.raises(MapError, match=r"stations\[0\].at"):
        parse_warehouse({"grid": ["."], "stations": [{"name": "a", "kind": "dock", "at": [1]}]})
    with pytest.raises(MapError, match="grid must be"):
        parse_warehouse({"name": "x"})
