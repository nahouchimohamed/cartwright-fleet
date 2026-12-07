"""Robot endpoints: who is out there, and the controls an operator needs."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from cartwright.api.auth import DISPATCH, READ
from cartwright.api.errors import ApiError
from cartwright.api.service import ServiceDep
from cartwright.api.tasks import TaskOut, task_view
from cartwright.api.views import RobotOut, robot_view
from cartwright.fleet import ClaimRejected, UnknownRobot, UnknownTask

router = APIRouter(prefix="/v1/robots", tags=["robots"])


class RobotList(BaseModel):
    items: list[RobotOut]


class Command(BaseModel):
    serial: str
    action: str
    action_id: str
    """The instant action the manager queued; the robot's state reports its outcome."""


class Claim(BaseModel):
    task_id: str


class CancelledOrder(BaseModel):
    serial: str
    task: TaskOut | None
    """The task that went back to the queue, if the robot had one."""


def _unknown_robot(serial: str) -> ApiError:
    return ApiError(404, "robot_not_found", f"there is no robot {serial}")


@router.get("", response_model=RobotList, dependencies=[READ])
async def list_robots(service: ServiceDep) -> RobotList:
    manager = service.manager
    return RobotList(items=[robot_view(manager, r) for r in manager.registry.records()])


@router.get("/{serial}", response_model=RobotOut, dependencies=[READ])
async def get_robot(serial: str, service: ServiceDep) -> RobotOut:
    record = service.manager.registry.get(serial)
    if record is None:
        raise _unknown_robot(serial)
    return robot_view(service.manager, record)


@router.post("/{serial}/pause", status_code=202, response_model=Command, dependencies=[DISPATCH])
async def pause_robot(serial: str, service: ServiceDep) -> Command:
    try:
        action_id = service.manager.pause(serial)
    except UnknownRobot as exc:
        raise _unknown_robot(serial) from exc
    return Command(serial=serial, action="pause", action_id=action_id)


@router.post("/{serial}/resume", status_code=202, response_model=Command, dependencies=[DISPATCH])
async def resume_robot(serial: str, service: ServiceDep) -> Command:
    try:
        action_id = service.manager.resume(serial)
    except UnknownRobot as exc:
        raise _unknown_robot(serial) from exc
    return Command(serial=serial, action="resume", action_id=action_id)


@router.post("/{serial}/quarantine", response_model=RobotOut, dependencies=[DISPATCH])
async def quarantine_robot(serial: str, service: ServiceDep) -> RobotOut:
    """Take the robot out of service. It keeps its current order but gets no new work."""
    manager = service.manager
    try:
        manager.quarantine_robot(serial)
    except UnknownRobot as exc:
        raise _unknown_robot(serial) from exc
    return robot_view(manager, manager.registry.require(serial))


@router.post("/{serial}/release-quarantine", response_model=RobotOut, dependencies=[DISPATCH])
async def release_robot(serial: str, service: ServiceDep) -> RobotOut:
    """Put a quarantined robot back in service."""
    manager = service.manager
    try:
        released = manager.release_robot(serial)
    except UnknownRobot as exc:
        raise _unknown_robot(serial) from exc
    if not released:
        raise ApiError(409, "not_quarantined", f"robot {serial} is not quarantined")
    return robot_view(manager, manager.registry.require(serial))


@router.post("/{serial}/cancel-order", response_model=CancelledOrder, dependencies=[DISPATCH])
async def cancel_order(serial: str, service: ServiceDep) -> CancelledOrder:
    """Drop the robot's current order. Its task goes back to the queue."""
    manager = service.manager
    try:
        task = manager.cancel_order(serial)
    except UnknownRobot as exc:
        raise _unknown_robot(serial) from exc
    return CancelledOrder(serial=serial, task=task_view(manager, task) if task else None)


@router.post("/{serial}/claim", response_model=TaskOut, dependencies=[DISPATCH])
async def claim_task(serial: str, body: Claim, service: ServiceDep) -> TaskOut:
    """Give a queued task to this robot instead of waiting for the allocator."""
    manager = service.manager
    try:
        task = manager.claim(body.task_id, serial)
    except UnknownRobot as exc:
        raise _unknown_robot(serial) from exc
    except UnknownTask as exc:
        raise ApiError(404, "task_not_found", f"there is no task {body.task_id}") from exc
    except ClaimRejected as exc:
        raise ApiError(409, "claim_rejected", str(exc)) from exc
    return task_view(manager, task)
