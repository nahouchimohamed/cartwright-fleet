"""Helpers for talking to a simulated robot the way the manager does."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from cartwright.protocol.enums import ActionStatus, BlockingType, Topic
from cartwright.protocol.messages import (
    Action,
    ActionParameter,
    Connection,
    InstantActions,
    Order,
    State,
)
from cartwright.sim import SimRobot, Uplink


def send_order(robot: SimRobot, order: Order, now_s: float = 0.0) -> None:
    robot.receive(Topic.ORDER, order.to_wire(), now_s)


def instant(
    robot: SimRobot, action_type: str, now_s: float = 0.0, *, action_id: str = "i-1", **params: Any
) -> None:
    action = Action(
        action_type=action_type,
        action_id=action_id,
        blocking_type=BlockingType.NONE,
        action_parameters=[ActionParameter(key=k, value=v) for k, v in params.items()],
    )
    message = InstantActions(
        header_id=0,
        timestamp="2026-03-02T09:30:00.000Z",
        manufacturer="cartwright",
        serial_number=robot.serial,
        actions=[action],
    )
    robot.receive(Topic.INSTANT_ACTIONS, message.to_wire(), now_s)


def states_of(uplinks: Iterable[Uplink]) -> list[State]:
    return [State.model_validate(u.payload) for u in uplinks if u.topic is Topic.STATE]


def connections_of(uplinks: Iterable[Uplink]) -> list[Connection]:
    return [Connection.model_validate(u.payload) for u in uplinks if u.topic is Topic.CONNECTION]


def run(robot: SimRobot, ticks: int = 1, start_s: float = 1.0) -> list[State]:
    """Step ``ticks`` times and return the state published at every step."""
    collected: list[State] = []
    for tick in range(ticks):
        collected.extend(states_of(robot.step(start_s + tick)))
    return collected


def errors_of(state: State) -> list[str]:
    return [e.error_type for e in state.errors]


def status_of(state: State, action_id: str) -> ActionStatus | None:
    for item in state.action_states:
        if item.action_id == action_id:
            return item.action_status
    return None
