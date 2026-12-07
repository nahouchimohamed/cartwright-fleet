"""The fleet manager.

``FleetManager`` is a synchronous state machine. Tasks come in through :meth:`submit`, robot
messages through :meth:`on_message`, and :meth:`tick` turns everything that happened since the
last tick into the messages to send. Time is whatever the caller passes in. Nothing here sleeps,
reads a clock or draws a random number, so a run can be replayed exactly.

One tick, in order: robots that went silent are marked lost, reported positions move the traffic
controller forward and finished stops complete tasks, idle robots are matched with queued tasks,
the traffic controller releases the next nodes of every route, and each robot whose released base
grew gets an order or an order update.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from cartwright.allocation import AllocationContext, Capabilities, get_strategy, infeasibility
from cartwright.config import Settings
from cartwright.events import (
    BlockageAdded,
    BlockageExpired,
    EventBus,
    PickConfirmed,
    PickRequested,
    RobotStateChanged,
    TaskPriorityChanged,
    TaskStateChanged,
)
from cartwright.fleet.health import StuckWatch
from cartwright.fleet.orders import (
    DEFAULT_MANUFACTURER,
    OrderBuilder,
    OrderBuildError,
    actions_by_index,
    per_stop_actions,
)
from cartwright.fleet.outbound import Outbound
from cartwright.fleet.policies import IdlePolicy
from cartwright.fleet.quarantine import OPERATOR, Quarantine, QuarantineBook
from cartwright.fleet.registry import RobotRecord, RobotRegistry
from cartwright.logging import get_logger, log_context
from cartwright.map import MapError, Warehouse
from cartwright.protocol.codec import CodecError, parse_payload
from cartwright.protocol.enums import (
    ActionStatus,
    BlockingType,
    ConnectionState,
    InstantActionType,
    NodeActionType,
    Topic,
)
from cartwright.protocol.headers import HeaderCounter, format_timestamp
from cartwright.protocol.messages import (
    Action,
    ActionParameter,
    Connection,
    InstantActions,
    Order,
    State,
)
from cartwright.routing import route_through
from cartwright.tasks import Stop, Task, TaskKind, TaskState
from cartwright.traffic import Blockage, BlockageBook, TrafficController, TrafficError

log = get_logger("fleet")

ORPHAN_RETRY_S = 10.0
PARKING_KINDS = ("charger", "standby", "dock")
"""Station kinds where a robot can wait or charge off the lanes."""


def _obstacle_nodes(state: State) -> list[str]:
    """The nodes a robot says something lies on: ``obstacle`` errors with a ``nodeId`` reference."""
    return [
        reference.reference_value
        for error in state.errors
        if error.error_type == "obstacle"
        for reference in error.error_references
        if reference.reference_key == "nodeId"
    ]


def _task_number(task_id: str) -> int | None:
    prefix, _, digits = task_id.partition("-")
    return int(digits) if prefix == "t" and digits.isdigit() else None


class TaskRejected(ValueError):
    """The task cannot be accepted as submitted."""


class UnknownTask(KeyError):
    pass


@dataclass(frozen=True, slots=True)
class RestoreSummary:
    """What :meth:`FleetManager.restore` did with the tasks it was given."""

    loaded: int
    requeued: tuple[str, ...]
    """Tasks that were in flight when the manager stopped and are queued again."""
    dropped: tuple[str, ...]
    """Automatic trips (charging, parking) that were cancelled instead of resumed."""
    blockages: int = 0
    """Closed nodes that were closed again."""


class TaskFinished(ValueError):
    """The task is DONE, FAILED or CANCELLED and can no longer be changed."""


class NotAwaitingConfirmation(ValueError):
    """The task is not standing at a pick stop that needs confirming."""


class ClaimRejected(ValueError):
    """A robot cannot be given the task it was claimed for. The message says why."""


class DuplicateTask(TaskRejected):
    def __init__(self, existing: Task) -> None:
        super().__init__(
            f"external_ref {existing.external_ref!r} already belongs to task {existing.id}"
        )
        self.existing = existing


@dataclass(slots=True)
class Dispatch:
    """A task a robot is working on and the order that carries it out.

    ``nodes`` is the route counted from the first node of the order, so index ``i`` has
    sequenceId ``2 * i``. The traffic controller holds the same route starting at ``anchor``
    (it is re-based when traffic control replaces the route). ``stop_pos[k]`` is where stop
    ``k`` lies on ``nodes``, or ``None`` while a detour has taken the robot off that part.
    """

    task_id: str
    order_id: str
    nodes: list[str]
    stop_nodes: tuple[str, ...]
    stop_actions: tuple[tuple[Action, ...], ...]
    stop_pos: list[int | None]
    anchor: int = 0
    done: int = 0
    sent: Order | None = None
    sent_end: int = -1
    sent_at_s: float = 0.0
    history: dict[int, Order] = field(default_factory=dict)
    """The messages sent under ``order_id`` that the robot has not moved past, by update id."""
    accepted: bool = False
    route_changed: bool = False
    announced: set[str] = field(default_factory=set)
    """Pick actions the picker was already asked to confirm."""
    confirmed: set[str] = field(default_factory=set)
    """Pick actions with a ``confirmPick`` on its way to the robot."""
    confirms: dict[str, tuple[str, float]] = field(default_factory=dict)
    """Instant action id to the pick action it confirms and when it was sent, until the robot
    reports the outcome."""
    stopping_since_s: float | None = None
    """Set while the robot is told to drop the order because a closed node lies in its base."""


class FleetManager:
    def __init__(
        self,
        wh: Warehouse,
        settings: Settings | None = None,
        *,
        bus: EventBus | None = None,
        manufacturer: str = DEFAULT_MANUFACTURER,
    ) -> None:
        self.wh = wh
        self.settings = settings or Settings()
        self.bus = bus or EventBus()
        config = self.settings
        self.registry = RobotRegistry(config.fleet.heartbeat_timeout_s)
        self.traffic = TrafficController(
            wh,
            lookahead=config.traffic.lookahead,
            side_step_depth=config.traffic.side_step_depth,
            replan_after=config.traffic.replan_after,
            aging_ticks=config.traffic.aging_ticks,
        )
        self.strategy = get_strategy(config.fleet.strategy)
        self.ctx = AllocationContext.for_warehouse(
            wh,
            min_task_battery=config.battery.min_task,
            drain_per_node=config.battery.drain_per_node,
        )
        self.blockages = BlockageBook(wh)
        self.headers = HeaderCounter()
        self.builder = OrderBuilder(wh, manufacturer=manufacturer, headers=self.headers)
        self.now_s = 0.0
        self.ticks = 0
        self.rejected_messages = 0
        self._tasks: dict[str, Task] = {}
        self._refs: dict[str, str] = {}
        self._dispatch: dict[str, Dispatch] = {}
        self._status: dict[str, str] = {}
        self._task_seq = 0
        self._order_seq = 0
        self._instant_seq = 0
        self._out: list[Outbound] = []
        self._orphans: dict[str, tuple[str, float]] = {}
        self._linked: dict[str, bool] = {}
        self._returned: dict[str, float] = {}
        """When each robot last came back after being offline."""
        self._pauses: dict[str, tuple[bool, float]] = {}
        """Robots an operator paused or resumed: the wanted state and when it was last sent."""
        self.policy = IdlePolicy(self)
        self.health = StuckWatch(self)
        self.quarantine = QuarantineBook(self)
        self._parking = sum(len(wh.stations_of(kind)) for kind in PARKING_KINDS)
        self._robots_seen = 0

    # -- tasks --------------------------------------------------------------------------------

    def submit(self, task: Task, now_s: float | None = None) -> Task:
        """Queue ``task``. An id is assigned when it has none.

        Raises :class:`DuplicateTask` when its ``external_ref`` is already known, and
        :class:`TaskRejected` when a stop is off the map or cannot be reached.
        """
        now = self.now_s if now_s is None else now_s
        if task.state is not TaskState.QUEUED:
            raise TaskRejected(f"a new task must be QUEUED, not {task.state.value}")
        if task.external_ref is not None and task.external_ref in self._refs:
            raise DuplicateTask(self._tasks[self._refs[task.external_ref]])
        if task.id and task.id in self._tasks:
            raise TaskRejected(f"task id {task.id!r} already exists")
        self._check_stops(task)
        if not task.id:
            task.id = self._next_task_id()
        task.created_at_s = task.updated_at_s = now
        self._tasks[task.id] = task
        if task.external_ref is not None:
            self._refs[task.external_ref] = task.id
        self.bus.publish(TaskStateChanged(at_s=now, task_id=task.id, old="NEW", new="QUEUED"))
        return task

    @property
    def order_seq(self) -> int:
        """How many orders this manager has issued; persist it to keep order ids unique."""
        return self._order_seq

    def restore(
        self, tasks: Iterable[Task], *, order_seq: int = 0, now_s: float | None = None
    ) -> RestoreSummary:
        """Load the tasks of an earlier run into a manager that has none yet.

        Finished tasks become history. Tasks that were assigned or under way go back to QUEUED,
        because the robots' orders are gone with the old manager; automatic trips are cancelled.
        ``order_seq`` is the highest order number used so far.
        """
        if self._tasks:
            raise RuntimeError("restore() needs a manager that has no tasks yet")
        if now_s is not None:
            self.now_s = now_s
        requeued: list[str] = []
        dropped: list[str] = []
        loaded = 0
        for task in tasks:
            loaded += 1
            self._tasks[task.id] = task
            self._task_seq = max(self._task_seq, _task_number(task.id) or 0)
            if task.external_ref is not None:
                self._refs[task.external_ref] = task.id
            if task.is_terminal:
                continue
            if task.auto:
                self._transition(task, TaskState.CANCELLED)
                dropped.append(task.id)
            elif task.state is not TaskState.QUEUED:
                self._transition(task, TaskState.QUEUED)
                requeued.append(task.id)
        self._order_seq = max(self._order_seq, order_seq)
        return RestoreSummary(loaded, tuple(requeued), tuple(dropped))

    def cancel(self, task_id: str) -> Task:
        """Stop a task that has not finished. A robot working on it drops its order.

        Raises :class:`UnknownTask`, or :class:`TaskFinished` when the task is already over.
        """
        task = self._require(task_id)
        if task.is_terminal:
            raise TaskFinished(f"task {task_id} is already {task.state.value}")
        if task.robot is not None:
            self._release(task.robot, task_id)
        self._transition(task, TaskState.CANCELLED)
        return task

    def set_priority(self, task_id: str, priority: int) -> Task:
        """Change the priority of a task that has not finished, also while a robot drives it."""
        task = self._require(task_id)
        if not 0 <= priority <= 9:
            raise TaskRejected("priority must be between 0 and 9")
        if task.is_terminal:
            raise TaskFinished(f"task {task_id} is already {task.state.value}")
        old = task.priority
        if priority == old:
            return task
        task.priority = priority
        task.updated_at_s = self.now_s
        if task.robot is not None:
            dispatch = self._dispatch.get(task.robot)
            if dispatch is not None and dispatch.task_id == task_id:
                self.traffic.set_priority(task.robot, priority)
        self.bus.publish(
            TaskPriorityChanged(at_s=self.now_s, task_id=task_id, old=old, new=priority)
        )
        return task

    def _require(self, task_id: str) -> Task:
        task = self._tasks.get(task_id)
        if task is None:
            raise UnknownTask(task_id)
        return task

    def _release(self, serial: str, task_id: str) -> None:
        """Take the order away from ``serial``; traffic control forgets its route."""
        dispatch = self._dispatch.get(serial)
        if dispatch is None or dispatch.task_id != task_id:
            return
        del self._dispatch[serial]
        self.traffic.clear_route(serial)
        self._abandon_order(serial, dispatch.order_id)

    def _abandon_order(self, serial: str, order_id: str) -> None:
        """Tell the robot to drop its order. :meth:`_clear_orphan` repeats it if it gets lost."""
        self.send_instant(serial, InstantActionType.CANCEL_ORDER)
        self._orphans[serial] = (order_id, self.now_s)

    def task(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def task_by_ref(self, external_ref: str) -> Task | None:
        task_id = self._refs.get(external_ref)
        return self._tasks[task_id] if task_id else None

    def tasks(self, state: TaskState | None = None) -> list[Task]:
        """All tasks in submission order, optionally only those in ``state``."""
        return [t for t in self._tasks.values() if state is None or t.state is state]

    def task_of(self, serial: str) -> Task | None:
        """The task ``serial`` is working on."""
        dispatch = self._dispatch.get(serial)
        return self._tasks[dispatch.task_id] if dispatch else None

    def _check_stops(self, task: Task) -> None:
        nodes = []
        for stop in task.stops:
            try:
                nodes.append(self.wh.resolve(stop.location))
            except MapError as exc:
                raise TaskRejected(str(exc)) from exc
        for node in nodes:
            if self.wh.is_blocked(node):
                raise TaskRejected(f"stop {node} is blocked")
        for a, b in zip(nodes, nodes[1:], strict=False):
            # A node that is closed for a while does not make a task impossible, so look at the map.
            if self.ctx.distances.distance(a, b) is None:
                raise TaskRejected(f"{b} cannot be reached from {a}")

    def _next_task_id(self) -> str:
        while True:
            self._task_seq += 1
            task_id = f"t-{self._task_seq:05d}"
            if task_id not in self._tasks:
                return task_id

    def _transition(
        self, task: Task, new: TaskState, *, robot: str | None = None, reason: str | None = None
    ) -> None:
        old = task.transition(new, self.now_s, robot=robot, reason=reason)
        self.bus.publish(
            TaskStateChanged(
                at_s=self.now_s, task_id=task.id, old=old.value, new=new.value, robot=task.robot
            )
        )

    # -- pick assist --------------------------------------------------------------------------

    def awaiting_confirmation(self, task_id: str) -> Stop | None:
        """The pick stop the robot of ``task_id`` is waiting at, or ``None``."""
        task = self._tasks.get(task_id)
        if task is None:
            raise UnknownTask(task_id)
        waiting = self._waiting_pick(task)
        return waiting[2] if waiting else None

    def confirm(self, task_id: str) -> bool:
        """The picker has put the items on the robot: let it drive on.

        Returns ``False`` when a confirmation for this pick is already on its way. Raises
        :class:`NotAwaitingConfirmation` when the robot is not at a pick stop yet.
        """
        task = self._tasks.get(task_id)
        if task is None:
            raise UnknownTask(task_id)
        waiting = self._waiting_pick(task)
        if waiting is None or task.robot is None:
            raise NotAwaitingConfirmation(f"task {task_id} is not waiting for a pick")
        dispatch, action, _ = waiting
        if action.action_id in dispatch.confirmed:
            return False
        dispatch.confirmed.add(action.action_id)
        instant_id = self.send_instant(
            task.robot, InstantActionType.CONFIRM_PICK, actionId=action.action_id
        )
        dispatch.confirms[instant_id] = (action.action_id, self.now_s)
        return True

    def _waiting_pick(self, task: Task) -> tuple[Dispatch, Action, Stop] | None:
        if task.state is not TaskState.IN_PROGRESS or task.robot is None:
            return None
        dispatch = self._dispatch.get(task.robot)
        record = self.registry.get(task.robot)
        if dispatch is None or dispatch.task_id != task.id or record is None:
            return None
        state = record.state
        if state is None or state.order_id != dispatch.order_id:
            return None
        k = dispatch.done
        position = dispatch.stop_pos[k] if k < len(dispatch.stop_pos) else None
        if position is None or state.last_node_sequence_id // 2 < position:
            return None
        statuses = {item.action_id: item.action_status for item in state.action_states}
        for action in dispatch.stop_actions[k]:
            status = statuses.get(action.action_id)
            if status is ActionStatus.FINISHED:
                continue
            if action.action_type == NodeActionType.PICK and status is ActionStatus.RUNNING:
                return dispatch, action, task.stops[k]
            return None
        return None

    def send_instant(self, serial: str, action_type: InstantActionType, **params: str) -> str:
        """Queue an instant action; it leaves with the next tick. Returns its action id."""
        self._instant_seq += 1
        action_id = f"i-{self._instant_seq:06d}"
        message = InstantActions(
            header_id=self.headers.next(serial, Topic.INSTANT_ACTIONS),
            timestamp=format_timestamp(self.now_s),
            manufacturer=self.builder.manufacturer,
            serial_number=serial,
            actions=[
                Action(
                    action_type=action_type.value,
                    action_id=action_id,
                    blocking_type=BlockingType.NONE,
                    action_parameters=[
                        ActionParameter(key=key, value=value) for key, value in params.items()
                    ],
                )
            ],
        )
        self._out.append(Outbound(serial, Topic.INSTANT_ACTIONS, message.to_wire()))
        return action_id

    # -- robots -------------------------------------------------------------------------------

    def pause(self, serial: str) -> str:
        """Stop the robot where it is (``startPause``). It keeps its order and its locks."""
        self.registry.require(serial)
        self._pauses[serial] = (True, self.now_s)
        return self.send_instant(serial, InstantActionType.START_PAUSE)

    def resume(self, serial: str) -> str:
        """Let a paused robot drive on (``stopPause``)."""
        self.registry.require(serial)
        self._pauses[serial] = (False, self.now_s)
        return self.send_instant(serial, InstantActionType.STOP_PAUSE)

    def quarantine_robot(self, serial: str) -> Quarantine:
        """Take a robot out of service: it is given no new work until :meth:`release_robot`."""
        self.registry.require(serial)
        return self.quarantine.hold(serial, OPERATOR)

    def release_robot(self, serial: str) -> bool:
        """Put a quarantined robot back in service. False when it was not quarantined."""
        self.registry.require(serial)
        return self.quarantine.release(serial)

    def cancel_order(self, serial: str) -> Task | None:
        """Take the order away from ``serial``. Its task goes back to the queue.

        Any robot can get the task next, this one included. Automatic trips (charging,
        parking) are cancelled instead. Returns the task, or ``None`` when the manager had
        nothing assigned to the robot.
        """
        record = self.registry.require(serial)
        dispatch = self._dispatch.get(serial)
        if dispatch is None:
            state = record.state
            if state is not None and not record.order_complete:
                self._abandon_order(serial, state.order_id)
            return None
        task = self._tasks[dispatch.task_id]
        self._release(serial, task.id)
        self._transition(task, TaskState.CANCELLED if task.auto else TaskState.QUEUED)
        return task

    def register_robot(self, serial: str, capabilities: Capabilities | None = None) -> RobotRecord:
        """Declare a robot before it connects, with the capabilities it offers."""
        return self.registry.register(serial, capabilities)

    def on_message(
        self, serial: str, topic: Topic | str, payload: dict, now_s: float | None = None
    ) -> None:
        """Take a message from a robot. Invalid messages are counted and dropped."""
        now = self.now_s if now_s is None else now_s
        try:
            message = parse_payload(topic, payload)
        except CodecError as exc:
            self._reject(serial, str(exc))
            return
        if isinstance(message, State | Connection):
            if message.serial_number != serial:
                self._reject(serial, f"message is for {message.serial_number!r}")
                return
            if isinstance(message, State):
                self.registry.apply_state(serial, message, now)
            else:
                self.registry.apply_connection(serial, message, now)

    def link_state(self, serial: str, *, online: bool, now_s: float | None = None) -> None:
        """The transport to ``serial`` came up or went down, as with a WebSocket opening or closing.

        A robot whose link drops is offline from now on, not only after the heartbeat timeout.
        """
        now = self.now_s if now_s is None else now_s
        message = Connection(
            header_id=0,
            timestamp=format_timestamp(now),
            manufacturer=self.builder.manufacturer,
            serial_number=serial,
            connection_state=ConnectionState.ONLINE if online else ConnectionState.CONNECTIONBROKEN,
        )
        self.registry.apply_connection(serial, message, now)

    def _reject(self, serial: str, why: str) -> None:
        self.rejected_messages += 1
        with log_context(robot=serial):
            log.warning("message rejected: %s", why)

    # -- links --------------------------------------------------------------------------------

    def overdue(self, serial: str, sent_at_s: float) -> bool:
        """Whether a message sent to ``serial`` at ``sent_at_s`` should have been answered.

        That is the case once ``fleet.order_resend_s`` has passed, and at once when the robot has
        been offline since: nothing sent to it meanwhile arrived. Callers still check what the
        robot reports before they send anything again.
        """
        if self.now_s - sent_at_s >= self.settings.fleet.order_resend_s:
            return True
        return self._returned.get(serial, float("-inf")) > sent_at_s

    def _track_links(self) -> None:
        """Notice robots that are back after being offline and bring them up to date."""
        for record in self.registry.records():
            if record.last_seen_s is None:
                continue
            online = record.online
            was_online = self._linked.get(record.serial)
            self._linked[record.serial] = online
            if online and was_online is False:
                self._returned[record.serial] = self.now_s
                with log_context(robot=record.serial):
                    log.info("robot is back, asking for its state")
                self.send_instant(record.serial, InstantActionType.STATE_REQUEST)

    def _sync_pauses(self) -> None:
        """Send ``startPause`` or ``stopPause`` again until the robot reports the wanted state."""
        for serial in sorted(self._pauses):
            wanted, sent_at_s = self._pauses[serial]
            record = self.registry.get(serial)
            if record is None or not record.online or record.state is None:
                continue
            if bool(record.state.paused) == wanted:
                del self._pauses[serial]
            elif self.overdue(serial, sent_at_s):
                with log_context(robot=serial):
                    log.warning("robot has not %s, asking again", "paused" if wanted else "resumed")
                action = InstantActionType.START_PAUSE if wanted else InstantActionType.STOP_PAUSE
                self.send_instant(serial, action)
                self._pauses[serial] = (wanted, self.now_s)

    # -- blockages ----------------------------------------------------------------------------

    def block(self, node: str, ttl_s: float | None = None, *, source: str = "api") -> Blockage:
        """Close ``node`` for ``ttl_s`` seconds, or until :meth:`unblock` when that is ``None``.

        Robots stop in front of a closed node, routes and detours leave it out, and the allocator
        treats a task that needs it as out of reach. Raises
        :class:`~cartwright.traffic.BlockageError` for an unknown node or one the map closes.
        """
        blockage, created = self.blockages.add(node, self.now_s, ttl_s=ttl_s, source=source)
        if created:
            log.warning("node %s closed by %s", node, source)
            self.bus.publish(
                BlockageAdded(
                    at_s=self.now_s, node=node, source=source, expires_s=blockage.expires_s
                )
            )
            self._apply_blockages()
        return blockage

    def restore_blockages(self, blockages: Iterable[Blockage]) -> list[Blockage]:
        """Close again the nodes an earlier run had closed, with the end times they had.

        A node whose time ran out while nothing was running opens on the first tick. Returns the
        blockages that were taken back.
        """
        kept = self.blockages.load(blockages)
        if kept:
            self._apply_blockages()
        return kept

    def unblock(self, node: str) -> bool:
        """Open ``node`` again. Returns ``False`` when it was not closed."""
        if self.blockages.remove(node) is None:
            return False
        log.info("node %s opened again", node)
        self.bus.publish(BlockageExpired(at_s=self.now_s, node=node, removed=True))
        self._apply_blockages()
        return True

    def _apply_blockages(self) -> None:
        nodes = self.blockages.nodes()
        self.traffic.set_closed(nodes)
        self.ctx.blocked = nodes

    def _update_blockages(self) -> None:
        """Open the nodes whose time is up, then close those robots report an obstacle on."""
        gone = self.blockages.expire(self.now_s)
        for blockage in gone:
            log.info("node %s opened again", blockage.node)
            self.bus.publish(BlockageExpired(at_s=self.now_s, node=blockage.node))
        if gone:
            self._apply_blockages()
        ttl = self.settings.traffic.obstacle_ttl_s
        for record in self.registry.online():
            if record.state is None:
                continue
            for node in _obstacle_nodes(record.state):
                if self.wh.has_node(node) and not self.wh.is_blocked(node):
                    self.block(node, ttl, source=f"robot:{record.serial}")

    # -- the tick -----------------------------------------------------------------------------

    def tick(self, now_s: float) -> list[Outbound]:
        """Advance the manager to ``now_s`` and return the messages to send."""
        self.now_s = now_s
        self.ticks += 1
        for serial in self.registry.sweep(now_s):
            with log_context(robot=serial):
                log.warning("robot went silent")
        self._track_links()
        self._check_parking()
        self._update_blockages()
        self._sync_robots()
        self._sync_pauses()
        self.health.check()
        self.quarantine.check()
        self.policy.supervise_charging()
        self.policy.send_low_robots_to_charge()
        self._allocate()
        if self.settings.fleet.park_idle:
            self.policy.park_idle_robots()
        self.policy.make_room()
        self._plan_traffic()
        self._publish_robot_status()
        out, self._out = self._out, []
        return out

    def _check_parking(self) -> None:
        """Say so when the fleet grows beyond the cells where robots can wait out of the way."""
        count = len(self.registry)
        if count <= self._robots_seen:
            return
        self._robots_seen = count
        if count > self._parking:
            log.warning(
                "%d robots but map %s parks %d: the rest wait in the lanes and the fleet can stall",
                count,
                self.wh.name,
                self._parking,
            )

    # -- robot progress -----------------------------------------------------------------------

    def _sync_robots(self) -> None:
        for record in self.registry.online():
            if record.state is None or record.node is None:
                continue
            if not self._ensure_tracked(record):
                continue
            dispatch = self._dispatch.get(record.serial)
            if dispatch is None:
                self._clear_orphan(record)
                continue
            self._progress(record, dispatch)
            if (
                self._dispatch.get(record.serial) is dispatch
                and dispatch.stopping_since_s is not None
            ):
                self._replace_order(record, dispatch)

    def _clear_orphan(self, record: RobotRecord) -> None:
        """Cancel an order the robot still carries but this manager knows nothing about.

        That happens when the manager restarted while robots were driving. Without this the
        robot would refuse every new order as long as it thinks it is busy.
        """
        serial, state = record.serial, record.state
        assert state is not None
        if record.order_complete:
            self._orphans.pop(serial, None)
            return
        asked = self._orphans.get(serial)
        if (
            asked is not None
            and asked[0] == state.order_id
            and self.now_s - asked[1] < ORPHAN_RETRY_S
        ):
            return
        with log_context(robot=serial):
            log.warning("robot carries unknown order %s, cancelling it", state.order_id)
        self._abandon_order(serial, state.order_id)

    def _ensure_tracked(self, record: RobotRecord) -> bool:
        serial, node = record.serial, record.node
        assert node is not None
        if self.traffic.has_robot(serial):
            if serial in self._dispatch or self.traffic.position(serial) == node:
                return True
            self.traffic.remove_robot(serial)
        try:
            self.traffic.add_robot(serial, node)
        except TrafficError as exc:
            with log_context(robot=serial):
                log.error("robot cannot be tracked: %s", exc)
            return False
        return True

    def _progress(self, record: RobotRecord, dispatch: Dispatch) -> None:
        state = record.state
        assert state is not None
        serial = record.serial
        task = self._tasks[dispatch.task_id]
        if state.order_id != dispatch.order_id:
            return
        if not dispatch.accepted:
            dispatch.accepted = True
            if task.state is TaskState.ASSIGNED:
                self._transition(task, TaskState.IN_PROGRESS, robot=serial)
        index = state.last_node_sequence_id // 2
        with log_context(robot=serial, task=task.id):
            if not self._follow(serial, dispatch, index, state.last_node_id):
                return
            self._review_confirmations(serial, dispatch, state)
            self._advance_stops(dispatch, task, state, index)
            if dispatch.done == len(dispatch.stop_nodes):
                self._finish(serial, dispatch, task)
                return
            self._ask_for_pick(serial, dispatch, task)

    def _follow(self, serial: str, dispatch: Dispatch, index: int, node: str) -> bool:
        if index >= len(dispatch.nodes) or dispatch.nodes[index] != node:
            log.error("robot reports %s at index %d, which is not on its route", node, index)
            return False
        relative = index - dispatch.anchor
        if relative < self.traffic.route_index(serial):
            return True
        try:
            self.traffic.advance_to(serial, relative)
        except TrafficError as exc:
            log.error("robot position rejected: %s", exc)
            return False
        return True

    def _advance_stops(self, dispatch: Dispatch, task: Task, state: State, index: int) -> None:
        statuses = {item.action_id: item.action_status for item in state.action_states}
        while dispatch.done < len(dispatch.stop_nodes):
            position = dispatch.stop_pos[dispatch.done]
            if position is None or index < position:
                break
            actions = dispatch.stop_actions[dispatch.done]
            if any(statuses.get(a.action_id) is not ActionStatus.FINISHED for a in actions):
                break
            stop = task.stops[dispatch.done]
            if any(a.action_type == NodeActionType.PICK for a in actions):
                self.bus.publish(
                    PickConfirmed(
                        at_s=self.now_s,
                        task_id=task.id,
                        robot=task.robot or "",
                        location=stop.location,
                    )
                )
            dispatch.done += 1
        task.stop_index = dispatch.done

    def _review_confirmations(self, serial: str, dispatch: Dispatch, state: State) -> None:
        """Forget confirmations the robot has answered. A refused one can be sent again, and one
        nobody answered is sent again once the robot should have replied: it was lost."""
        statuses = {item.action_id: item.action_status for item in state.action_states}
        for instant_id, (pick_id, sent_at_s) in list(dispatch.confirms.items()):
            status = statuses.get(instant_id)
            if status is ActionStatus.FINISHED:
                del dispatch.confirms[instant_id]
            elif status is ActionStatus.FAILED:
                log.warning("robot refused to confirm pick %s", pick_id)
                dispatch.confirmed.discard(pick_id)
                del dispatch.confirms[instant_id]
            elif statuses.get(pick_id) is not ActionStatus.RUNNING:
                del dispatch.confirms[instant_id]
            elif self.overdue(serial, sent_at_s):
                log.warning("pick %s is still waiting, confirming it again", pick_id)
                del dispatch.confirms[instant_id]
                again = self.send_instant(serial, InstantActionType.CONFIRM_PICK, actionId=pick_id)
                dispatch.confirms[again] = (pick_id, self.now_s)

    def _ask_for_pick(self, serial: str, dispatch: Dispatch, task: Task) -> None:
        waiting = self._waiting_pick(task)
        if waiting is None:
            return
        _, action, stop = waiting
        if action.action_id in dispatch.announced:
            return
        dispatch.announced.add(action.action_id)
        self.bus.publish(
            PickRequested(
                at_s=self.now_s,
                task_id=task.id,
                robot=serial,
                location=stop.location,
                sku=stop.sku or "",
                qty=stop.qty or 0,
            )
        )

    def _finish(self, serial: str, dispatch: Dispatch, task: Task) -> None:
        self._transition(task, TaskState.DONE)
        del self._dispatch[serial]
        self.traffic.clear_route(serial)
        if task.kind is TaskKind.CHARGE:
            self.policy.start_charging(serial)

    # -- allocation ---------------------------------------------------------------------------

    def idle_robots(self) -> list[RobotRecord]:
        """Robots that can take work: connected, tracked, done with their order, not charging.

        A quarantined robot is none of them.
        """
        found = []
        for record in self.registry.online():
            if record.state is None or record.serial in self._dispatch:
                continue
            if record.serial in self.quarantine:
                continue
            if self.policy.holds(record.serial) or record.charging:
                continue
            if not self.traffic.has_robot(record.serial) or not record.order_complete:
                continue
            found.append(record)
        return found

    def claim(self, task_id: str, serial: str) -> Task:
        """Give a queued task to a robot of the caller's choice, bypassing the allocator.

        This is how a picker takes a robot in ``claim`` dispatch mode. It works in ``auto`` mode
        too, as long as the task is claimed before the next tick. Raises :class:`UnknownTask`,
        :class:`UnknownRobot` or :class:`ClaimRejected`.
        """
        task = self._tasks.get(task_id)
        if task is None:
            raise UnknownTask(task_id)
        record = self.registry.require(serial)
        if task.state is not TaskState.QUEUED:
            raise ClaimRejected(f"task {task_id} is {task.state.value}, not QUEUED")
        if serial not in {robot.serial for robot in self.idle_robots()}:
            raise ClaimRejected(f"robot {serial} is not available for work")
        reason = infeasibility(record.view(), task, self.ctx)
        if reason is not None:
            raise ClaimRejected(f"robot {serial} cannot take task {task_id}: {reason}")
        self._dispatch_task(task, serial)
        return task

    def _allocate(self) -> None:
        if self.settings.fleet.dispatch != "auto":
            return
        queued = self.tasks(TaskState.QUEUED)
        if not queued:
            return
        robots = self.idle_robots()
        if not robots:
            return
        window = self.settings.fleet.allocation_window
        candidates = sorted(queued, key=lambda t: (-t.priority, t.created_at_s, t.id))[:window]
        views = [record.view() for record in robots]
        assignment = self.strategy.assign(views, candidates, self.ctx)
        for task_id, serial in sorted(assignment.items()):
            self._dispatch_task(self._tasks[task_id], serial)

    def start_task(self, task: Task, serial: str) -> Task:
        """Submit ``task`` and give it to ``serial`` right away, without the allocator."""
        self.submit(task)
        self._dispatch_task(task, serial)
        return task

    def destinations(self) -> set[str]:
        """The last stop of every task in progress."""
        return {dispatch.stop_nodes[-1] for dispatch in self._dispatch.values()}

    def _dispatch_task(self, task: Task, serial: str) -> None:
        record = self.registry.require(serial)
        assert record.node is not None
        stops = tuple(self.wh.resolve(stop.location) for stop in task.stops)
        others = {n for n, holder in self.traffic.locks.snapshot().items() if holder != serial}
        itinerary = route_through(
            self.wh, record.node, stops, occupied=others, blocked=self.blockages.nodes()
        )
        with log_context(robot=serial, task=task.id):
            if itinerary is None:
                log.error("no route for task")
                self._transition(task, TaskState.FAILED, reason="no route")
                return
            order_id = self._next_order_id()
            dispatch = Dispatch(
                task_id=task.id,
                order_id=order_id,
                nodes=list(itinerary.nodes),
                stop_nodes=stops,
                stop_actions=per_stop_actions(order_id, task.stops),
                stop_pos=list(itinerary.stop_indices),
            )
            self._dispatch[serial] = dispatch
            self.traffic.set_route(
                serial, dispatch.nodes, priority=task.priority, waypoints=dispatch.stop_nodes
            )
            self._transition(task, TaskState.ASSIGNED, robot=serial)
            log.info("task assigned")

    def _next_order_id(self) -> str:
        self._order_seq += 1
        return f"ord-{self._order_seq:06d}"

    # -- traffic and orders -------------------------------------------------------------------

    def _plan_traffic(self) -> None:
        before = {serial: self.traffic.route_index(serial) for serial in self._dispatch}
        result = self.traffic.step(self.now_s)
        for event in result.events:
            self.bus.publish(event)
        rerouted = set(result.rerouted)
        self._stop_stranded(result.stranded)
        for serial in sorted(self._dispatch):
            dispatch = self._dispatch[serial]
            if serial in rerouted:
                self._adopt_route(serial, dispatch, before[serial])
            if dispatch.stopping_since_s is None:
                self._emit_order(serial, dispatch)

    def _stop_stranded(self, serials: Iterable[str]) -> None:
        """Tell robots to drop an order whose released base crosses a closed node.

        A released base cannot be changed, so the order is cancelled and :meth:`_replace_order`
        gives the robot a new one from where it stands once it has stopped.
        """
        for serial in serials:
            dispatch = self._dispatch.get(serial)
            if dispatch is None or dispatch.stopping_since_s is not None:
                continue
            task = self._tasks[dispatch.task_id]
            if self._waiting_pick(task) is not None:
                continue  # the picker is loading, the robot cannot drive on before that anyway
            with log_context(robot=serial, task=task.id):
                log.warning("a closed node lies in the released base, dropping the order")
            dispatch.stopping_since_s = self.now_s
            self.send_instant(serial, InstantActionType.CANCEL_ORDER)

    def _replace_order(self, record: RobotRecord, dispatch: Dispatch) -> None:
        """Give a robot that has dropped its order a new one for the stops it has left.

        The route avoids the closed nodes. When there is none the robot waits where it is and the
        next tick tries again, as a node may open by then.
        """
        serial = record.serial
        assert dispatch.stopping_since_s is not None and record.node is not None
        if not record.order_complete:
            if self.now_s - dispatch.stopping_since_s >= ORPHAN_RETRY_S:
                dispatch.stopping_since_s = self.now_s
                self.send_instant(serial, InstantActionType.CANCEL_ORDER)
            return
        task = self._tasks[dispatch.task_id]
        remaining = dispatch.stop_nodes[dispatch.done :]
        others = {n for n, holder in self.traffic.locks.snapshot().items() if holder != serial}
        itinerary = route_through(
            self.wh, record.node, remaining, occupied=others, blocked=self.blockages.nodes()
        )
        with log_context(robot=serial, task=task.id):
            if itinerary is None:
                return
            if self.traffic.position(serial) != record.node:
                self.traffic.remove_robot(serial)
                try:
                    self.traffic.add_robot(serial, record.node)
                except TrafficError as exc:
                    log.error("robot cannot be tracked: %s", exc)
                    return
            order_id = self._next_order_id()
            replacement = Dispatch(
                task_id=task.id,
                order_id=order_id,
                nodes=list(itinerary.nodes),
                stop_nodes=dispatch.stop_nodes,
                stop_actions=per_stop_actions(order_id, task.stops),
                stop_pos=[None] * dispatch.done + list(itinerary.stop_indices),
                done=dispatch.done,
            )
            self._dispatch[serial] = replacement
            self.traffic.set_route(
                serial, replacement.nodes, priority=task.priority, waypoints=remaining
            )
            log.info("new order %s round the closed nodes", order_id)

    def _adopt_route(self, serial: str, dispatch: Dispatch, position: int) -> None:
        """Traffic control replaced the route (a detour began or ended): follow it."""
        current = dispatch.anchor + position
        dispatch.nodes = dispatch.nodes[: current + 1] + list(self.traffic.route(serial)[1:])
        dispatch.anchor = current
        index = current
        for k in range(dispatch.done, len(dispatch.stop_nodes)):
            try:
                index = dispatch.nodes.index(dispatch.stop_nodes[k], index)
            except ValueError:
                for rest in range(k, len(dispatch.stop_nodes)):
                    dispatch.stop_pos[rest] = None
                break
            dispatch.stop_pos[k] = index
        dispatch.route_changed = True

    def _emit_order(self, serial: str, dispatch: Dispatch) -> None:
        end = dispatch.anchor + self.traffic.held_end(serial)
        actions = actions_by_index(dispatch.stop_pos, dispatch.stop_actions)
        if dispatch.sent is None:
            order = self.builder.new_order(
                serial, dispatch.order_id, dispatch.nodes, end, actions, self.now_s
            )
            self._send(serial, dispatch, order, end)
            return
        reported = self._reported_update(serial, dispatch)
        overdue = self._overdue(serial, dispatch, reported)
        if end > dispatch.sent_end or dispatch.route_changed:
            if end < dispatch.sent_end:
                with log_context(robot=serial):
                    log.error("released base shrank from %d to %d", dispatch.sent_end, end)
                return
        elif overdue is None:
            return
        else:
            end = dispatch.sent_end
        previous = dispatch.sent
        if overdue is not None:
            previous = self._held_by_robot(serial, dispatch, overdue)
            if previous is None:
                return
            if (
                previous is dispatch.sent
                and end == dispatch.sent_end
                and not dispatch.route_changed
            ):
                dispatch.sent_at_s = self.now_s
                return
        update_id = dispatch.sent.order_update_id + 1
        try:
            order = self.builder.update(
                previous, dispatch.nodes, end, actions, self.now_s, update_id=update_id
            )
        except OrderBuildError as exc:
            if overdue is None:
                raise
            with log_context(robot=serial):
                log.error("cannot rebuild the order update: %s", exc)
            return
        self._send(serial, dispatch, order, end)

    def _send(self, serial: str, dispatch: Dispatch, order: Order, end: int) -> None:
        dispatch.sent = order
        dispatch.sent_end = end
        dispatch.sent_at_s = self.now_s
        dispatch.route_changed = False
        dispatch.history[order.order_update_id] = order
        self._out.append(Outbound(serial, Topic.ORDER, order.to_wire()))

    def _reported_update(self, serial: str, dispatch: Dispatch) -> int | None:
        """The update the robot says it holds: -1 for another order, ``None`` if unknown.

        Updates the robot has moved past are forgotten, as no later update is built on them.
        """
        record = self.registry.get(serial)
        if record is None or not record.online or record.state is None:
            return None
        if record.state.order_id != dispatch.order_id:
            return -1
        held = record.state.order_update_id
        for update_id in [known for known in dispatch.history if known < held]:
            del dispatch.history[update_id]
        return held

    def _overdue(self, serial: str, dispatch: Dispatch, reported: int | None) -> int | None:
        """The update the robot holds when it should hold a later one by now, else ``None``.

        A message can be lost without the manager noticing, and nothing else would be sent
        while the robot waits at the end of its released base.
        """
        if reported is None or dispatch.sent is None:
            return None
        if reported >= dispatch.sent.order_update_id:
            return None
        if not self.overdue(serial, dispatch.sent_at_s):
            return None
        return reported

    def _held_by_robot(self, serial: str, dispatch: Dispatch, reported: int) -> Order | None:
        """The message the next update is built on when the robot missed some of them.

        A robot that never got the order is given the first message again.
        """
        with log_context(robot=serial):
            log.warning(
                "order %s update %d is not confirmed, the robot reports update %d",
                dispatch.order_id,
                dispatch.sent.order_update_id if dispatch.sent else -1,
                reported,
            )
        if reported >= 0:
            return dispatch.history.get(reported)
        first = dispatch.history.get(0)
        if first is not None:
            repeat = self.builder.repeat(first, self.now_s)
            self._out.append(Outbound(serial, Topic.ORDER, repeat.to_wire()))
        return first

    # -- status -------------------------------------------------------------------------------

    def robot_status(self, serial: str) -> str:
        record = self.registry.require(serial)
        if not record.online:
            return "offline"
        if record.fatal_error:
            return "error"
        if serial in self.quarantine:
            return "quarantined"
        if serial in self._dispatch:
            return "working"
        if record.charging or self.policy.holds(serial):
            return "charging"
        return "idle"

    def _publish_robot_status(self) -> None:
        for serial in self.registry.serials():
            status = self.robot_status(serial)
            previous = self._status.get(serial)
            if status != previous:
                self._status[serial] = status
                self.bus.publish(
                    RobotStateChanged(
                        at_s=self.now_s, serial=serial, old=previous or "unknown", new=status
                    )
                )
