"""Enumerations from the VDA 5050 message definitions."""

from __future__ import annotations

from enum import StrEnum


class Topic(StrEnum):
    ORDER = "order"
    INSTANT_ACTIONS = "instantActions"
    STATE = "state"
    CONNECTION = "connection"


class BlockingType(StrEnum):
    """Whether an action lets the robot keep driving or doing other actions."""

    NONE = "NONE"
    SOFT = "SOFT"
    HARD = "HARD"
