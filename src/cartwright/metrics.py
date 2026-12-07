"""A small Prometheus-compatible metrics registry and the metrics the fleet core reports.

The text format is version 0.0.4 of the Prometheus exposition format, so any Prometheus server
or agent can scrape it. There is no client library dependency: counters and gauges are all the
service needs.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, TypeVar

from cartwright import __version__
from cartwright.events import (
    DeadlockDetected,
    DeadlockResolved,
    DeadlockUnresolved,
    PickConfirmed,
    PickRequested,
    RobotStuck,
    TaskStateChanged,
)
from cartwright.tasks import TaskState

if TYPE_CHECKING:
    from cartwright.fleet import FleetManager

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_LABEL = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
ROBOT_STATUSES = ("idle", "working", "charging", "error", "quarantined", "offline")
STUCK_LEVELS = ("warning", "critical")


class MetricsError(ValueError):
    pass


def _format_value(value: float) -> str:
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(float(value))


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class _Family:
    kind = "untyped"

    def __init__(self, name: str, help_text: str, labels: Iterable[str] = ()) -> None:
        if not _NAME.match(name):
            raise MetricsError(f"{name!r} is not a valid metric name")
        self.name = name
        self.help = help_text
        self.labels = tuple(labels)
        for label in self.labels:
            if not _LABEL.match(label) or label.startswith("__"):
                raise MetricsError(f"{label!r} is not a valid label name")
        self._values: dict[tuple[str, ...], float] = {}
        if not self.labels:
            self._values[()] = 0.0

    def _key(self, labels: Mapping[str, str]) -> tuple[str, ...]:
        if set(labels) != set(self.labels):
            raise MetricsError(
                f"{self.name} takes labels {list(self.labels)}, got {sorted(labels)}"
            )
        return tuple(str(labels[name]) for name in self.labels)

    def value(self, **labels: str) -> float:
        """The current value of one series; 0 when it was never touched."""
        return self._values.get(self._key(labels), 0.0)

    def lines(self) -> list[str]:
        help_text = self.help.replace("\n", " ")
        out = [f"# HELP {self.name} {help_text}", f"# TYPE {self.name} {self.kind}"]
        for key in sorted(self._values):
            if self.labels:
                pairs = ",".join(
                    f'{name}="{_escape_label(value)}"'
                    for name, value in zip(self.labels, key, strict=True)
                )
                out.append(f"{self.name}{{{pairs}}} {_format_value(self._values[key])}")
            else:
                out.append(f"{self.name} {_format_value(self._values[key])}")
        return out


class Counter(_Family):
    kind = "counter"

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        if amount < 0:
            raise MetricsError("a counter cannot go down")
        key = self._key(labels)
        self._values[key] = self._values.get(key, 0.0) + amount

    def touch(self, **labels: str) -> None:
        """Make a series show up with value 0 before anything has happened."""
        self._values.setdefault(self._key(labels), 0.0)


class Gauge(_Family):
    kind = "gauge"

    def set(self, value: float, **labels: str) -> None:
        self._values[self._key(labels)] = float(value)

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        key = self._key(labels)
        self._values[key] = self._values.get(key, 0.0) + amount

    def dec(self, amount: float = 1.0, **labels: str) -> None:
        self.inc(-amount, **labels)

    def reset(self) -> None:
        """Forget every series, for gauges that are rebuilt on each scrape."""
        self._values.clear()
        if not self.labels:
            self._values[()] = 0.0


_F = TypeVar("_F", bound=_Family)


class Registry:
    def __init__(self) -> None:
        self._families: dict[str, _Family] = {}
        self._collectors: list[Callable[[], None]] = []

    def counter(self, name: str, help_text: str, labels: Iterable[str] = ()) -> Counter:
        return self._add(Counter(name, help_text, labels))

    def gauge(self, name: str, help_text: str, labels: Iterable[str] = ()) -> Gauge:
        return self._add(Gauge(name, help_text, labels))

    def _add(self, family: _F) -> _F:
        if family.name in self._families:
            raise MetricsError(f"metric {family.name} is already registered")
        self._families[family.name] = family
        return family

    def on_collect(self, collector: Callable[[], None]) -> None:
        """Run ``collector`` at the start of every :meth:`render`, to refresh gauges."""
        self._collectors.append(collector)

    def render(self) -> str:
        for collector in self._collectors:
            collector()
        lines: list[str] = []
        for name in sorted(self._families):
            lines.extend(self._families[name].lines())
        return "\n".join(lines) + "\n"


class FleetMetrics:
    """The metrics of one manager. Counters follow its events; gauges are read when scraped."""

    def __init__(self, manager: FleetManager, registry: Registry | None = None) -> None:
        self.manager = manager
        self.registry = registry or Registry()
        r = self.registry
        self.tasks_total = r.counter(
            "cartwright_task_transitions_total",
            "Task state changes, by the state entered.",
            ["state"],
        )
        self.tasks = r.gauge("cartwright_tasks", "Tasks the manager knows, by state.", ["state"])
        self.robots = r.gauge("cartwright_robots", "Robots by status.", ["status"])
        self.battery = r.gauge(
            "cartwright_robot_battery_ratio", "Battery charge of a robot, 0 to 1.", ["serial"]
        )
        self.stuck = r.gauge(
            "cartwright_robots_stuck",
            "Robots with an order that are not getting anywhere, by level.",
            ["level"],
        )
        self.stuck_total = r.counter(
            "cartwright_robot_stuck_total",
            "Times a robot was reported stuck, by level and reason.",
            ["level", "reason"],
        )
        self.deadlocks = r.counter(
            "cartwright_deadlocks_total", "Deadlocks seen by traffic control.", ["outcome"]
        )
        self.picks_requested = r.counter(
            "cartwright_picks_requested_total", "Robots that stopped to wait for a picker."
        )
        self.picks_confirmed = r.counter(
            "cartwright_picks_confirmed_total", "Picks the robots finished."
        )
        self.ticks = r.counter("cartwright_ticks_total", "Manager ticks run.")
        self.rejected = r.counter(
            "cartwright_rejected_messages_total", "Robot messages the manager refused."
        )
        self.handler_errors = r.counter(
            "cartwright_event_handler_errors_total", "Event subscribers that raised."
        )
        self.http_requests = r.counter(
            "cartwright_http_requests_total",
            "HTTP requests by method, route and status.",
            ["method", "route", "status"],
        )
        r.gauge("cartwright_build_info", "Release that is running.", ["version"]).set(
            1, version=__version__
        )
        for outcome in ("detected", "resolved", "unresolved"):
            self.deadlocks.touch(outcome=outcome)
        manager.bus.subscribe(TaskStateChanged, self._task_changed)
        manager.bus.subscribe(DeadlockDetected, lambda e: self.deadlocks.inc(outcome="detected"))
        manager.bus.subscribe(DeadlockResolved, lambda e: self.deadlocks.inc(outcome="resolved"))
        manager.bus.subscribe(
            DeadlockUnresolved, lambda e: self.deadlocks.inc(outcome="unresolved")
        )
        manager.bus.subscribe(
            RobotStuck, lambda e: self.stuck_total.inc(level=e.level, reason=e.reason)
        )
        manager.bus.subscribe(PickRequested, lambda e: self.picks_requested.inc())
        manager.bus.subscribe(PickConfirmed, lambda e: self.picks_confirmed.inc())
        r.on_collect(self._collect)

    def _task_changed(self, event: TaskStateChanged) -> None:
        self.tasks_total.inc(state=event.new)

    def _collect(self) -> None:
        manager = self.manager
        counts = dict.fromkeys((s.value for s in TaskState), 0)
        for task in manager.tasks():
            counts[task.state.value] += 1
        for state, count in counts.items():
            self.tasks.set(count, state=state)
        statuses = dict.fromkeys(ROBOT_STATUSES, 0)
        self.battery.reset()
        for record in manager.registry.records():
            statuses[manager.robot_status(record.serial)] += 1
            if record.battery is not None:
                self.battery.set(record.battery, serial=record.serial)
        for status, count in statuses.items():
            self.robots.set(count, status=status)
        levels = dict.fromkeys(STUCK_LEVELS, 0)
        for stuck in manager.health.stuck().values():
            levels[stuck.level] += 1
        for level, count in levels.items():
            self.stuck.set(count, level=level)
        sync_counter(self.ticks, manager.ticks)
        sync_counter(self.rejected, manager.rejected_messages)
        sync_counter(self.handler_errors, manager.bus.handler_errors)


def sync_counter(counter: Counter, total: float, **labels: str) -> None:
    """Bring a counter, or one of its series, up to a total that something else keeps."""
    counter.inc(max(total - counter.value(**labels), 0.0), **labels)
