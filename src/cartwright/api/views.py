"""How robots and closed nodes look to API clients. Shared by the endpoints and the live feed."""

from __future__ import annotations

from pydantic import BaseModel

from cartwright.fleet import FleetManager, RobotRecord
from cartwright.traffic import Blockage


class CapabilitiesOut(BaseModel):
    totes: int
    max_payload_kg: float
    classes: list[str]


class RobotError(BaseModel):
    type: str
    level: str
    description: str | None


class StuckOut(BaseModel):
    level: str
    """``warning`` or ``critical``."""
    reason: str
    """``offline``, ``error``, ``obstacle``, ``closed_node``, ``blocked`` or ``no_progress``."""
    since_s: float
    """When the robot last made progress."""
    detail: str | None


class QuarantineOut(BaseModel):
    since_s: float
    reason: str
    """``faults`` after repeated fatal errors, ``operator`` when someone did it by hand."""
    faults: int


class RobotOut(BaseModel):
    serial: str
    status: str
    """``idle``, ``working``, ``charging``, ``error``, ``quarantined`` or ``offline``."""
    online: bool
    node: str | None
    battery: float | None
    """Charge as a fraction between 0 and 1."""
    charging: bool
    driving: bool
    task_id: str | None
    order_id: str | None
    errors: list[RobotError]
    stuck: StuckOut | None
    """Set while the robot has an order and is not getting anywhere."""
    quarantine: QuarantineOut | None
    """Set while the robot is out of service and gets no new work."""
    last_seen_s: float | None
    capabilities: CapabilitiesOut


def robot_view(manager: FleetManager, record: RobotRecord) -> RobotOut:
    task = manager.task_of(record.serial)
    state = record.state
    caps = record.capabilities
    stuck = manager.health.stuck().get(record.serial)
    quarantine = manager.quarantine.get(record.serial)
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
        stuck=(
            StuckOut(
                level=stuck.level,
                reason=stuck.reason,
                since_s=stuck.since_s,
                detail=stuck.detail,
            )
            if stuck
            else None
        ),
        quarantine=(
            QuarantineOut(
                since_s=quarantine.since_s, reason=quarantine.reason, faults=quarantine.faults
            )
            if quarantine
            else None
        ),
        last_seen_s=record.last_seen_s,
        capabilities=CapabilitiesOut(
            totes=caps.totes, max_payload_kg=caps.max_payload_kg, classes=sorted(caps.classes)
        ),
    )


class BlockOut(BaseModel):
    node: str
    source: str
    """``api`` for an operator, ``robot:<serial>`` when a robot reported an obstacle."""
    since_s: float
    expires_s: float | None


def block_view(blockage: Blockage) -> BlockOut:
    return BlockOut(
        node=blockage.node,
        source=blockage.source,
        since_s=blockage.since_s,
        expires_s=blockage.expires_s,
    )
