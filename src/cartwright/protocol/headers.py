"""Header helpers: timestamps and per-topic header counters."""

from __future__ import annotations

from datetime import UTC, datetime

from cartwright.protocol.enums import Topic


def format_timestamp(epoch_s: float) -> str:
    """ISO 8601 in UTC with millisecond precision, e.g. ``2026-03-02T09:30:00.250Z``."""
    moment = datetime.fromtimestamp(epoch_s, tz=UTC)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{moment.microsecond // 1000:03d}Z"


def parse_timestamp(text: str) -> float:
    """Epoch seconds for an ISO 8601 timestamp; a missing zone is read as UTC."""
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


class HeaderCounter:
    """``headerId`` counts up per robot and topic, starting at 0."""

    def __init__(self) -> None:
        self._next: dict[tuple[str, str], int] = {}

    def next(self, serial: str, topic: Topic | str) -> int:
        key = (serial, str(topic))
        value = self._next.get(key, 0)
        self._next[key] = value + 1
        return value

    def peek(self, serial: str, topic: Topic | str) -> int:
        return self._next.get((serial, str(topic)), 0)
