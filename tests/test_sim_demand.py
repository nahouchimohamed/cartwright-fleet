import pytest

from cartwright.map import parse_warehouse
from cartwright.sim import Demand, SimPicker
from cartwright.tasks import StopAction, Task, TaskKind, TaskState
from fleet_helpers import make_fleet, settings

NO_PARKING = settings(fleet={"park_idle": False})


def draw(wh, seed, count=30, **options):
    demand = Demand(wh, seed, **options)
    return [demand.next() for _ in range(count)]


def test_a_seed_is_a_workload(demo_wh):
    first = [t.model_dump() for t in draw(demo_wh, 5)]
    assert first == [t.model_dump() for t in draw(demo_wh, 5)]
    assert first != [t.model_dump() for t in draw(demo_wh, 6)]


def test_picks_are_taken_beside_shelves_and_delivered_to_docks(demo_wh):
    stations = {s.node for s in demo_wh.stations.values()}
    docks = {s.name for s in demo_wh.stations_of("dock")}
    for task in draw(demo_wh, 1, count=60):
        for stop in task.stops[:-1]:
            x, y = demo_wh.coords(stop.location)
            assert stop.location not in stations
            assert any(
                demo_wh.is_shelf(x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
            )
        assert task.stops[-1].action is StopAction.UNLOAD
        assert task.stops[-1].location in docks


def test_pick_lists_do_not_repeat_a_location(demo_wh):
    for task in draw(demo_wh, 2, count=80, max_lines=6):
        places = [stop.location for stop in task.stops[:-1]]
        assert len(places) == len(set(places))


def test_the_line_count_respects_the_limit(demo_wh):
    picks = [t for t in draw(demo_wh, 3, count=100, max_lines=2) if t.kind is TaskKind.PICK_ASSIST]
    assert picks and {len(t.stops) - 1 for t in picks} <= {1, 2}
    assert {len(t.stops) - 1 for t in picks} == {1, 2}


def test_most_of_the_work_is_pick_assist_with_a_few_transports(demo_wh):
    kinds = [t.kind for t in draw(demo_wh, 4, count=400)]
    transports = kinds.count(TaskKind.TRANSPORT)
    assert 40 < transports < 120
    assert kinds.count(TaskKind.PICK_ASSIST) + transports == 400


def test_priorities_stay_in_range_and_vary(demo_wh):
    priorities = {t.priority for t in draw(demo_wh, 7, count=200)}
    assert priorities == {2, 5, 8}


def test_a_map_needs_shelves_and_docks_to_make_work_from():
    no_shelves = parse_warehouse(
        {
            "name": "flat",
            "grid": ["...", "..."],
            "stations": [{"name": "d", "kind": "dock", "at": [0, 0]}],
        }
    )
    with pytest.raises(ValueError, match="no aisle cell next to a shelf"):
        Demand(no_shelves)
    no_docks = parse_warehouse({"name": "bare", "grid": ["..#", "..."], "stations": []})
    with pytest.raises(ValueError, match="no dock station"):
        Demand(no_docks)


def test_the_line_limit_must_be_positive(demo_wh):
    with pytest.raises(ValueError, match="max_lines"):
        Demand(demo_wh, max_lines=0)


# -- the simulated picker ---------------------------------------------------------------------


def pick_task():
    return Task.pick_assist([("x2y0", "SKU-1", 1)], "x6y0")


def test_the_picker_confirms_after_its_delay(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    picker = SimPicker(fleet.manager, seed=1, delay_s=(3.0, 3.0))
    task = fleet.manager.submit(pick_task())
    fleet.run_until(
        lambda: fleet.manager.task(task.id).state is TaskState.DONE,
        observe=lambda f: picker.step(f.now_s),
        max_ticks=200,
    )
    (requested,) = [e for e in events if type(e).__name__ == "PickRequested"]
    (confirmed,) = [e for e in events if type(e).__name__ == "PickConfirmed"]
    assert 3.0 <= confirmed.at_s - requested.at_s <= 9.0


def test_without_a_picker_the_robot_keeps_waiting(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    task = fleet.manager.submit(pick_task())
    fleet.run(60)
    assert fleet.manager.awaiting_confirmation(task.id) is not None
    assert fleet.manager.task(task.id).state is TaskState.IN_PROGRESS


def test_a_confirmation_that_came_first_is_not_an_error(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    picker = SimPicker(fleet.manager, seed=1, delay_s=(0.0, 0.0))
    task = fleet.manager.submit(pick_task())
    fleet.run_until(lambda: fleet.manager.awaiting_confirmation(task.id) is not None, max_ticks=100)
    fleet.manager.confirm(task.id)
    assert picker.step(fleet.now_s + 10) == 0


def test_the_delay_range_must_be_ordered(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {})
    with pytest.raises(ValueError, match="range of seconds"):
        SimPicker(fleet.manager, delay_s=(5.0, 2.0))
