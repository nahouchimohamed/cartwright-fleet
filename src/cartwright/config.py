"""Layered settings: built-in defaults, an optional YAML file, then environment overrides.

Environment variables use ``CARTWRIGHT_<SECTION>__<KEY>``, for example
``CARTWRIGHT_TRAFFIC__LOOKAHEAD=6``. Every problem found is reported at once.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ENV_PREFIX = "CARTWRIGHT_"
ENV_SEPARATOR = "__"


class ConfigError(ValueError):
    """Settings could not be loaded. ``errors`` lists every problem found."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ServerConfig(_Section):
    host: str = "127.0.0.1"
    port: int = Field(8000, ge=1, le=65535)
    map: str | None = None
    """Warehouse map to serve: a file path or the name of a bundled map such as ``demo-dc``."""


class FleetConfig(_Section):
    tick_s: float = Field(1.0, gt=0)
    heartbeat_timeout_s: float = Field(10.0, gt=0)
    strategy: Literal["hungarian", "greedy", "auction"] = "hungarian"
    dispatch: Literal["auto", "claim"] = "auto"
    """``auto`` lets the allocator assign tasks; ``claim`` leaves that to :meth:`claim` calls."""
    allocation_window: int = Field(32, ge=1)
    park_idle: bool = True
    order_resend_s: float = Field(8.0, gt=0)
    """Seconds to wait for a robot to report an order before the same order is sent again."""
    stuck_warning_s: float = Field(30.0, gt=0)
    """Seconds a robot with an order may go without progress before a warning is raised."""
    stuck_critical_s: float = Field(120.0, gt=0)
    """Seconds without progress before that warning becomes critical."""
    quarantine_after: int = Field(3, ge=0)
    """Fatal errors within ``quarantine_window_s`` that take a robot out of service. 0 is never."""
    quarantine_window_s: float = Field(900.0, gt=0)

    @model_validator(mode="after")
    def _critical_after_warning(self) -> FleetConfig:
        if self.stuck_critical_s <= self.stuck_warning_s:
            raise ValueError("stuck_critical_s must be greater than stuck_warning_s")
        return self


class TrafficConfig(_Section):
    lookahead: int = Field(4, ge=1, le=16)
    side_step_depth: int = Field(6, ge=1, le=20)
    replan_after: int = Field(3, ge=1)
    aging_ticks: int = Field(50, ge=1)
    """Ticks a robot waits for a lock before its priority rises by one."""
    obstacle_ttl_s: float = Field(60.0, gt=0)
    """Seconds a node stays closed after a robot reported an obstacle on it."""


class BatteryConfig(_Section):
    low: float = Field(0.25, ge=0, le=1)
    resume: float = Field(0.8, ge=0, le=1)
    min_task: float = Field(0.2, ge=0, le=1)
    drain_per_node: float = Field(0.002, ge=0)

    @model_validator(mode="after")
    def _resume_above_low(self) -> BatteryConfig:
        if self.resume <= self.low:
            raise ValueError("resume must be greater than low")
        return self


class StoreConfig(_Section):
    path: str = "cartwright.db"


class WmsConfig(_Section):
    """Where task changes are reported. Without a ``webhook_url`` nothing is sent."""

    webhook_url: str | None = None
    secret: str | None = None
    """Signs every delivery. Set it through ``CARTWRIGHT_WMS__SECRET`` rather than a file."""
    timeout_s: float = Field(5.0, gt=0)
    max_retries: int = Field(5, ge=0, le=20)
    base_delay_s: float = Field(1.0, gt=0)
    max_delay_s: float = Field(60.0, gt=0)

    @model_validator(mode="after")
    def _usable(self) -> WmsConfig:
        if self.webhook_url is not None:
            if not self.webhook_url.startswith(("http://", "https://")):
                raise ValueError("webhook_url must be an http or https URL")
            if not self.secret:
                raise ValueError("webhook_url needs a secret to sign deliveries with")
        if self.max_delay_s < self.base_delay_s:
            raise ValueError("max_delay_s must not be below base_delay_s")
        return self


class LogConfig(_Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    format: Literal["json", "text"] = "json"


class Settings(_Section):
    server: ServerConfig = Field(default_factory=ServerConfig)
    fleet: FleetConfig = Field(default_factory=FleetConfig)
    traffic: TrafficConfig = Field(default_factory=TrafficConfig)
    battery: BatteryConfig = Field(default_factory=BatteryConfig)
    store: StoreConfig = Field(default_factory=StoreConfig)
    wms: WmsConfig = Field(default_factory=WmsConfig)
    log: LogConfig = Field(default_factory=LogConfig)


def load_settings(path: str | Path | None = None, env: Mapping[str, str] | None = None) -> Settings:
    """Build settings from defaults, then ``path`` (YAML), then the environment."""
    data: dict[str, Any] = _read_yaml(Path(path)) if path is not None else {}
    _apply_env(data, os.environ if env is None else env)
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_errors(exc)) from exc


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError([f"config file not found: {path}"])
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError([f"invalid YAML in {path}: {exc}"]) from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ConfigError([f"{path}: top level must be a mapping"])
    return loaded


def _apply_env(data: dict[str, Any], env: Mapping[str, str]) -> None:
    for key in sorted(env):
        if not key.startswith(ENV_PREFIX):
            continue
        parts = [p.lower() for p in key[len(ENV_PREFIX) :].split(ENV_SEPARATOR) if p]
        if len(parts) < 2:
            continue
        node = data
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[parts[-1]] = _coerce(env[key])


def _coerce(raw: str) -> Any:
    if raw.strip() == "":
        return raw
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError:
        return raw


def _format_errors(exc: ValidationError) -> list[str]:
    errors = []
    for err in exc.errors():
        where = ".".join(str(part) for part in err["loc"]) or "settings"
        errors.append(f"{where}: {err['msg']}")
    return errors
