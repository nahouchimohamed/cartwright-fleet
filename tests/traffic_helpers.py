"""Small lock-step driver for traffic scenarios."""

from __future__ import annotations

from cartwright.events import Event
from cartwright.traffic import StepResult, TrafficController


def line(a: int, b: int) -> list[str]:
    """Corridor nodes from column ``a`` to column ``b`` on row 0."""
    step = 1 if b >= a else -1
    return [f"x{i}y0" for i in range(a, b + step, step)]


def drive(traffic: TrafficController, ticks: int = 1) -> list[StepResult]:
    """Step the controller, then move every robot one node along its released base."""
    results = []
    for _ in range(ticks):
        results.append(traffic.step())
        for serial in traffic.robots():
            released = traffic.released(serial)
            if len(released) > 1:
                traffic.advance(serial, released[1])
    return results


def trace(traffic: TrafficController, ticks: int) -> tuple[list[dict[str, str]], list[Event]]:
    """Positions after every tick and all events raised on the way."""
    frames: list[dict[str, str]] = []
    events: list[Event] = []
    for _ in range(ticks):
        for result in drive(traffic, 1):
            events.extend(result.events)
        frames.append({serial: traffic.position(serial) for serial in traffic.robots()})
    return frames, events
