import pytest

from builders import make_state
from cartwright.allocation import Capabilities
from cartwright.fleet import RobotRegistry, UnknownRobot
from cartwright.protocol.enums import ConnectionState
from cartwright.protocol.messages import Connection

FATAL = {"errorType": "motor", "errorLevel": "FATAL"}
WARNING = {"errorType": "obstacle", "errorLevel": "WARNING"}


def connection(state, serial="amr-1", header_id=0, at="2026-03-02T09:30:00.000Z"):
    return Connection(
        header_id=header_id,
        timestamp=at,
        manufacturer="acme",
        serial_number=serial,
        connection_state=state,
    )


@pytest.fixture
def registry():
    return RobotRegistry(heartbeat_timeout_s=10.0)


def test_timeout_must_be_positive():
    with pytest.raises(ValueError, match="heartbeat_timeout_s"):
        RobotRegistry(heartbeat_timeout_s=0)


def test_register_declares_a_robot_with_capabilities(registry):
    caps = Capabilities.of(totes=2)
    record = registry.register("amr-1", caps)
    assert record.capabilities is caps
    assert "amr-1" in registry
    assert not record.online
    assert record.node is None


def test_registering_again_keeps_the_record_and_updates_capabilities(registry):
    first = registry.register("amr-1")
    second = registry.register("amr-1", Capabilities.of(max_payload_kg=80))
    assert first is second
    assert second.capabilities.max_payload_kg == 80


def test_ensure_creates_robots_with_default_capabilities(registry):
    record = registry.ensure("amr-7")
    assert record.capabilities == Capabilities()
    assert registry.ensure("amr-7") is record


def test_require_raises_for_unknown_robots(registry):
    with pytest.raises(UnknownRobot):
        registry.require("ghost")
    assert registry.get("ghost") is None


def test_serials_and_records_are_sorted(registry):
    for serial in ("amr-3", "amr-1", "amr-2"):
        registry.ensure(serial)
    assert registry.serials() == ["amr-1", "amr-2", "amr-3"]
    assert [r.serial for r in registry.records()] == registry.serials()
    assert len(registry) == 3


def test_connection_message_brings_a_robot_online_and_offline(registry):
    assert registry.apply_connection("amr-1", connection(ConnectionState.ONLINE), 1.0) is True
    assert registry.require("amr-1").online
    assert registry.apply_connection("amr-1", connection(ConnectionState.ONLINE), 2.0) is False
    assert registry.apply_connection("amr-1", connection(ConnectionState.OFFLINE), 3.0) is True
    assert not registry.require("amr-1").online


def test_connection_broken_counts_as_offline(registry):
    registry.apply_connection("amr-1", connection(ConnectionState.ONLINE), 1.0)
    registry.apply_connection("amr-1", connection(ConnectionState.CONNECTIONBROKEN), 2.0)
    assert not registry.require("amr-1").online


def test_a_state_without_a_connection_message_proves_the_robot_is_there(registry):
    registry.apply_state("amr-1", make_state(), 1.0)
    assert registry.require("amr-1").online


def test_a_state_does_not_override_an_explicit_offline(registry):
    registry.apply_connection("amr-1", connection(ConnectionState.OFFLINE), 1.0)
    registry.apply_state("amr-1", make_state(at_s=1.0), 1.0)
    assert not registry.require("amr-1").online


def test_state_updates_report_the_previous_state(registry):
    first = make_state(at_s=1.0, header_id=0, node="x1y0")
    second = make_state(at_s=2.0, header_id=1, node="x2y0")
    one = registry.apply_state("amr-1", first, 1.0)
    two = registry.apply_state("amr-1", second, 2.0)
    assert one.previous is None and not one.stale
    assert two.previous is first and not two.stale
    assert registry.require("amr-1").node == "x2y0"


def test_duplicate_and_older_states_are_stale(registry):
    newer = make_state(at_s=5.0, header_id=4, node="x5y0")
    registry.apply_state("amr-1", newer, 5.0)
    duplicate = registry.apply_state("amr-1", newer, 5.1)
    older = registry.apply_state("amr-1", make_state(at_s=4.0, header_id=3, node="x4y0"), 5.2)
    assert duplicate.stale and older.stale
    assert registry.require("amr-1").node == "x5y0"


