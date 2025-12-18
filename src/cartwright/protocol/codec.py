"""Wire codec for the WebSocket envelope ``{"topic": ..., "payload": {...}}``."""

from __future__ import annotations

import json
from typing import Any, NoReturn

from pydantic import ValidationError

from cartwright.protocol.enums import Topic
from cartwright.protocol.messages import Connection, InstantActions, Order, State, VdaModel

MODELS: dict[Topic, type[VdaModel]] = {
    Topic.ORDER: Order,
    Topic.INSTANT_ACTIONS: InstantActions,
    Topic.STATE: State,
    Topic.CONNECTION: Connection,
}


class CodecError(ValueError):
    """A message could not be decoded; ``errors`` lists field-level problems."""

    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or []


def to_envelope(topic: Topic | str, message: VdaModel) -> dict[str, Any]:
    topic = Topic(topic)
    expected = MODELS[topic]
    if not isinstance(message, expected):
        raise TypeError(
            f"topic {topic.value!r} carries {expected.__name__}, not {type(message).__name__}"
        )
    return {"topic": topic.value, "payload": message.to_wire()}


def encode(topic: Topic | str, message: VdaModel) -> str:
    return json.dumps(to_envelope(topic, message), separators=(",", ":"), allow_nan=False)


def parse_payload(topic: Topic | str, payload: Any) -> VdaModel:
    try:
        resolved = Topic(topic)
    except ValueError:
        raise CodecError(f"unknown topic {topic!r}") from None
    try:
        return MODELS[resolved].model_validate(payload)
    except ValidationError as exc:
        errors = [_describe(item) for item in exc.errors()]
        raise CodecError(f"invalid {resolved.value} payload: {'; '.join(errors)}", errors) from exc


def from_envelope(envelope: Any) -> tuple[Topic, VdaModel]:
    if not isinstance(envelope, dict):
        raise CodecError("envelope must be a JSON object")
    topic = envelope.get("topic")
    if not isinstance(topic, str):
        raise CodecError("envelope is missing 'topic'")
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        raise CodecError("envelope is missing 'payload'")
    message = parse_payload(topic, payload)
    return Topic(topic), message


def decode(text: str | bytes) -> tuple[Topic, VdaModel]:
    try:
        envelope = json.loads(text, parse_constant=_reject_constant)
    except ValueError as exc:
        raise CodecError(f"invalid JSON: {exc}") from exc
    return from_envelope(envelope)


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not valid JSON")


def _describe(item: Any) -> str:
    where = "/".join(str(part) for part in item["loc"])
    return f"{where}: {item['msg']}" if where else str(item["msg"])
