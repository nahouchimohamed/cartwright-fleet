"""Cells a robot can drive into but never leave, or that nothing leads to."""

from cartwright.cli import main
from cartwright.map import OneWay, Warehouse


def test_a_cell_that_cannot_be_left_is_cut_off():
    wh = Warehouse("t", ["......."], one_way=[OneWay((5, 0, 6, 0), "E")])
    assert wh.cut_off() == ["x6y0"]


def test_a_cell_nothing_leads_to_is_cut_off():
    wh = Warehouse("t", ["......."], one_way=[OneWay((0, 0, 1, 0), "W")])
    assert wh.cut_off() == ["x0y0"]


def test_blocked_cells_are_not_reported():
    assert Warehouse("t", ["....."], blocked=["x4y0"]).cut_off() == []


def test_two_way_maps_have_no_cut_off_cells(corridor_wh, open_demo_wh):
    assert corridor_wh.cut_off() == []
    assert open_demo_wh.cut_off() == []


def test_the_demo_map_has_no_cut_off_cells(demo_wh):
    assert demo_wh.cut_off() == []


def test_map_check_fails_when_a_cell_traps_robots(capsys, tmp_path):
    trap = tmp_path / "trap.yaml"
    trap.write_text(
        "name: trap\ngrid: ['.....']\none_way:\n  - {rect: [3, 0, 4, 0], direction: E}\n",
        encoding="utf-8",
    )
    code = main(["map-check", str(trap)])
    captured = capsys.readouterr()
    assert code == 1
    assert "1 cells are cut off from the rest of the map: x4y0" in captured.err
    assert "ok" not in captured.out.splitlines()
