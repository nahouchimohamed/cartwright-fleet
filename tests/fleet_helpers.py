"""Build a manager with simulated robots and watch what it does."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from cartwright.config import Settings
from cartwright.events import Event, EventBus
from cartwright.fleet import FleetManager
from cartwright.map import Station, Warehouse
from cartwright.protocol.enums import Topic
from cartwright.protocol.messages import InstantActions, Order
from cartwright.protocol.validate import validate_order
from cartwright.sim import FaultPlan, SimFleet


def settings(**sections: dict[str, Any]) -> Settings:
    return Settings.model_validate(sections)


def yard(
    chargers: tuple[str, ...] = ("x0y1", "x2y1"), standby: tuple[str, ...] = ("x7y1", "x8y1")
) -> Warehouse:
    """Two empty rows with chargers and standby cells, for robots that charge and park."""
    stations = [Station(f"charger-{i}", "charger", n) for i, n in enumerate(chargers, 1)]
    stations += [Station(f"standby-{i}", "standby", n) for i, n in enumerate(standby, 1)]
    return Warehouse("yard", ["." * 9, "." * 9], stations=stations)


def make_fleet(
    wh: Warehouse,
    robots: dict[str, str],
    *,
    config: Settings | None = None,
    robot_options: dict[str, dict[str, Any]] | None = None,
    faults: FaultPlan | None = None,
) -> tuple[SimFleet, list[Event]]:
    """A fleet with robots at the given nodes and a list that collects every published event."""
    bus = EventBus()
    events: list[Event] = []
    bus.subscribe(Event, events.append)
    manager = FleetManager(wh, config, bus=bus)
    fleet = SimFleet(manager, faults=faults)
    for serial, node in robots.items():
        fleet.add_robot(serial, node, **(robot_options or {}).get(serial, {}))
    return fleet, events


def restart(fleet: SimFleet, *, config: Settings | None = None) -> tuple[SimFleet, list[Event]]:
    """A new manager for robots that kept running: what a process restart looks like."""
    bus = EventBus()
    events: list[Event] = []
    bus.subscribe(Event, events.append)
    old = fleet.manager
    manager = FleetManager(old.wh, config or old.settings, bus=bus)
    return SimFleet(manager, fleet.hub), events


def events_of(events: list[Event], kind: type[Event]) -> list[Event]:
    return [event for event in events if isinstance(event, kind)]


def is_repeat(order: Order, previous: Order) -> bool:
    """Whether ``order`` is ``previous`` sent again, which only differs in its header."""
    return (
        order.order_id == previous.order_id
        and order.order_update_id == previous.order_update_id
        and order.nodes == previous.nodes
        and order.edges == previous.edges
    )


class OrderAudit:
    """Checks every order message against the previous one the robot received.

    With ``lossy`` set, messages may have been lost on the way: a robot can then hold any earlier
    message of the order, so a repeat of one, or an update built on one, is accepted too.
    """

    def __init__(self, *, lossy: bool = False) -> None:
        self.lossy = lossy
        self.latest: dict[str, Order] = {}
        self.sent: dict[str, list[Order]] = defaultdict(list)
        self.instants: dict[str, list[str]] = defaultdict(list)
        self.problems: list[str] = []

    def __call__(self, messages: list[Any]) -> None:
        for message in messages:
            if message.topic is Topic.INSTANT_ACTIONS:
                actions = InstantActions.model_validate(message.payload).actions
                self.instants[message.serial].extend(a.action_type for a in actions)
            if message.topic is not Topic.ORDER:
                continue
            order = Order.model_validate(message.payload)
            previous = self.latest.get(message.serial)
            found = validate_order(order, previous)
            if found and self.lossy and self._held_before(message.serial, order):
                found = []
            self.problems.extend(f"{message.serial} {order.order_id}: {p}" for p in found)
            self.latest[message.serial] = order
            self.sent[message.serial].append(order)

    def _held_before(self, serial: str, order: Order) -> bool:
        earlier = [old for old in self.sent[serial] if old.order_id == order.order_id]
        return any(is_repeat(order, old) or not validate_order(order, old) for old in earlier)


def run_audited(
    fleet: SimFleet, audit: OrderAudit, *, until, max_ticks: int = 400, observe=None
) -> int:
    """Step until ``until()`` is true, auditing the orders sent in every tick."""
    start = fleet.ticks
    while not until():
        if fleet.ticks - start >= max_ticks:
            raise TimeoutError(f"not finished after {max_ticks} ticks")
        audit(fleet.step())
        if observe is not None:
            observe(fleet)
    return fleet.ticks - start


def nodes_of(fleet: SimFleet) -> dict[str, str]:
    """Where every simulated robot actually is."""
    return {robot.serial: robot.node for robot in fleet.hub.robots}
