import io
import json

import pytest

from cartwright.logging import configure_logging, current_context, get_logger, log_context


@pytest.fixture
def stream():
    buffer = io.StringIO()
    configure_logging("DEBUG", "json", buffer)
    yield buffer
    configure_logging("INFO", "json", io.StringIO())


def records(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_json_line_has_core_fields(stream):
    get_logger("test").info("hello %s", "world")
    (record,) = records(stream)
    assert record["msg"] == "hello world"
    assert record["level"] == "INFO"
    assert record["logger"] == "cartwright.test"
    assert record["ts"].endswith("+00:00")


def test_context_is_attached_and_restored(stream):
    log = get_logger("ctx")
    with log_context(request_id="r-1", robot="amr-3"):
        with log_context(task="t-9"):
            log.info("inner")
            assert current_context() == {"request_id": "r-1", "robot": "amr-3", "task": "t-9"}
        log.info("outer")
    log.info("none")
    inner, outer, none = records(stream)
    assert inner["task"] == "t-9" and inner["robot"] == "amr-3"
    assert "task" not in outer and outer["request_id"] == "r-1"
    assert "request_id" not in none
    assert current_context() == {}


def test_unknown_context_field_is_rejected():
    with pytest.raises(ValueError, match="unknown log context"):
        with log_context(colour="red"):
            pass


def test_extra_data_is_merged(stream):
    get_logger("data").info("moved", extra={"data": {"node": "x1y2", "ticks": 3}})
    (record,) = records(stream)
    assert record["node"] == "x1y2" and record["ticks"] == 3


def test_exceptions_are_serialised(stream):
    log = get_logger("err")
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        log.exception("failed")
    (record,) = records(stream)
    assert "RuntimeError: boom" in record["exc"]


def test_level_filters_records():
    buffer = io.StringIO()
    configure_logging("WARNING", "json", buffer)
    get_logger("lvl").info("quiet")
    get_logger("lvl").warning("loud")
    assert [r["msg"] for r in records(buffer)] == ["loud"]
    configure_logging("INFO", "json", io.StringIO())


def test_text_format_includes_context():
    buffer = io.StringIO()
    configure_logging("INFO", "text", buffer)
    with log_context(robot="amr-1"):
        get_logger("txt").info("ready")
    assert "ready" in buffer.getvalue()
    assert "[robot=amr-1]" in buffer.getvalue()
    configure_logging("INFO", "json", io.StringIO())


def test_configure_is_idempotent():
    first = io.StringIO()
    second = io.StringIO()
    configure_logging("INFO", "json", first)
    configure_logging("INFO", "json", second)
    get_logger("dup").info("once")
    assert first.getvalue() == ""
    assert len(second.getvalue().splitlines()) == 1
    configure_logging("INFO", "json", io.StringIO())
