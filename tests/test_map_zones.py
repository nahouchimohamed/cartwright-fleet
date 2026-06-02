import pytest

from cartwright.map import MapError, Warehouse, Zone, parse_warehouse


def definition(**extra):
    return {"name": "m", "grid": ["....", ".##.", "...."], **extra}


def test_a_map_without_zones_has_none():
    assert Warehouse("m", ["..."]).zones == ()


def test_zones_are_read_from_the_map_definition():
    wh = parse_warehouse(
        definition(
            zones=[
                {"name": "top", "rect": [0, 0, 3, 0], "capacity": 2},
                {"name": "corner", "rect": [0, 0, 1, 1]},
            ]
        )
    )
    assert wh.zones == (
        Zone("top", (0, 0, 3, 0), 2),
        Zone("corner", (0, 0, 1, 1), None),
    )


def test_zone_nodes_are_the_free_cells_inside_the_rectangle():
    wh = Warehouse("m", ["....", ".##.", "...."], zones=[Zone("z", (0, 0, 2, 1), 1)])
    assert wh.zone_nodes("z") == {"x0y0", "x1y0", "x2y0", "x0y1"}


def test_an_unknown_zone_is_an_error():
    with pytest.raises(MapError, match="unknown zone 'nope'"):
        Warehouse("m", ["..."]).zone_nodes("nope")


def test_zone_names_must_be_unique():
    with pytest.raises(MapError, match="duplicate zone name 'z'"):
        Warehouse("m", ["...."], zones=[Zone("z", (0, 0, 1, 0)), Zone("z", (2, 0, 3, 0))])


def test_a_zone_off_the_grid_or_inverted_is_rejected():
    with pytest.raises(MapError) as info:
        Warehouse("m", ["...."], zones=[Zone("a", (0, 0, 9, 0)), Zone("b", (2, 0, 1, 0))])
    assert len(info.value.errors) == 2


def test_a_zone_needs_a_free_cell():
    with pytest.raises(MapError, match="zone 'shelves' has no free cell"):
        Warehouse("m", ["...", ".#.", "..."], zones=[Zone("shelves", (1, 1, 1, 1))])


@pytest.mark.parametrize("capacity", [0, -1, True, "2", 1.5])
def test_the_capacity_must_be_a_positive_whole_number(capacity):
    entry = {"name": "z", "rect": [0, 0, 1, 0], "capacity": capacity}
    with pytest.raises(MapError, match=r"zones\[0\]\.capacity"):
        parse_warehouse(definition(zones=[entry]))


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ("text", r"zones\[0\] must be a mapping"),
        ({"rect": [0, 0, 1, 0]}, r"zones\[0\]\.name"),
        ({"name": "z"}, r"zones\[0\]\.rect"),
        ({"name": "z", "rect": [0, 0, 1]}, r"zones\[0\]\.rect"),
        ({"name": "z", "rect": [0, 0, 1, 0], "limit": 2}, "unknown keys"),
    ],
)
def test_malformed_zone_entries_are_reported(entry, message):
    with pytest.raises(MapError, match=message):
        parse_warehouse(definition(zones=[entry]))
