import copy
import json

import pytest

from builders import STATE_WIRE, make_order
from cartwright.protocol.codec import (
    MODELS,
    CodecError,
    decode,
    encode,
    from_envelope,
    parse_payload,
    to_envelope,
)
from cartwright.protocol.enums import Topic
from cartwright.protocol.messages import Connection, InstantActions, Order, State


def test_encode_wraps_the_payload_in_an_envelope():
    order = make_order(["a", "b", "c"], released=2)
    envelope = json.loads(encode(Topic.ORDER, order))
    assert list(envelope) == ["topic", "payload"]
    assert envelope["topic"] == "order"
    assert envelope["payload"]["orderId"] == "o-1"


def test_encoding_is_compact_and_stable():
    state = State.model_validate(STATE_WIRE)
    text = encode("state", state)
    assert " " not in text
    assert text == encode(Topic.STATE, State.model_validate(STATE_WIRE))


def test_decode_returns_topic_and_model():
    state = State.model_validate(STATE_WIRE)
    topic, message = decode(encode(Topic.STATE, state))
    assert topic is Topic.STATE
    assert message == state


def test_decode_accepts_bytes():
    order = make_order(["a", "b"], released=1)
    topic, message = decode(encode(Topic.ORDER, order).encode())
    assert topic is Topic.ORDER
    assert message == order


@pytest.mark.parametrize(
    ("topic", "model"),
    [
        ("order", Order),
        ("instantActions", InstantActions),
        ("state", State),
        ("connection", Connection),
    ],
)
def test_every_topic_maps_to_its_model(topic, model):
    assert MODELS[Topic(topic)] is model
    with pytest.raises(CodecError) as raised:
        parse_payload(topic, {})
    assert raised.value.errors


def test_encode_rejects_the_wrong_message_type():
    with pytest.raises(TypeError, match="topic 'state' carries State, not Order"):
        encode(Topic.STATE, make_order(["a"], released=1))


def test_unknown_topics_are_rejected():
    with pytest.raises(CodecError, match="unknown topic 'visualization'"):
        from_envelope({"topic": "visualization", "payload": {}})


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{not json", "invalid JSON"),
        ("[1, 2]", "envelope must be a JSON object"),
        ('{"payload": {}}', "missing 'topic'"),
        ('{"topic": 4, "payload": {}}', "missing 'topic'"),
        ('{"topic": "state"}', "missing 'payload'"),
        ('{"topic": "state", "payload": []}', "missing 'payload'"),
        ('{"topic": "state", "payload": {"headerId": NaN}}', "NaN is not valid JSON"),
    ],
)
def test_malformed_envelopes(text, message):
    with pytest.raises(CodecError, match=message):
        decode(text)


def test_payload_errors_name_the_offending_fields():
    wire = copy.deepcopy(STATE_WIRE)
    del wire["batteryState"]
    wire["operatingMode"] = "AUTONOMOUS"
    with pytest.raises(CodecError) as raised:
        decode(json.dumps({"topic": "state", "payload": wire}))
    errors = raised.value.errors
    assert any(error.startswith("batteryState:") for error in errors)
    assert any(error.startswith("operatingMode:") for error in errors)
    assert str(raised.value).startswith("invalid state payload: ")


def test_to_envelope_matches_encode():
    order = make_order(["a", "b"], released=1)
    assert json.loads(encode(Topic.ORDER, order)) == to_envelope(Topic.ORDER, order)
