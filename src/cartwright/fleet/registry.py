"""The robots the manager knows about, what they last reported, and whether they are still there."""

from __future__ import annotations

from dataclasses import dataclass, field

from cartwright.allocation import Capabilities, RobotView
from cartwright.protocol.enums import ActionStatus, ConnectionState, ErrorLevel, OperatingMode
from cartwright.protocol.headers import parse_timestamp
from cartwright.protocol.messages import Connection, State

OPEN_ACTIONS = frozenset({ActionStatus.WAITING, ActionStatus.INITIALIZING, ActionStatus.RUNNING})


class UnknownRobot(KeyError):
    pass


@dataclass(slots=True)
class RobotRecord:
    serial: str
    capabilities: Capabilities = field(default_factory=Capabilities)
    connection: ConnectionState = ConnectionState.OFFLINE
    connection_seen: bool = False
    state: State | None = None
    first_seen_s: float | None = None
    last_seen_s: float | None = None
    timed_out: bool = False

    @property
    def online(self) -> bool:
        return self.connection is ConnectionState.ONLINE and not self.timed_out

    @property
    def node(self) -> str | None:
        return self.state.last_node_id if self.state else None

    @property
    def battery(self) -> float | None:
        """Charge as a fraction; the wire carries a percentage."""
        return self.state.battery_state.battery_charge / 100.0 if self.state else None

    @property
    def charging(self) -> bool:
        return bool(self.state and self.state.battery_state.charging)

    @property
    def driving(self) -> bool:
        return bool(self.state and self.state.driving)

    @property
    def automatic(self) -> bool:
        return bool(self.state and self.state.operating_mode is OperatingMode.AUTOMATIC)

    @property
    def fatal_error(self) -> bool:
        return bool(
            self.state and any(e.error_level is ErrorLevel.FATAL for e in self.state.errors)
        )

    @property
    def order_complete(self) -> bool:
        """True once the robot has nothing left to drive or do for its current order."""
        state = self.state
        if state is None:
            return False
        if state.node_states or state.edge_states:
            return False
        return not any(a.action_status in OPEN_ACTIONS for a in state.action_states)

    def view(self) -> RobotView:
        """What the allocator needs. Only call for robots that have reported a state."""
        if self.state is None or self.node is None or self.battery is None:
            raise ValueError(f"{self.serial} has not reported a state yet")
        return RobotView(
            serial=self.serial,
            node=self.node,
            battery=self.battery,
            capabilities=self.capabilities,
            automatic=self.automatic,
            fatal_error=self.fatal_error,
        )


@dataclass(frozen=True, slots=True)
class StateUpdate:
    record: RobotRecord
    previous: State | None
    stale: bool = False
    """True when the message was a duplicate or older than what the robot already reported."""


class RobotRegistry:
    def __init__(self, heartbeat_timeout_s: float = 10.0) -> None:
        if heartbeat_timeout_s <= 0:
            raise ValueError("heartbeat_timeout_s must be positive")
        self.heartbeat_timeout_s = heartbeat_timeout_s
        self._records: dict[str, RobotRecord] = {}

    # -- lookup -------------------------------------------------------------------------------

    def __contains__(self, serial: object) -> bool:
        return serial in self._records

    def __len__(self) -> int:
        return len(self._records)

    def get(self, serial: str) -> RobotRecord | None:
        return self._records.get(serial)

    def require(self, serial: str) -> RobotRecord:
        try:
            return self._records[serial]
        except KeyError:
            raise UnknownRobot(serial) from None

    def serials(self) -> list[str]:
        return sorted(self._records)

    def records(self) -> list[RobotRecord]:
        return [self._records[serial] for serial in self.serials()]

    def online(self) -> list[RobotRecord]:
        return [record for record in self.records() if record.online]

    # -- registration -------------------------------------------------------------------------

    def register(self, serial: str, capabilities: Capabilities | None = None) -> RobotRecord:
        """Declare a robot ahead of its first message, optionally with its capabilities."""
        record = self._records.get(serial)
        if record is None:
            record = RobotRecord(serial)
            self._records[serial] = record
        if capabilities is not None:
            record.capabilities = capabilities
        return record

    def ensure(self, serial: str) -> RobotRecord:
        """The record for ``serial``, created with default capabilities when it is new."""
        return self.register(serial)

    # -- messages -----------------------------------------------------------------------------

    def apply_connection(self, serial: str, message: Connection, now_s: float) -> bool:
        """Record a connection message. Returns True when the robot went online or offline."""
        record = self.ensure(serial)
        was_online = record.online
        self._seen(record, now_s)
        record.connection = message.connection_state
        record.connection_seen = True
        return record.online != was_online

    def apply_state(self, serial: str, state: State, now_s: float) -> StateUpdate:
        record = self.ensure(serial)
        self._seen(record, now_s)
        previous = record.state
        if previous is not None and _order_key(state) <= _order_key(previous):
            return StateUpdate(record, previous, stale=True)
        record.state = state
        if not record.connection_seen:
            record.connection = ConnectionState.ONLINE
        return StateUpdate(record, previous)

    def sweep(self, now_s: float) -> list[str]:
        """Mark robots silent for longer than the heartbeat timeout; returns the new ones."""
        lost: list[str] = []
        for record in self.records():
            if record.last_seen_s is None or record.timed_out:
                continue
            if now_s - record.last_seen_s > self.heartbeat_timeout_s:
                record.timed_out = True
                if record.connection is ConnectionState.ONLINE:
                    lost.append(record.serial)
        return lost

    def _seen(self, record: RobotRecord, now_s: float) -> None:
        if record.first_seen_s is None:
            record.first_seen_s = now_s
        record.last_seen_s = now_s
        record.timed_out = False


def _order_key(state: State) -> tuple[float, int]:
    return parse_timestamp(state.timestamp), state.header_id
