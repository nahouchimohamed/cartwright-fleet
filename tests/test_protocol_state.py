import copy

import pytest
from pydantic import ValidationError

from cartwright.protocol.enums import (
    ActionStatus,
    ConnectionState,
    ErrorLevel,
    EStop,
    InstantActionType,
    OperatingMode,
)
from cartwright.protocol.messages import Connection, InstantActions, State

STATE = {
    "headerId": 42,
    "timestamp": "2026-03-02T09:30:01.000Z",
    "version": "2.1.0",
    "manufacturer": "acme",
    "serialNumber": "amr-1",
    "orderId": "o-1",
    "orderUpdateId": 2,
    "lastNodeId": "x3y0",
    "lastNodeSequenceId": 6,
    "nodeStates": [
        {"nodeId": "x4y0", "sequenceId": 8, "released": True},
        {"nodeId": "x5y0", "sequenceId": 10, "released": False},
    ],
    "edgeStates": [
        {"edgeId": "x3y0>x4y0", "sequenceId": 7, "released": True},
        {"edgeId": "x4y0>x5y0", "sequenceId": 9, "released": False},
    ],
    "driving": True,
    "operatingMode": "AUTOMATIC",
    "actionStates": [{"actionId": "a-1", "actionType": "pick", "actionStatus": "WAITING"}],
    "batteryState": {"batteryCharge": 87.5, "charging": False},
    "errors": [
        {
            "errorType": "obstacle",
            "errorReferences": [{"referenceKey": "nodeId", "referenceValue": "x4y0"}],
            "errorLevel": "WARNING",
        }
    ],
    "safetyState": {"eStop": "NONE", "fieldViolation": False},
    "agvPosition": {
        "positionInitialized": True,
        "x": 3.0,
        "y": 0.0,
        "theta": 0.0,
        "mapId": "demo-dc",
    },
}


def test_state_parses_the_spec_field_names():
    state = State.model_validate(STATE)
    assert state.last_node_sequence_id == 6
    assert state.operating_mode is OperatingMode.AUTOMATIC
    assert state.action_states[0].action_status is ActionStatus.WAITING
    assert state.battery_state.battery_charge == 87.5
    assert state.safety_state.e_stop is EStop.NONE
    assert state.agv_position.map_id == "demo-dc"


def test_state_round_trips_to_the_same_wire_form():
    assert State.model_validate(STATE).to_wire() == STATE


def test_error_references_can_be_looked_up_by_key():
    error = State.model_validate(STATE).errors[0]
    assert error.error_level is ErrorLevel.WARNING
    assert error.reference("nodeId") == "x4y0"
    assert error.reference("other") is None


def test_optional_state_fields_default_to_none():
    state = State.model_validate(STATE)
    assert state.paused is None
    assert state.new_base_request is None
    assert state.zone_set_id is None


@pytest.mark.parametrize(
    "path",
    ["batteryState", "safetyState", "operatingMode", "lastNodeId", "nodeStates", "errors"],
)
def test_required_state_fields(path):
    wire = copy.deepcopy(STATE)
    del wire[path]
    with pytest.raises(ValidationError):
        State.model_validate(wire)


def test_unknown_operating_mode_is_rejected():
    wire = copy.deepcopy(STATE) | {"operatingMode": "AUTONOMOUS"}
    with pytest.raises(ValidationError):
        State.model_validate(wire)


@pytest.mark.parametrize("charge", [-1, 100.5])
def test_battery_charge_is_a_percentage(charge):
    wire = copy.deepcopy(STATE)
    wire["batteryState"]["batteryCharge"] = charge
    with pytest.raises(ValidationError):
        State.model_validate(wire)


def test_localization_score_is_a_fraction():
    wire = copy.deepcopy(STATE)
    wire["agvPosition"]["localizationScore"] = 1.5
    with pytest.raises(ValidationError):
        State.model_validate(wire)


def test_connection_states():
    wire = {
        "headerId": 1,
        "timestamp": "2026-03-02T09:30:00Z",
        "version": "2.1.0",
        "manufacturer": "acme",
        "serialNumber": "amr-1",
        "connectionState": "ONLINE",
    }
    assert Connection.model_validate(wire).connection_state is ConnectionState.ONLINE
    with pytest.raises(ValidationError):
        Connection.model_validate(wire | {"connectionState": "SLEEPING"})


def test_instant_actions_carry_typed_actions():
    wire = {
        "headerId": 9,
        "timestamp": "2026-03-02T09:30:00Z",
        "manufacturer": "acme",
        "serialNumber": "amr-1",
        "actions": [
            {
                "actionType": "confirmPick",
                "actionId": "c-1",
                "blockingType": "NONE",
                "actionParameters": [{"key": "actionId", "value": "a-1"}],
            }
        ],
    }
    message = InstantActions.model_validate(wire)
    assert message.version == "2.1.0"
    assert message.actions[0].action_type == InstantActionType.CONFIRM_PICK
    assert message.actions[0].parameter("actionId") == "a-1"
    assert InstantActions.model_validate(message.to_wire()) == message


def test_instant_actions_require_an_action_list():
    with pytest.raises(ValidationError):
        InstantActions.model_validate(
            {
                "headerId": 1,
                "timestamp": "2026-03-02T09:30:00Z",
                "manufacturer": "a",
                "serialNumber": "b",
            }
        )
