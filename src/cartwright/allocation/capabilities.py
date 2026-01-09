"""What a robot can carry and which requirements a task puts on it."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from cartwright.tasks import Requirements


@dataclass(frozen=True, slots=True)
class Capabilities:
    totes: int = 1
    max_payload_kg: float = 25.0
    classes: frozenset[str] = field(default_factory=lambda: frozenset({"amr"}))

    @classmethod
    def of(
        cls, *, totes: int = 1, max_payload_kg: float = 25.0, classes: Iterable[str] = ("amr",)
    ) -> Capabilities:
        return cls(totes=totes, max_payload_kg=max_payload_kg, classes=frozenset(classes))


def mismatch(capabilities: Capabilities, requirements: Requirements) -> str | None:
    """Why the robot cannot take the task, or ``None`` when it can."""
    if requirements.totes > capabilities.totes:
        return f"needs {requirements.totes} totes, robot has {capabilities.totes}"
    if requirements.payload_kg > capabilities.max_payload_kg:
        return (
            f"payload {requirements.payload_kg:g} kg exceeds the robot's "
            f"{capabilities.max_payload_kg:g} kg"
        )
    missing = [name for name in requirements.classes if name not in capabilities.classes]
    if missing:
        return f"robot lacks class {', '.join(repr(name) for name in missing)}"
    return None


def satisfies(capabilities: Capabilities, requirements: Requirements) -> bool:
    return mismatch(capabilities, requirements) is None
