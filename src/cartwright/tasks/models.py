"""Task, stop and lifecycle models."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_PRIORITY = 9
"""Tasks run at priority 0 to 9, and a higher priority wins a contested lock."""


class TaskKind(StrEnum):
    PICK_ASSIST = "PICK_ASSIST"
    TRANSPORT = "TRANSPORT"
    CHARGE = "CHARGE"
    PARK = "PARK"


class TaskState(StrEnum):
    QUEUED = "QUEUED"
    ASSIGNED = "ASSIGNED"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class StopAction(StrEnum):
    MOVE = "move"
    PICK = "pick"
    LOAD = "load"
    UNLOAD = "unload"


TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    TaskState.QUEUED: frozenset({TaskState.ASSIGNED, TaskState.CANCELLED}),
    TaskState.ASSIGNED: frozenset(
        {TaskState.IN_PROGRESS, TaskState.QUEUED, TaskState.FAILED, TaskState.CANCELLED}
    ),
    TaskState.IN_PROGRESS: frozenset(
        {TaskState.DONE, TaskState.QUEUED, TaskState.FAILED, TaskState.CANCELLED}
    ),
    TaskState.DONE: frozenset(),
    TaskState.FAILED: frozenset(),
    TaskState.CANCELLED: frozenset(),
}
TERMINAL_STATES = frozenset({TaskState.DONE, TaskState.FAILED, TaskState.CANCELLED})


class TransitionError(ValueError):
    pass


class Stop(BaseModel):
    """A place the robot has to visit. ``location`` is a node id or a station name."""

    location: str = Field(min_length=1)
    action: StopAction = StopAction.MOVE
    sku: str | None = None
    qty: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _pick_needs_item(self) -> Stop:
        if self.action is StopAction.PICK and (not self.sku or self.qty is None):
            raise ValueError("a pick stop needs sku and qty")
        return self


class Requirements(BaseModel):
    """What a robot must offer to take the task."""

    totes: int = Field(default=1, ge=1)
    payload_kg: float = Field(default=0.0, ge=0)
    classes: list[str] = Field(default_factory=list)

    @field_validator("classes")
    @classmethod
    def _unique_sorted(cls, value: list[str]) -> list[str]:
        return sorted(set(value))


class Task(BaseModel):
    id: str = ""
    kind: TaskKind
    stops: list[Stop] = Field(min_length=1)
    priority: int = Field(default=5, ge=0, le=MAX_PRIORITY)
    external_ref: str | None = None
    requirements: Requirements = Field(default_factory=Requirements)
    state: TaskState = TaskState.QUEUED
    robot: str | None = None
    stop_index: int = Field(default=0, ge=0)
    created_at_s: float = 0.0
    updated_at_s: float = 0.0
    finished_at_s: float | None = None
    failure_reason: str | None = None
    auto: bool = False
    """Created by the manager itself (charging, parking), not submitted by a client."""

    @model_validator(mode="after")
    def _stops_match_kind(self) -> Task:
        actions = [stop.action for stop in self.stops]
        expected = _SHAPES[self.kind](len(actions))
        if actions != expected:
            raise ValueError(
                f"{self.kind.value} stops must be "
                f"{[a.value for a in expected]}, got {[a.value for a in actions]}"
            )
        return self

    # -- factories ----------------------------------------------------------------------------

    @classmethod
    def pick_assist(
        cls, picks: Iterable[tuple[str, str, int]], dropoff: str, **fields: Any
    ) -> Task:
        """Visit each ``(location, sku, qty)`` in order, then unload at ``dropoff``."""
        stops = [
            Stop(location=location, action=StopAction.PICK, sku=sku, qty=qty)
            for location, sku, qty in picks
        ]
        stops.append(Stop(location=dropoff, action=StopAction.UNLOAD))
        return cls(kind=TaskKind.PICK_ASSIST, stops=stops, **fields)

    @classmethod
    def transport(cls, pickup: str, dropoff: str, **fields: Any) -> Task:
        stops = [
            Stop(location=pickup, action=StopAction.LOAD),
            Stop(location=dropoff, action=StopAction.UNLOAD),
        ]
        return cls(kind=TaskKind.TRANSPORT, stops=stops, **fields)

    @classmethod
    def charge(cls, charger: str, **fields: Any) -> Task:
        return cls(kind=TaskKind.CHARGE, stops=[Stop(location=charger)], **fields)

    @classmethod
    def park(cls, location: str, **fields: Any) -> Task:
        return cls(kind=TaskKind.PARK, stops=[Stop(location=location)], **fields)

    # -- views --------------------------------------------------------------------------------

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    @property
    def current_stop(self) -> Stop | None:
        return self.stops[self.stop_index] if self.stop_index < len(self.stops) else None

    @property
    def goal(self) -> str:
        return self.stops[-1].location

    # -- lifecycle ----------------------------------------------------------------------------

    def transition(
        self,
        new: TaskState,
        at_s: float,
        *,
        robot: str | None = None,
        reason: str | None = None,
    ) -> TaskState:
        """Move to ``new`` and return the previous state. Invalid moves raise."""
        old = self.state
        if new not in TRANSITIONS[old]:
            raise TransitionError(
                f"task {self.id or '?'}: {old.value} -> {new.value} is not allowed"
            )
        if new is TaskState.ASSIGNED:
            if not robot:
                raise TransitionError("assigning a task needs a robot")
            self.robot = robot
        elif new is TaskState.QUEUED:
            self.robot = None
            self.stop_index = 0
        elif new is TaskState.FAILED:
            self.failure_reason = reason or "failed"
        self.state = new
        self.updated_at_s = at_s
        if new in TERMINAL_STATES:
            self.finished_at_s = at_s
        return old


def _pick_assist_shape(count: int) -> list[StopAction]:
    return [*([StopAction.PICK] * max(count - 1, 1)), StopAction.UNLOAD]


_SHAPES = {
    TaskKind.PICK_ASSIST: _pick_assist_shape,
    TaskKind.TRANSPORT: lambda count: [StopAction.LOAD, StopAction.UNLOAD],
    TaskKind.CHARGE: lambda count: [StopAction.MOVE],
    TaskKind.PARK: lambda count: [StopAction.MOVE],
}
