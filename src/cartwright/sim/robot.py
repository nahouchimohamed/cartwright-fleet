"""A simulated AMR that speaks the same protocol a real one would.

The robot is driven in lock-step: the hub delivers messages with :meth:`SimRobot.receive` and
calls :meth:`SimRobot.step` once per tick. A step finishes or starts node actions, drives one
node if the next node and edge are released, and returns the messages the robot publishes.
Nothing here reads a clock or draws a random number. Faults arrive through :meth:`inject`, so
a run with random faults is as reproducible as the plan it was given.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from cartwright.map import Warehouse
from cartwright.protocol.codec import CodecError, parse_payload
from cartwright.protocol.enums import (
    ActionStatus,
    ConnectionState,
    ErrorLevel,
    EStop,
    InstantActionType,
    NodeActionType,
    OperatingMode,
    Topic,
)
from cartwright.protocol.headers import HeaderCounter, format_timestamp
from cartwright.protocol.messages import (
    Action,
    ActionState,
    AgvPosition,
    BatteryState,
    Connection,
    Edge,
    EdgeState,
    ErrorEntry,
    ErrorReference,
    InstantActions,
    Node,
    NodeState,
    Order,
    SafetyState,
    State,
)
from cartwright.protocol.validate import validate_order
from cartwright.sim.faults import Fault, FaultKind

WARNING_TICKS = 3
INSTANT_HISTORY = 16
DRAIN_PER_NODE = 0.002
CHARGE_PER_TICK = 0.01
OPEN = (ActionStatus.WAITING, ActionStatus.INITIALIZING, ActionStatus.RUNNING)


@dataclass(frozen=True, slots=True)
class Uplink:
    """A message a robot publishes towards the manager."""

    serial: str
    topic: Topic
    payload: dict[str, Any]


@dataclass(slots=True)
class _TimedError:
    entry: ErrorEntry
    until_tick: int | None


class SimRobot:
    def __init__(
        self,
        serial: str,
        wh: Warehouse,
        node: str,
        *,
        manufacturer: str = "cartwright-sim",
        battery: float = 1.0,
        action_ticks: int = 1,
        drain_per_node: float = DRAIN_PER_NODE,
        charge_per_tick: float = CHARGE_PER_TICK,
        mode: OperatingMode = OperatingMode.AUTOMATIC,
    ) -> None:
        if not wh.has_node(node):
            raise ValueError(f"unknown start node {node!r}")
        if action_ticks < 1:
            raise ValueError("action_ticks must be at least 1")
        if not 0.0 <= battery <= 1.0:
            raise ValueError("battery is a fraction between 0 and 1")
        if drain_per_node < 0 or charge_per_tick < 0:
            raise ValueError("drain and charge rates cannot be negative")
        self.serial = serial
        self.wh = wh
        self.manufacturer = manufacturer
        self.node = node
        self.battery = battery
        self.action_ticks = action_ticks
        self.drain_per_node = drain_per_node
        self.charge_per_tick = charge_per_tick
        self.mode = mode
        self.sequence_id = 0
        self.order_id = ""
        self.update_id = 0
        self.paused = False
        self.driving = False
        self.charging = False
        self.ticks = 0
        self._headers = HeaderCounter()
        self._order: Order | None = None
        self._nodes: list[Node] = []
        self._edges: list[Edge] = []
        self._actions: dict[str, Action] = {}
        self._action_node: dict[str, int] = {}
        self._action_states: dict[str, ActionState] = {}
        self._started: dict[str, int] = {}
        self._instant: list[ActionState] = []
        self._errors: list[_TimedError] = []
        self._announced = False
        self._pending: list[Uplink] = []
        self.obstacles: set[str] = set()
        """Nodes something lies on. A robot never drives onto one; the hub shares one set."""
        self._obstructed: str | None = None
        self._stalled_until = 0
        self._offline_until = 0
        self._was_offline = False
        self._chargers = frozenset(s.node for s in wh.stations_of("charger"))

    # -- inbound ------------------------------------------------------------------------------

    def receive(self, topic: Topic | str, payload: dict[str, Any], now_s: float) -> None:
        if self._link_down(self.ticks + 1):
            return
        try:
            message = parse_payload(topic, payload)
        except CodecError as exc:
            self._warn("messageError", str(exc))
            return
        if isinstance(message, Order):
            self._on_order(message)
        elif isinstance(message, InstantActions):
            self._on_instant_actions(message, now_s)

    def _on_order(self, order: Order) -> None:
        held = self._order
        refs = (("orderId", order.order_id), ("orderUpdateId", str(order.order_update_id)))
        if held is not None and held.order_id == order.order_id:
            if order.order_update_id == held.order_update_id:
                if _fingerprint(order) != _fingerprint(held):
                    self._warn("orderUpdateError", "conflicting update with a repeated id", refs)
                return
            if order.order_update_id < held.order_update_id:
                self._warn("orderUpdateError", "update id is older than the one in use", refs)
                return
            problems = validate_order(order, held)
            if problems:
                self._warn("orderUpdateError", "; ".join(problems), refs)
                return
            self._apply_update(order)
            return
        if self.is_busy:
            self._warn("orderError", f"still busy with order {self.order_id!r}", refs)
            return
        problems = validate_order(order)
        if problems:
            self._warn("orderError", "; ".join(problems), refs)
            return
        if order.nodes[0].node_id != self.node:
            self._warn(
                "noRouteError",
                f"order starts at {order.nodes[0].node_id!r} but the robot is at {self.node!r}",
                refs,
            )
            return
        self._apply_new(order)

    def _apply_new(self, order: Order) -> None:
        self._order = order
        self.order_id = order.order_id
        self.update_id = order.order_update_id
        self._actions.clear()
        self._action_node.clear()
        self._action_states.clear()
        self._started.clear()
        first = order.nodes[0]
        self.sequence_id = first.sequence_id
        self._nodes = list(order.nodes[1:])
        self._edges = list(order.edges)
        self._register_actions(order.nodes)

    def _apply_update(self, order: Order) -> None:
        anchor = order.nodes[0].sequence_id
        stale = [
            action_id
            for action_id, seq in self._action_node.items()
            if seq > anchor and self._action_states[action_id].action_status is ActionStatus.WAITING
        ]
        for action_id in stale:
            self._forget_action(action_id)
        self._nodes = [n for n in self._nodes if n.sequence_id <= anchor] + list(order.nodes[1:])
        self._edges = [e for e in self._edges if e.sequence_id <= anchor] + list(order.edges)
        self._register_actions(order.nodes[1:])
        self._order = order
        self.update_id = order.order_update_id

    def _register_actions(self, nodes: Iterable[Node]) -> None:
        for node in nodes:
            for action in node.actions:
                if action.action_id in self._actions:
                    continue
                self._actions[action.action_id] = action
                self._action_node[action.action_id] = node.sequence_id
                self._action_states[action.action_id] = ActionState(
                    action_id=action.action_id,
                    action_type=action.action_type,
                    action_status=ActionStatus.WAITING,
                )

    def _forget_action(self, action_id: str) -> None:
        for table in (self._actions, self._action_node, self._action_states, self._started):
            table.pop(action_id, None)

    def _on_instant_actions(self, message: InstantActions, now_s: float) -> None:
        for action in message.actions:
            ok, detail = self._run_instant(action, now_s)
            self._instant.append(
                ActionState(
                    action_id=action.action_id,
                    action_type=action.action_type,
                    action_status=ActionStatus.FINISHED if ok else ActionStatus.FAILED,
                    result_description=detail,
                )
            )
            del self._instant[:-INSTANT_HISTORY]

    def _run_instant(self, action: Action, now_s: float) -> tuple[bool, str | None]:
        kind = action.action_type
        if kind == InstantActionType.START_PAUSE:
            self.paused = True
        elif kind == InstantActionType.STOP_PAUSE:
            self.paused = False
        elif kind == InstantActionType.CANCEL_ORDER:
            self._cancel_order()
        elif kind == InstantActionType.STATE_REQUEST:
            self._pending.append(self._state_uplink(now_s))
        elif kind == InstantActionType.CONFIRM_PICK:
            return self._confirm_pick(action)
        elif kind == InstantActionType.START_CHARGING:
            return self._start_charging()
        elif kind == InstantActionType.STOP_CHARGING:
            self.charging = False
        else:
            return False, f"unsupported action {kind!r}"
        return True, None

    def _confirm_pick(self, action: Action) -> tuple[bool, str | None]:
        target = action.parameter("actionId")
        state = self._action_states.get(str(target))
        pending = self._actions.get(str(target))
        if state is None or pending is None or pending.action_type != NodeActionType.PICK:
            return False, f"no pick action {target!r} to confirm"
        if state.action_status is not ActionStatus.RUNNING:
            return False, f"pick {target!r} is {state.action_status.value}, not waiting"
        state.action_status = ActionStatus.FINISHED
        return True, None

    def _start_charging(self) -> tuple[bool, str | None]:
        if self.node not in self._chargers:
            return False, f"{self.node} is not a charger"
        if self.is_busy:
            return False, "still busy with an order"
        self.charging = True
        return True, None

    def _cancel_order(self) -> None:
        self._nodes.clear()
        self._edges.clear()
        for state in self._action_states.values():
            if state.action_status in OPEN:
                state.action_status = ActionStatus.FAILED
                state.result_description = "order cancelled"
        self._order = None

    # -- lock-step ----------------------------------------------------------------------------

    def step(self, now_s: float) -> list[Uplink]:
        """Advance one tick and return what the robot publishes."""
        self.ticks += 1
        out: list[Uplink] = []
        offline = self._link_down(self.ticks)
        if offline:
            self._was_offline = True
            self._pending = []
        elif self._was_offline:
            self._was_offline = False
            self._announced = False
        if not offline and not self._announced:
            self._announced = True
            out.append(self._connection_uplink(now_s, ConnectionState.ONLINE))
        out.extend(self._pending)
        self._pending = []
        self._errors = [
            e for e in self._errors if e.until_tick is None or e.until_tick >= self.ticks
        ]
        self._charge()
        self._progress_actions()
        self._obstructed = None
        moved = False
        if not self.paused and self._blocking_action() is None:
            moved = self._try_move()
            if moved:
                self._progress_actions()
        self.driving = moved
        if not offline:
            out.append(self._state_uplink(now_s))
        return out

    def _charge(self) -> None:
        if not self.charging:
            return
        self.battery = min(1.0, self.battery + self.charge_per_tick)
        if self.battery >= 1.0:
            self.charging = False

    def _try_move(self) -> bool:
        if self.mode is not OperatingMode.AUTOMATIC or not self._nodes or not self._edges:
            return False
        if self.charging or self.battery <= 0.0 or self.ticks <= self._stalled_until:
            return False
        if any(e.entry.error_level is ErrorLevel.FATAL for e in self._errors):
            return False
        node, edge = self._nodes[0], self._edges[0]
        if not (node.released and edge.released):
            return False
        if node.node_id in self.obstacles:
            self._obstructed = node.node_id
            return False
        self.battery = max(0.0, self.battery - self.drain_per_node)
        self.node = node.node_id
        self.sequence_id = node.sequence_id
        self._nodes.pop(0)
        self._edges.pop(0)
        return True

    def _blocking_action(self) -> str | None:
        """The first unfinished action at the node the robot stands on."""
        for action_id, state in self._action_states.items():
            if self._action_node[action_id] == self.sequence_id and state.action_status in OPEN:
                return action_id
        return None

    def _progress_actions(self) -> None:
        while (action_id := self._blocking_action()) is not None:
            state = self._action_states[action_id]
            if state.action_status is not ActionStatus.RUNNING:
                state.action_status = ActionStatus.RUNNING
                self._started[action_id] = self.ticks
                return
            if self._actions[action_id].action_type == NodeActionType.PICK:
                return
            if self.ticks - self._started[action_id] < self.action_ticks:
                return
            state.action_status = ActionStatus.FINISHED

    @property
    def offline(self) -> bool:
        """True while an injected fault has cut the link."""
        return self._link_down(self.ticks)

    def _link_down(self, tick: int) -> bool:
        return tick <= self._offline_until

    def inject(self, fault: Fault) -> None:
        """Apply ``fault`` from the next step on; ``fault.tick`` is the caller's business."""
        duration = fault.duration
        until = None if duration is None else self.ticks + duration
        if fault.kind is FaultKind.STALL:
            self._stalled_until = max(self._stalled_until, until or 0)
            self._add_error(
                "obstacleDetected", "something blocks the way", ErrorLevel.WARNING, until
            )
        elif fault.kind is FaultKind.FATAL:
            self._add_error("hardwareFault", "injected fatal fault", ErrorLevel.FATAL, until)
        else:
            self._offline_until = max(self._offline_until, until or 0)

    @property
    def is_busy(self) -> bool:
        return bool(
            self._nodes
            or self._edges
            or any(s.action_status in OPEN for s in self._action_states.values())
        )

    # -- outbound -----------------------------------------------------------------------------

    def _connection_uplink(self, now_s: float, state: ConnectionState) -> Uplink:
        message = Connection(
            header_id=self._headers.next(self.serial, Topic.CONNECTION),
            timestamp=format_timestamp(now_s),
            manufacturer=self.manufacturer,
            serial_number=self.serial,
            connection_state=state,
        )
        return Uplink(self.serial, Topic.CONNECTION, message.to_wire())

    def snapshot(self, now_s: float) -> State:
        x, y = self.wh.position_m(self.node)
        return State(
            header_id=self._headers.next(self.serial, Topic.STATE),
            timestamp=format_timestamp(now_s),
            manufacturer=self.manufacturer,
            serial_number=self.serial,
            order_id=self.order_id,
            order_update_id=self.update_id,
            last_node_id=self.node,
            last_node_sequence_id=self.sequence_id,
            node_states=[
                NodeState(node_id=n.node_id, sequence_id=n.sequence_id, released=n.released)
                for n in self._nodes
            ],
            edge_states=[
                EdgeState(edge_id=e.edge_id, sequence_id=e.sequence_id, released=e.released)
                for e in self._edges
            ],
            driving=self.driving,
            paused=self.paused,
            operating_mode=self.mode,
            action_states=[*self._action_states.values(), *self._instant],
            battery_state=BatteryState(
                battery_charge=min(max(self.battery * 100.0, 0.0), 100.0),
                charging=self.charging,
            ),
            errors=[item.entry for item in self._errors]
            + self._obstacle_errors()
            + self._battery_errors(),
            safety_state=SafetyState(e_stop=EStop.NONE, field_violation=False),
            agv_position=AgvPosition(
                position_initialized=True, x=x, y=y, theta=0.0, map_id=self.wh.name
            ),
        )

    def _state_uplink(self, now_s: float) -> Uplink:
        return Uplink(self.serial, Topic.STATE, self.snapshot(now_s).to_wire())

    # -- errors -------------------------------------------------------------------------------

    def _warn(
        self, error_type: str, description: str, references: Iterable[tuple[str, str]] = ()
    ) -> None:
        self._add_error(
            error_type, description, ErrorLevel.WARNING, self.ticks + WARNING_TICKS, references
        )

    def _add_error(
        self,
        error_type: str,
        description: str,
        level: ErrorLevel,
        until_tick: int | None,
        references: Iterable[tuple[str, str]] = (),
    ) -> None:
        entry = ErrorEntry(
            error_type=error_type,
            error_description=description,
            error_level=level,
            error_references=[
                ErrorReference(reference_key=k, reference_value=v) for k, v in references
            ],
        )
        self._errors.append(_TimedError(entry, until_tick))

    def _obstacle_errors(self) -> list[ErrorEntry]:
        """What the robot says while it waits in front of something on the next node."""
        if self._obstructed is None:
            return []
        return [
            ErrorEntry(
                error_type="obstacle",
                error_description=f"something lies on {self._obstructed}",
                error_level=ErrorLevel.WARNING,
                error_references=[
                    ErrorReference(reference_key="nodeId", reference_value=self._obstructed)
                ],
            )
        ]

    def _battery_errors(self) -> list[ErrorEntry]:
        if self.battery > 0.0:
            return []
        return [
            ErrorEntry(
                error_type="batteryEmpty",
                error_description="the battery is empty",
                error_level=ErrorLevel.FATAL,
                error_references=[],
            )
        ]


def _fingerprint(order: Order) -> str:
    wire = order.to_wire()
    for key in ("headerId", "timestamp"):
        wire.pop(key, None)
    return json.dumps(wire, sort_keys=True)
