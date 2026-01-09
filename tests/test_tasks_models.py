import pytest
from pydantic import ValidationError

from cartwright.tasks import (
    TERMINAL_STATES,
    TRANSITIONS,
    Requirements,
    Stop,
    StopAction,
    Task,
    TaskKind,
    TaskState,
    TransitionError,
)


def pick_task(**fields):
    return Task.pick_assist(
        [("x1y1", "SKU-1", 2), ("x5y1", "SKU-2", 1)], "dock-1", id="t-1", **fields
    )


def test_pick_assist_visits_each_pick_then_unloads():
    task = pick_task()
    assert task.kind is TaskKind.PICK_ASSIST
    assert [(s.location, s.action.value) for s in task.stops] == [
        ("x1y1", "pick"),
        ("x5y1", "pick"),
        ("dock-1", "unload"),
    ]
    assert task.stops[0].sku == "SKU-1"
    assert task.stops[1].qty == 1
    assert task.goal == "dock-1"
    assert task.current_stop == task.stops[0]


def test_transport_loads_then_unloads():
    task = Task.transport("x3y0", "dock-2")
    assert [s.action for s in task.stops] == [StopAction.LOAD, StopAction.UNLOAD]


def test_charge_and_park_are_single_stop_moves():
    assert Task.charge("charger-1").stops == [Stop(location="charger-1")]
    assert Task.park("standby-3").kind is TaskKind.PARK


def test_defaults():
    task = Task.park("standby-1")
    assert task.state is TaskState.QUEUED
    assert task.priority == 5
    assert task.robot is None
    assert task.stop_index == 0
    assert task.external_ref is None
    assert task.requirements == Requirements()


@pytest.mark.parametrize("priority", [-1, 10])
def test_priority_runs_from_0_to_9(priority):
    with pytest.raises(ValidationError):
        Task.park("standby-1", priority=priority)


@pytest.mark.parametrize("priority", [0, 9])
def test_priority_bounds_are_valid(priority):
    assert Task.park("standby-1", priority=priority).priority == priority


def test_pick_stops_need_sku_and_quantity():
    with pytest.raises(ValidationError, match="pick stop needs sku and qty"):
        Stop(location="x1y1", action=StopAction.PICK)
    with pytest.raises(ValidationError, match="pick stop needs sku and qty"):
        Stop(location="x1y1", action=StopAction.PICK, sku="SKU-1")
    with pytest.raises(ValidationError):
        Stop(location="x1y1", action=StopAction.PICK, sku="SKU-1", qty=0)


def test_locations_cannot_be_empty():
    with pytest.raises(ValidationError):
        Stop(location="")


@pytest.mark.parametrize(
    ("kind", "stops", "message"),
    [
        (TaskKind.PICK_ASSIST, [Stop(location="dock-1", action=StopAction.UNLOAD)], "PICK_ASSIST"),
        (TaskKind.TRANSPORT, [Stop(location="x1y1")], "TRANSPORT stops must be"),
        (TaskKind.CHARGE, [Stop(location="a"), Stop(location="b")], "CHARGE stops must be"),
        (TaskKind.PARK, [Stop(location="a", action=StopAction.UNLOAD)], "PARK stops must be"),
    ],
)
def test_stop_shape_must_match_the_kind(kind, stops, message):
    with pytest.raises(ValidationError, match=message):
        Task(kind=kind, stops=stops)


def test_a_task_needs_at_least_one_stop():
    with pytest.raises(ValidationError):
        Task(kind=TaskKind.PARK, stops=[])


def test_requirements_are_normalised():
    req = Requirements(classes=["cold", "amr", "cold"])
    assert req.classes == ["amr", "cold"]
    with pytest.raises(ValidationError):
        Requirements(totes=0)
    with pytest.raises(ValidationError):
        Requirements(payload_kg=-1)


def test_full_lifecycle():
    task = pick_task()
    assert task.transition(TaskState.ASSIGNED, 1.0, robot="amr-1") is TaskState.QUEUED
    assert task.robot == "amr-1"
    task.transition(TaskState.IN_PROGRESS, 2.0)
    task.transition(TaskState.DONE, 9.0)
    assert task.state is TaskState.DONE
    assert task.is_terminal
    assert task.finished_at_s == 9.0
    assert task.updated_at_s == 9.0


def test_requeue_clears_robot_and_progress():
    task = pick_task()
    task.transition(TaskState.ASSIGNED, 1.0, robot="amr-1")
    task.transition(TaskState.IN_PROGRESS, 2.0)
    task.stop_index = 1
    task.transition(TaskState.QUEUED, 3.0)
    assert task.robot is None
    assert task.stop_index == 0
    assert task.finished_at_s is None
    assert not task.is_terminal


def test_assigning_needs_a_robot():
    with pytest.raises(TransitionError, match="needs a robot"):
        pick_task().transition(TaskState.ASSIGNED, 1.0)


def test_failure_records_a_reason():
    task = pick_task()
    task.transition(TaskState.ASSIGNED, 1.0, robot="amr-1")
    task.transition(TaskState.FAILED, 2.0, reason="robot lost")
    assert task.failure_reason == "robot lost"
    assert task.finished_at_s == 2.0


def test_cancel_is_possible_until_the_task_ends():
    for path in ([], [TaskState.ASSIGNED], [TaskState.ASSIGNED, TaskState.IN_PROGRESS]):
        task = pick_task()
        for state in path:
            task.transition(state, 1.0, robot="amr-1")
        task.transition(TaskState.CANCELLED, 2.0)
        assert task.state is TaskState.CANCELLED


@pytest.mark.parametrize(
    ("old", "new"),
    [(old, new) for old in TaskState for new in TaskState if new not in TRANSITIONS[old]],
)
def test_every_other_transition_is_rejected(old, new):
    task = pick_task()
    task.state = old
    with pytest.raises(TransitionError, match=f"{old.value} -> {new.value} is not allowed"):
        task.transition(new, 1.0, robot="amr-1")
    assert task.state is old


def test_terminal_states_have_no_exits():
    assert all(not TRANSITIONS[state] for state in TERMINAL_STATES)


def test_json_round_trip():
    task = pick_task(priority=8, external_ref="WMS-1001")
    task.transition(TaskState.ASSIGNED, 1.0, robot="amr-1")
    assert Task.model_validate_json(task.model_dump_json()) == task
