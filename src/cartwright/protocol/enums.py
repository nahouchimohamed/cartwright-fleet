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


class OperatingMode(StrEnum):
    AUTOMATIC = "AUTOMATIC"
    SEMIAUTOMATIC = "SEMIAUTOMATIC"
    MANUAL = "MANUAL"
    SERVICE = "SERVICE"
    TEACHIN = "TEACHIN"


class ActionStatus(StrEnum):
    WAITING = "WAITING"
    INITIALIZING = "INITIALIZING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    FINISHED = "FINISHED"
    FAILED = "FAILED"


class ErrorLevel(StrEnum):
    WARNING = "WARNING"
    FATAL = "FATAL"


class EStop(StrEnum):
    AUTOACK = "AUTOACK"
    MANUAL = "MANUAL"
    REMOTE = "REMOTE"
    NONE = "NONE"


class ConnectionState(StrEnum):
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    CONNECTIONBROKEN = "CONNECTIONBROKEN"


class InstantActionType(StrEnum):
    START_PAUSE = "startPause"
    STOP_PAUSE = "stopPause"
    CANCEL_ORDER = "cancelOrder"
    START_CHARGING = "startCharging"
    STOP_CHARGING = "stopCharging"
    STATE_REQUEST = "stateRequest"
    CONFIRM_PICK = "confirmPick"


class NodeActionType(StrEnum):
    PICK = "pick"
    LOAD = "load"
    UNLOAD = "unload"
