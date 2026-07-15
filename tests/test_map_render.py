import os
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from cartwright.map import OneWay, Warehouse
from cartwright.map.render import CELL, _arrow, render_svg

GOLDEN = Path(__file__).parent / "golden" / "corridor_routes.svg"
NS = {"svg": "http://www.w3.org/2000/svg"}

ROUTES = {
    "robot-a": [f"x{i}y0" for i in range(7)],
    "robot-b": ["x6y0", "x5y0", "x4y0", "x3y0", "x3y1"],
}


def test_matches_golden_file(corridor_wh):
    svg = render_svg(corridor_wh, ROUTES, title="corridor")
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(svg, encoding="utf-8", newline="\n")
    assert svg == GOLDEN.read_text(encoding="utf-8")


def test_output_is_well_formed_xml(demo_wh):
    root = ET.fromstring(render_svg(demo_wh))
    assert root.tag.endswith("svg")
    assert root.attrib["width"] == str(demo_wh.width * CELL)
    assert root.attrib["height"] == str(demo_wh.height * CELL)


def test_every_station_is_drawn_with_its_name(demo_wh):
    root = ET.fromstring(render_svg(demo_wh))
    titles = {t.text for t in root.findall(".//svg:g[@id='stations']//svg:title", NS)}
    assert titles == set(demo_wh.stations)


def test_shelf_runs_are_merged(demo_wh):
    root = ET.fromstring(render_svg(demo_wh))
    rects = root.findall(".//svg:g[@id='shelves']/svg:rect", NS)
    blocks = [r for r in rects if int(r.attrib["width"]) == 3 * CELL - 2]
    assert len(blocks) == 9 * 6
    walls = [r for r in rects if r not in blocks]
    assert len(walls) == 12  # the runs of wall between the depot pockets
    assert all(int(r.attrib["y"]) == 14 * CELL + 1 for r in walls)


def test_one_way_lanes_get_arrows(demo_wh):
    root = ET.fromstring(render_svg(demo_wh))
    arrows = root.findall(".//svg:g[@id='one-way']/svg:polygon", NS)
    covered = {
        (x, y)
        for rule in demo_wh.one_way
        for x in range(rule.rect[0], rule.rect[2] + 1)
        for y in range(rule.rect[1], rule.rect[3] + 1)
    }
    assert len(arrows) == len(covered)


def test_a_cell_in_two_rules_is_drawn_once_with_the_narrower_rule():
    rules = [OneWay((0, 0, 2, 1), "S"), OneWay((0, 0, 2, 0), "E")]
    wh = Warehouse("m", ["...", "..."], one_way=rules)
    root = ET.fromstring(render_svg(wh))
    drawn = [a.attrib["points"] for a in root.findall(".//svg:g[@id='one-way']/svg:polygon", NS)]
    middle = CELL // 2
    expected = [_arrow(x * CELL + middle, middle, "E") for x in range(3)]
    expected += [_arrow(x * CELL + middle, CELL + middle, "S") for x in range(3)]
    assert drawn == expected


def test_routes_are_drawn_in_label_order(corridor_wh):
    root = ET.fromstring(render_svg(corridor_wh, ROUTES))
    lines = root.findall(".//svg:g[@id='routes']/svg:polyline", NS)
    assert [line.find("svg:title", NS).text for line in lines] == ["robot-a", "robot-b"]
    assert len(lines[0].attrib["points"].split()) == 7
    assert lines[0].attrib["stroke"] != lines[1].attrib["stroke"]


def test_title_is_escaped(corridor_wh):
    svg = render_svg(corridor_wh, title="a < b & c")
    assert "<title>a &lt; b &amp; c</title>" in svg
    ET.fromstring(svg)


def test_unknown_route_node_is_rejected(corridor_wh):
    with pytest.raises(ValueError, match="unknown node 'x9y9'"):
        render_svg(corridor_wh, {"r": ["x0y0", "x9y9"]})


def test_rendering_is_deterministic(demo_wh):
    route = {"a": ["x0y0", "x1y0", "x2y0"]}
    assert render_svg(demo_wh, route) == render_svg(demo_wh, route)
