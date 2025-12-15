"""VDA 5050 v2.1 message models (the subset Cartwright uses).

Fields are snake_case in Python and camelCase on the wire. ``to_wire`` produces the wire form.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from cartwright.protocol.enums import (
    ActionStatus,
    BlockingType,
    ConnectionState,
    ErrorLevel,
    EStop,
    OperatingMode,
)

PROTOCOL_VERSION = "2.1.0"


class VdaModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")

    def to_wire(self) -> dict[str, Any]:
        """JSON-ready dict with camelCase keys and no null fields."""
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


class ActionParameter(VdaModel):
    key: str
    value: str | int | float | bool | list[Any] | dict[str, Any]


class Action(VdaModel):
    action_type: str
    action_id: str
    action_description: str | None = None
    blocking_type: BlockingType
    action_parameters: list[ActionParameter] = Field(default_factory=list)

    def parameter(self, key: str) -> Any | None:
        for parameter in self.action_parameters:
            if parameter.key == key:
                return parameter.value
        return None


class NodePosition(VdaModel):
    x: float
    y: float
    theta: float | None = None
    allowed_deviation_xy: float | None = Field(default=None, alias="allowedDeviationXY", ge=0)
    allowed_deviation_theta: float | None = Field(default=None, ge=0)
    map_id: str
    map_description: str | None = None


class Node(VdaModel):
    node_id: str
    sequence_id: int = Field(ge=0)
    node_description: str | None = None
    released: bool
    node_position: NodePosition | None = None
    actions: list[Action] = Field(default_factory=list)


class Edge(VdaModel):
    edge_id: str
    sequence_id: int = Field(ge=0)
    edge_description: str | None = None
    released: bool
    start_node_id: str
    end_node_id: str
    max_speed: float | None = Field(default=None, ge=0)
    actions: list[Action] = Field(default_factory=list)


class Header(VdaModel):
    header_id: int = Field(ge=0)
    timestamp: str
    version: str = PROTOCOL_VERSION
    manufacturer: str
    serial_number: str

    @field_validator("timestamp")
    @classmethod
    def _iso_timestamp(cls, value: str) -> str:
        try:
            datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("timestamp must be ISO 8601") from exc
        return value


class Order(Header):
    order_id: str
    order_update_id: int = Field(ge=0)
    zone_set_id: str | None = None
    nodes: list[Node] = Field(min_length=1)
    edges: list[Edge] = Field(default_factory=list)


class NodeState(VdaModel):
    node_id: str
    sequence_id: int = Field(ge=0)
    node_description: str | None = None
    node_position: NodePosition | None = None
    released: bool


class EdgeState(VdaModel):
    edge_id: str
    sequence_id: int = Field(ge=0)
    edge_description: str | None = None
    released: bool


class AgvPosition(VdaModel):
    position_initialized: bool
    localization_score: float | None = Field(default=None, ge=0, le=1)
    deviation_range: float | None = Field(default=None, ge=0)
    x: float
    y: float
    theta: float
    map_id: str
    map_description: str | None = None


class ActionState(VdaModel):
    action_id: str
    action_type: str | None = None
    action_description: str | None = None
    action_status: ActionStatus
    result_description: str | None = None


class BatteryState(VdaModel):
    """``battery_charge`` is a percentage on the wire (0 to 100)."""

    battery_charge: float = Field(ge=0, le=100)
    battery_voltage: float | None = None
    battery_health: float | None = Field(default=None, ge=0, le=100)
    charging: bool
    reach: int | None = Field(default=None, ge=0)


class ErrorReference(VdaModel):
    reference_key: str
    reference_value: str


class ErrorEntry(VdaModel):
    error_type: str
    error_references: list[ErrorReference] = Field(default_factory=list)
    error_description: str | None = None
    error_level: ErrorLevel

    def reference(self, key: str) -> str | None:
        for item in self.error_references:
            if item.reference_key == key:
                return item.reference_value
        return None


class SafetyState(VdaModel):
    e_stop: EStop
    field_violation: bool


class State(Header):
    order_id: str
    order_update_id: int = Field(ge=0)
    zone_set_id: str | None = None
    last_node_id: str
    last_node_sequence_id: int = Field(ge=0)
    node_states: list[NodeState]
    edge_states: list[EdgeState]
    driving: bool
    paused: bool | None = None
    new_base_request: bool | None = None
    distance_since_last_node: float | None = Field(default=None, ge=0)
    operating_mode: OperatingMode
    action_states: list[ActionState]
    battery_state: BatteryState
    errors: list[ErrorEntry]
    safety_state: SafetyState
    agv_position: AgvPosition | None = None


class Connection(Header):
    connection_state: ConnectionState


class InstantActions(Header):
    actions: list[Action]
