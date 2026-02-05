"""The message type the manager hands to its transport."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from cartwright.protocol.enums import Topic


@dataclass(frozen=True, slots=True)
class Outbound:
    """One message for one robot. ``payload`` is the wire form of the message."""

    serial: str
    topic: Topic
    payload: dict[str, Any]

    def envelope(self) -> dict[str, Any]:
        return {"topic": self.topic.value, "payload": self.payload}
