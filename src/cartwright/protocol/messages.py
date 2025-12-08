"""VDA 5050 v2.1 message models (the subset Cartwright uses).

Fields are snake_case in Python and camelCase on the wire. ``to_wire`` produces the wire form.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from cartwright.protocol.enums import BlockingType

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
