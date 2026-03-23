"""Task endpoints: what a WMS or a picking screen calls."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from cartwright.api.auth import DISPATCH, READ
from cartwright.api.errors import ApiError
from cartwright.api.service import ServiceDep
from cartwright.fleet import (
    DuplicateTask,
    FleetManager,
    NotAwaitingConfirmation,
    TaskFinished,
    TaskRejected,
    UnknownTask,
)
from cartwright.tasks import Requirements, Stop, Task, TaskKind, TaskState

router = APIRouter(prefix="/v1/tasks", tags=["tasks"])


class _TaskIn(BaseModel):
    priority: int = Field(default=5, ge=0, le=9)
    external_ref: str | None = Field(default=None, min_length=1, max_length=128)
    """The WMS order id. Submitting the same one again returns the existing task."""
    requirements: Requirements = Field(default_factory=Requirements)


class PickIn(BaseModel):
    location: str = Field(min_length=1)
    sku: str = Field(min_length=1)
    qty: int = Field(ge=1)


class PickAssistIn(_TaskIn):
    kind: Literal["PICK_ASSIST"]
    picks: list[PickIn] = Field(min_length=1)
    dropoff: str = Field(min_length=1)


class TransportIn(_TaskIn):
    kind: Literal["TRANSPORT"]
    pickup: str = Field(min_length=1)
    dropoff: str = Field(min_length=1)


TaskIn = Annotated[PickAssistIn | TransportIn, Field(discriminator="kind")]


class TaskPatch(BaseModel):
    priority: int = Field(ge=0, le=9)


class TaskOut(BaseModel):
    id: str
    kind: TaskKind
    state: TaskState
    priority: int
    external_ref: str | None
    stops: list[Stop]
    requirements: Requirements
    robot: str | None
    stop_index: int
    created_at_s: float
    updated_at_s: float
    finished_at_s: float | None
    failure_reason: str | None
    awaiting_pick: Stop | None
    """The pick stop the robot waits at for the picker's confirmation."""


class TaskList(BaseModel):
    items: list[TaskOut]


def task_view(manager: FleetManager, task: Task) -> TaskOut:
    return TaskOut(
        id=task.id,
        kind=task.kind,
        state=task.state,
        priority=task.priority,
        external_ref=task.external_ref,
        stops=task.stops,
        requirements=task.requirements,
        robot=task.robot,
        stop_index=task.stop_index,
        created_at_s=task.created_at_s,
        updated_at_s=task.updated_at_s,
        finished_at_s=task.finished_at_s,
        failure_reason=task.failure_reason,
        awaiting_pick=manager.awaiting_confirmation(task.id),
    )


def build_task(body: PickAssistIn | TransportIn) -> Task:
    common = {
        "priority": body.priority,
        "external_ref": body.external_ref,
        "requirements": body.requirements,
    }
    if isinstance(body, PickAssistIn):
        picks = [(p.location, p.sku, p.qty) for p in body.picks]
        return Task.pick_assist(picks, body.dropoff, **common)
    return Task.transport(body.pickup, body.dropoff, **common)


def _same_job(a: Task, b: Task) -> bool:
    return a.kind == b.kind and a.stops == b.stops and a.requirements == b.requirements


def _unknown(task_id: str) -> ApiError:
    return ApiError(404, "task_not_found", f"there is no task {task_id}")


@router.post("", status_code=201, response_model=TaskOut, dependencies=[DISPATCH])
async def create_task(body: TaskIn, response: Response, service: ServiceDep) -> TaskOut:
    manager = service.manager
    task = build_task(body)
    try:
        manager.submit(task)
    except DuplicateTask as exc:
        if not _same_job(exc.existing, task):
            raise ApiError(
                409,
                "external_ref_conflict",
                f"external_ref {task.external_ref!r} belongs to a different task",
                {"task_id": exc.existing.id},
            ) from exc
        response.status_code = 200
        response.headers["Idempotent-Replayed"] = "true"
        task = exc.existing
    except TaskRejected as exc:
        raise ApiError(422, "task_rejected", str(exc)) from exc
    response.headers["Location"] = f"/v1/tasks/{task.id}"
    return task_view(manager, task)


@router.get("", response_model=TaskList, dependencies=[READ])
async def list_tasks(
    service: ServiceDep,
    state: TaskState | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> TaskList:
    manager = service.manager
    found = manager.tasks(state)[:limit]
    return TaskList(items=[task_view(manager, task) for task in found])


@router.get("/{task_id}", response_model=TaskOut, dependencies=[READ])
async def get_task(task_id: str, service: ServiceDep) -> TaskOut:
    task = service.manager.task(task_id)
    if task is None:
        raise _unknown(task_id)
    return task_view(service.manager, task)


@router.patch("/{task_id}", response_model=TaskOut, dependencies=[DISPATCH])
async def patch_task(task_id: str, body: TaskPatch, service: ServiceDep) -> TaskOut:
    manager = service.manager
    try:
        task = manager.set_priority(task_id, body.priority)
    except UnknownTask as exc:
        raise _unknown(task_id) from exc
    except TaskFinished as exc:
        raise ApiError(409, "task_finished", str(exc)) from exc
    return task_view(manager, task)


@router.post("/{task_id}/cancel", response_model=TaskOut, dependencies=[DISPATCH])
async def cancel_task(task_id: str, service: ServiceDep) -> TaskOut:
    manager = service.manager
    try:
        task = manager.cancel(task_id)
    except UnknownTask as exc:
        raise _unknown(task_id) from exc
    except TaskFinished as exc:
        raise ApiError(409, "task_finished", str(exc)) from exc
    return task_view(manager, task)


@router.post("/{task_id}/confirm", response_model=TaskOut, dependencies=[DISPATCH])
async def confirm_pick(task_id: str, service: ServiceDep) -> TaskOut:
    """The picker has put the items on the robot. Confirming twice is harmless."""
    manager = service.manager
    try:
        manager.confirm(task_id)
    except UnknownTask as exc:
        raise _unknown(task_id) from exc
    except NotAwaitingConfirmation as exc:
        raise ApiError(409, "not_awaiting_confirmation", str(exc)) from exc
    task = manager.task(task_id)
    assert task is not None
    return task_view(manager, task)
