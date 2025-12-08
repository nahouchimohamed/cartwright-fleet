import pytest
from pydantic import ValidationError

from cartwright.protocol.enums import BlockingType
from cartwright.protocol.messages import (
    PROTOCOL_VERSION,
    Action,
    ActionParameter,
    Edge,
    Node,
    NodePosition,
    Order,
)

STAMP = "2026-03-02T09:30:00.250Z"


def position(x=1.0, y=2.0):
    return NodePosition(x=x, y=y, theta=0.0, map_id="demo-dc")


def make_order(**overrides):
    values = {
        "header_id": 7,
        "timestamp": STAMP,
        "manufacturer": "acme",
        "serial_number": "amr-1",
        "order_id": "o-1",
        "order_update_id": 0,
        "nodes": [
            Node(node_id="x0y0", sequence_id=0, released=True, node_position=position()),
            Node(node_id="x1y0", sequence_id=2, released=False, node_position=position(2.0)),
        ],
        "edges": [
            Edge(
                edge_id="e1",
                sequence_id=1,
                released=False,
                start_node_id="x0y0",
                end_node_id="x1y0",
                max_speed=1.5,
            )
        ],
    }
    values.update(overrides)
    return Order(**values)


def test_wire_form_uses_camel_case_and_drops_nulls():
    wire = make_order().to_wire()
    assert wire["headerId"] == 7
    assert wire["serialNumber"] == "amr-1"
    assert wire["orderUpdateId"] == 0
    assert wire["version"] == PROTOCOL_VERSION
    assert wire["nodes"][0]["nodePosition"]["mapId"] == "demo-dc"
    assert wire["edges"][0]["startNodeId"] == "x0y0"
    assert "zoneSetId" not in wire
    assert "actions" in wire["nodes"][0]


def test_allowed_deviation_keeps_the_spec_spelling():
    pos = NodePosition(x=0, y=0, map_id="m", allowed_deviation_xy=0.5)
    assert pos.to_wire()["allowedDeviationXY"] == 0.5
    assert NodePosition.model_validate({"x": 0, "y": 0, "mapId": "m", "allowedDeviationXY": 0.1})


def test_wire_round_trip_is_lossless():
    order = make_order()
    assert Order.model_validate(order.to_wire()) == order


def test_python_field_names_are_accepted_when_parsing():
    order = make_order()
    assert Order.model_validate(order.model_dump()) == order


def test_actions_carry_blocking_type_and_parameters():
    action = Action(
        action_type="pick",
        action_id="a-1",
        blocking_type=BlockingType.HARD,
        action_parameters=[
            ActionParameter(key="sku", value="SKU-9"),
            ActionParameter(key="qty", value=3),
        ],
    )
    node = Node(node_id="x0y0", sequence_id=0, released=True, actions=[action])
    wire = node.to_wire()
    assert wire["actions"][0]["blockingType"] == "HARD"
    assert wire["actions"][0]["actionParameters"][1] == {"key": "qty", "value": 3}
    assert action.parameter("sku") == "SKU-9"
    assert action.parameter("missing") is None


def test_negative_sequence_id_is_rejected():
    with pytest.raises(ValidationError):
        Node(node_id="x0y0", sequence_id=-1, released=True)


def test_order_needs_at_least_one_node():
    with pytest.raises(ValidationError):
        make_order(nodes=[])


def test_timestamp_must_be_iso_8601():
    with pytest.raises(ValidationError, match="ISO 8601"):
        make_order(timestamp="yesterday")


def test_unknown_fields_are_ignored():
    wire = make_order().to_wire() | {"vendorExtension": {"a": 1}}
    assert Order.model_validate(wire) == make_order()


def test_unknown_blocking_type_is_rejected():
    with pytest.raises(ValidationError):
        Action(action_type="pick", action_id="a", blocking_type="MAYBE")