def test_a_restarted_robot_is_accepted_even_though_header_ids_reset(registry):
    registry.apply_state("amr-1", make_state(at_s=5.0, header_id=40), 5.0)
    restarted = registry.apply_state("amr-1", make_state(at_s=9.0, header_id=0, node="x9y0"), 9.0)
    assert not restarted.stale
    assert registry.require("amr-1").node == "x9y0"


def test_stale_messages_still_count_as_a_heartbeat(registry):
    registry.apply_state("amr-1", make_state(at_s=5.0, header_id=4), 5.0)
    registry.apply_state("amr-1", make_state(at_s=4.0, header_id=3), 14.0)
    assert registry.sweep(20.0) == []


def test_sweep_reports_each_lost_robot_once(registry):
    registry.apply_state("amr-1", make_state("amr-1"), 0.0)
    registry.apply_state("amr-2", make_state("amr-2"), 8.0)
    assert registry.sweep(10.0) == []
    assert registry.sweep(10.5) == ["amr-1"]
    assert registry.sweep(11.0) == []
    assert not registry.require("amr-1").online
    assert registry.require("amr-2").online
    assert registry.sweep(19.0) == ["amr-2"]


def test_a_silent_robot_comes_back_on_its_next_message(registry):
    registry.apply_state("amr-1", make_state(at_s=0.0, header_id=0), 0.0)
    registry.sweep(30.0)
    assert not registry.require("amr-1").online
    registry.apply_state("amr-1", make_state(at_s=31.0, header_id=1), 31.0)
    assert registry.require("amr-1").online
    assert registry.sweep(32.0) == []


def test_a_robot_that_went_offline_by_itself_is_not_reported_as_lost(registry):
    registry.apply_connection("amr-1", connection(ConnectionState.ONLINE), 0.0)
    registry.apply_connection("amr-1", connection(ConnectionState.OFFLINE), 1.0)
    assert registry.sweep(60.0) == []


def test_robots_that_never_spoke_are_never_lost(registry):
    registry.register("amr-1")
    assert registry.sweep(1000.0) == []


def test_online_lists_only_robots_that_are_there(registry):
    registry.apply_state("amr-1", make_state("amr-1"), 0.0)
    registry.apply_state("amr-2", make_state("amr-2"), 20.0)
    registry.register("amr-3")
    registry.sweep(20.0)
    assert [r.serial for r in registry.online()] == ["amr-2"]


def test_battery_is_a_fraction_and_flags_follow_the_state(registry):
    state = make_state(battery=62.5, charging=True, errors=[WARNING], mode="AUTOMATIC")
    record = registry.apply_state("amr-1", state, 0.0).record
    assert record.battery == pytest.approx(0.625)
    assert record.charging and record.automatic and not record.fatal_error


def test_fatal_errors_and_manual_mode_are_visible(registry):
    record = registry.apply_state("amr-1", make_state(errors=[WARNING, FATAL]), 0.0).record
    assert record.fatal_error
    manual = registry.apply_state("amr-1", make_state(at_s=1.0, header_id=1, mode="MANUAL"), 1.0)
    assert not manual.record.automatic and not manual.record.fatal_error


def test_order_complete_needs_no_nodes_edges_or_open_actions(registry):
    idle = registry.apply_state("amr-1", make_state(), 0.0).record
    assert idle.order_complete
    nodes = [{"nodeId": "x1y0", "sequenceId": 2, "released": True}]
    busy = make_state(at_s=1.0, header_id=1, nodes=nodes)
    assert not registry.apply_state("amr-1", busy, 1.0).record.order_complete
    pending = make_state(
        at_s=2.0,
        header_id=2,
        actions=[{"actionId": "a-1", "actionType": "pick", "actionStatus": "RUNNING"}],
    )
    assert not registry.apply_state("amr-1", pending, 2.0).record.order_complete
    done = make_state(
        at_s=3.0,
        header_id=3,
        actions=[{"actionId": "a-1", "actionType": "pick", "actionStatus": "FINISHED"}],
    )
    assert registry.apply_state("amr-1", done, 3.0).record.order_complete


def test_view_feeds_the_allocator(registry):
    registry.register("amr-1", Capabilities.of(totes=2))
    record = registry.apply_state("amr-1", make_state(node="x4y0", battery=50.0), 0.0).record
    view = record.view()
    assert (view.serial, view.node, view.battery) == ("amr-1", "x4y0", 0.5)
    assert view.capabilities.totes == 2
    assert view.automatic and not view.fatal_error


def test_view_needs_a_reported_state(registry):
    with pytest.raises(ValueError, match="has not reported"):
        registry.register("amr-1").view()
