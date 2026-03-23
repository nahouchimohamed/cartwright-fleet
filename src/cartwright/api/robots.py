"""Robot endpoints: who is out there, and the controls an operator needs."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from cartwright.api.auth import DISPATCH, READ
from cartwright.api.errors import ApiError
from cartwright.api.service import ServiceDep
from cartwright.api.tasks import TaskOut, task_view
from cartwright.fleet import ClaimRejected, FleetManager, RobotRecord, UnknownRobot, UnknownTask

router = APIRouter(prefix="/v1/robots", tags=["robots"])


class CapabilitiesOut(BaseModel):
    totes: int
    max_payload_kg: float
    classes: list[str]


class RobotError(BaseModel):
    type: str
    level: str
    description: str | None


class RobotOut(BaseModel):
    serial: str
    status: str
    """``idle``, ``working``, ``charging``, ``error`` or ``offline``."""
    online: bool
    node: str | None
    battery: float | None
    """Charge as a fraction between 0 and 1."""
    charging: bool
    driving: bool
    task_id: str | None
    order_id: str | None
    errors: list[RobotError]
    last_seen_s: float | None
    capabilities: CapabilitiesOut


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


def robot_view(manager: FleetManager, record: RobotRecord) -> RobotOut:
    task = manager.task_of(record.serial)
    state = record.state
    caps = record.capabilities
    return RobotOut(
        serial=record.serial,
        status=manager.robot_status(record.serial),
        online=record.online,
        node=record.node,
        battery=record.battery,
        charging=record.charging,
        driving=record.driving,
        task_id=task.id if task else None,
        order_id=state.order_id if state and not record.order_complete else None,
        errors=[
            RobotError(
                type=e.error_type, level=e.error_level.value, description=e.error_description
            )
            for e in (state.errors if state else [])
        ],
        last_seen_s=record.last_seen_s,
        capabilities=CapabilitiesOut(
            totes=caps.totes, max_payload_kg=caps.max_payload_kg, classes=sorted(caps.classes)
        ),
    )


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
