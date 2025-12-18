"""Round trips and rejection of recorded protocol messages under tests/fixtures/protocol."""

import json
from pathlib import Path

import pytest

from cartwright.protocol.codec import CodecError, decode, encode, to_envelope
from cartwright.protocol.validate import validate_order

ROOT = Path(__file__).parent / "fixtures" / "protocol"
VALID = sorted((ROOT / "valid").glob("*.json"))

MALFORMED = {
    "order_missing_nodes": "nodes: Field required",
    "order_negative_sequence": "nodes/1/sequenceId",
    "order_bad_timestamp": "timestamp: Value error, timestamp must be ISO 8601",
    "order_unknown_blocking_type": "nodes/2/actions/0/blockingType",
    "state_missing_battery": "batteryState: Field required",
    "state_bad_operating_mode": "operatingMode",
    "state_battery_over_100": "batteryState/batteryCharge",
    "connection_bad_state": "connectionState",
    "instant_actions_no_actions": "actions: Field required",
}

SEMANTIC = {
    "order_release_gap": "node 'x13y0' is released after unreleased edge 'x12y0>x13y0'",
    "order_edge_mismatch": "edge 'x11y0>x12y0' must connect 'x11y0' to 'x12y0'",
    "order_sequence_gap": "node 'x12y0' has sequenceId 5, expected 4",
    "order_missing_edge": "expected 3 edges for 4 nodes, got 2",
    "order_duplicate_action": "duplicate actionId 'act-1'",
}


def load(group: str, name: str) -> str:
    return (ROOT / group / f"{name}.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.stem)
def test_valid_fixtures_round_trip(path):
    text = path.read_text(encoding="utf-8")
    topic, message = decode(text)
    assert to_envelope(topic, message) == json.loads(text)
    assert decode(encode(topic, message)) == (topic, message)


def test_every_topic_has_a_valid_fixture():
    topics = {json.loads(path.read_text(encoding="utf-8"))["topic"] for path in VALID}
    assert topics == {"order", "instantActions", "state", "connection"}


@pytest.mark.parametrize(("name", "expected"), sorted(MALFORMED.items()))
def test_malformed_fixtures_are_rejected_with_the_field_path(name, expected):
    with pytest.raises(CodecError) as raised:
        decode(load("malformed", name))
    assert expected in str(raised.value)


@pytest.mark.parametrize(("name", "expected"), sorted(SEMANTIC.items()))
def test_semantically_invalid_orders_decode_but_fail_validation(name, expected):
    _, order = decode(load("semantic", name))
    assert expected in validate_order(order)


def test_every_invalid_fixture_is_covered():
    assert {p.stem for p in (ROOT / "malformed").glob("*.json")} == set(MALFORMED)
    assert {p.stem for p in (ROOT / "semantic").glob("*.json")} == set(SEMANTIC)


def test_recorded_orders_are_valid_and_the_update_extends_the_first():
    _, new = decode(load("valid", "order_new"))
    _, update = decode(load("valid", "order_update"))
    assert validate_order(new) == []
    assert validate_order(update, new) == []
    assert validate_order(update) != []


def test_recorded_pick_action_is_hard_blocking_with_parameters():
    _, new = decode(load("valid", "order_new"))
    action = new.nodes[2].actions[0]
    assert (action.action_type, action.blocking_type.value) == ("pick", "HARD")
    assert action.parameter("sku") == "SKU-1001"
    assert action.parameter("qty") == 2
