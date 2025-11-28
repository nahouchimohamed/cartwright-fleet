import pytest

from cartwright.map import MapError, Station, Warehouse, node_id


def station(name, kind, x, y):
    return Station(name, kind, node_id(x, y))


def test_duplicate_station_names_are_rejected():
    stations = [station("a", "dock", 0, 0), station("a", "charger", 1, 0)]
    with pytest.raises(MapError, match="duplicate station name 'a'"):
        Warehouse("m", ["..."], stations)


def test_unknown_station_kind_is_rejected():
    with pytest.raises(MapError, match="unknown kind 'garage'"):
        Warehouse("m", ["..."], [station("a", "garage", 0, 0)])


def test_station_on_a_shelf_is_rejected():
    with pytest.raises(MapError, match=r"'a' is not on a free cell \(x1y0\)"):
        Warehouse("m", [".#."], [station("a", "dock", 1, 0)])


def test_station_off_the_grid_is_rejected():
    with pytest.raises(MapError, match=r"not on a free cell \(x9y9\)"):
        Warehouse("m", ["..."], [station("a", "dock", 9, 9)])


def test_unreachable_station_is_rejected():
    grid = ["..#..", "..#.."]
    stations = [station("west", "standby", 0, 0), station("east", "dock", 4, 0)]
    with pytest.raises(MapError, match="'east' is not reachable from 'west'"):
        Warehouse("m", grid, stations)


def test_every_problem_is_reported():
    stations = [
        station("a", "dock", 0, 0),
        station("a", "garage", 1, 0),
        station("b", "dock", 9, 9),
    ]
    with pytest.raises(MapError) as info:
        Warehouse("m", ["..."], stations)
    assert len(info.value.errors) == 3


def test_valid_stations_are_kept_by_name():
    wh = Warehouse("m", ["..."], [station("a", "dock", 0, 0), station("b", "charger", 2, 0)])
    assert set(wh.stations) == {"a", "b"}
    assert wh.stations["b"].node == "x2y0"
