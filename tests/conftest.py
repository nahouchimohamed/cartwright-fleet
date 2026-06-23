from pathlib import Path

import pytest

from cartwright.map import Warehouse, load_warehouse

MAPS_DIR = Path(__file__).resolve().parent.parent / "maps"


@pytest.fixture(scope="session")
def maps_dir() -> Path:
    return MAPS_DIR


@pytest.fixture(scope="session")
def demo_wh() -> Warehouse:
    return load_warehouse(MAPS_DIR / "demo-dc.yaml")


@pytest.fixture(scope="session")
def open_demo_wh() -> Warehouse:
    """The demo grid with two-way aisles and no zones, for robots that have to meet head-on."""
    demo = load_warehouse(MAPS_DIR / "demo-dc.yaml")
    return Warehouse(
        demo.name,
        demo.grid,
        stations=demo.stations.values(),
        cell_size_m=demo.cell_size_m,
    )


@pytest.fixture(scope="session")
def corridor_wh() -> Warehouse:
    return load_warehouse(MAPS_DIR / "corridor.yaml")
