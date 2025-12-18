from datetime import UTC, datetime

import pytest

from builders import make_order
from cartwright.protocol.enums import Topic
from cartwright.protocol.headers import HeaderCounter, format_timestamp, parse_timestamp
from cartwright.protocol.messages import Header

EPOCH = datetime(2026, 3, 2, 9, 30, tzinfo=UTC).timestamp()


def test_timestamp_has_millisecond_precision_and_zulu_suffix():
    assert format_timestamp(0) == "1970-01-01T00:00:00.000Z"
    assert format_timestamp(EPOCH + 0.25) == "2026-03-02T09:30:00.250Z"
    assert format_timestamp(EPOCH + 0.9996) == "2026-03-02T09:30:00.999Z"


def test_timestamps_survive_a_round_trip():
    assert parse_timestamp(format_timestamp(EPOCH + 12.5)) == pytest.approx(EPOCH + 12.5)


def test_parse_timestamp_reads_offsets_and_assumes_utc_when_missing():
    assert parse_timestamp("2026-03-02T10:30:00+01:00") == EPOCH
    assert parse_timestamp("2026-03-02T09:30:00") == EPOCH
    assert parse_timestamp("2026-03-02T09:30:00Z") == EPOCH


def test_formatted_timestamps_are_valid_header_timestamps():
    header = Header(
        header_id=0,
        timestamp=format_timestamp(EPOCH),
        manufacturer="acme",
        serial_number="amr-1",
    )
    assert header.timestamp.endswith("Z")


def test_counter_starts_at_zero_and_increments():
    counter = HeaderCounter()
    assert [counter.next("amr-1", Topic.ORDER) for _ in range(3)] == [0, 1, 2]


def test_counters_are_independent_per_robot_and_topic():
    counter = HeaderCounter()
    counter.next("amr-1", Topic.ORDER)
    counter.next("amr-1", Topic.ORDER)
    assert counter.next("amr-2", Topic.ORDER) == 0
    assert counter.next("amr-1", Topic.INSTANT_ACTIONS) == 0
    assert counter.next("amr-1", Topic.ORDER) == 2


def test_peek_does_not_advance():
    counter = HeaderCounter()
    assert counter.peek("amr-1", "order") == 0
    counter.next("amr-1", "order")
    assert counter.peek("amr-1", Topic.ORDER) == 1
    assert counter.peek("amr-1", Topic.ORDER) == 1


def test_topic_names_and_enum_members_share_a_counter():
    counter = HeaderCounter()
    counter.next("amr-1", "order")
    assert counter.next("amr-1", Topic.ORDER) == 1


def test_builder_orders_use_valid_timestamps():
    assert make_order(["a", "b"], released=1).timestamp.endswith("Z")
