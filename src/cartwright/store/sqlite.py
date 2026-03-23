"""SQLite persistence for tasks and the event log.

The store is deliberately small: it saves what the fleet core decides and gives it back. The
manager never reads from it while running; it is used to recover after a restart and to answer
history queries. One connection is shared behind a lock, so the manager thread and API worker
threads can use the same store.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cartwright.events import (
    Event,
    TaskPriorityChanged,
    TaskStateChanged,
    event_kind,
    event_to_dict,
)
from cartwright.store.migrations import MIGRATIONS, migrate
from cartwright.tasks import Task, TaskState

if TYPE_CHECKING:
    from cartwright.fleet import FleetManager, RestoreSummary

ORDER_SEQ = "order_seq"


class StoreError(RuntimeError):
    pass


class DuplicateExternalRef(StoreError):
    def __init__(self, external_ref: str) -> None:
        super().__init__(f"external_ref {external_ref!r} belongs to another task")
        self.external_ref = external_ref


@dataclass(frozen=True, slots=True)
class StoredEvent:
    id: int
    at_s: float
    kind: str
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StoredKey:
    id: int
    prefix: str
    key_hash: str
    name: str
    scopes: tuple[str, ...]
    created_at: float
    expires_at: float | None
    revoked_at: float | None


class SqliteStore:
    def __init__(
        self, path: str | Path = ":memory:", *, migrations: Sequence[str] = MIGRATIONS
    ) -> None:
        self.path = str(path)
        self._lock = threading.RLock()
        self._depth = 0
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
        self.schema_version = migrate(self._conn, migrations)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def ping(self) -> None:
        """Raises when the database cannot be used, for example after :meth:`close`."""
        with self._lock:
            self._conn.execute("SELECT 1").fetchone()

    # -- transactions -------------------------------------------------------------------------

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group writes. Nested blocks join the outer one; an exception rolls everything back."""
        with self._lock:
            outer = self._depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outer:
                    self._conn.execute("ROLLBACK")
                raise
            self._depth -= 1
            if outer:
                self._conn.execute("COMMIT")

    # -- tasks --------------------------------------------------------------------------------

    def save_task(self, task: Task) -> None:
        """Insert the task or replace what is stored under its id."""
        if not task.id:
            raise StoreError("a task needs an id before it can be saved")
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO tasks (id, external_ref, state, updated_at, json)"
                    " VALUES (?, ?, ?, ?, ?)"
                    " ON CONFLICT (id) DO UPDATE SET external_ref = excluded.external_ref,"
                    " state = excluded.state, updated_at = excluded.updated_at,"
                    " json = excluded.json",
                    (
                        task.id,
                        task.external_ref,
                        task.state.value,
                        task.updated_at_s,
                        task.model_dump_json(),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                if "external_ref" in str(exc) and task.external_ref is not None:
                    raise DuplicateExternalRef(task.external_ref) from exc
                raise StoreError(str(exc)) from exc

    def get_task(self, task_id: str) -> Task | None:
        with self._lock:
            row = self._conn.execute("SELECT json FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return Task.model_validate_json(row["json"]) if row else None

    def find_task_by_ref(self, external_ref: str) -> Task | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT json FROM tasks WHERE external_ref = ?", (external_ref,)
            ).fetchone()
        return Task.model_validate_json(row["json"]) if row else None

    def list_tasks(self, states: Iterable[TaskState] | TaskState | None = None) -> list[Task]:
        """Tasks in the order they were first saved, optionally only those in ``states``."""
        sql, args = "SELECT json FROM tasks", []
        if states is not None:
            wanted = [states] if isinstance(states, TaskState) else list(states)
            sql += f" WHERE state IN ({', '.join('?' for _ in wanted)})"
            args = [state.value for state in wanted]
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY rowid", args).fetchall()
        return [Task.model_validate_json(row["json"]) for row in rows]

    def count_tasks(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])

    # -- events -------------------------------------------------------------------------------

    def append_event(self, at_s: float, kind: str, payload: dict[str, Any]) -> int:
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO events (ts, kind, json) VALUES (?, ?, ?)",
                (at_s, kind, json.dumps(payload, sort_keys=True)),
            )
        return int(cursor.lastrowid or 0)

    def events(
        self, *, after_id: int = 0, kind: str | None = None, limit: int = 200
    ) -> list[StoredEvent]:
        """Events with an id above ``after_id``, oldest first."""
        sql, args = "SELECT id, ts, kind, json FROM events WHERE id > ?", [after_id]
        if kind is not None:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY id LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [StoredEvent(r["id"], r["ts"], r["kind"], json.loads(r["json"])) for r in rows]

    # -- meta ---------------------------------------------------------------------------------

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # -- api keys -----------------------------------------------------------------------------

    def add_api_key(
        self,
        *,
        prefix: str,
        key_hash: str,
        name: str,
        scopes: Iterable[str],
        created_at: float,
        expires_at: float | None = None,
    ) -> int:
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO api_keys (prefix, key_hash, name, scopes, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (prefix, key_hash, name, ",".join(sorted(scopes)), created_at, expires_at),
            )
            assert cursor.lastrowid is not None
            return cursor.lastrowid

    def api_keys(self, prefix: str | None = None) -> list[StoredKey]:
        """All keys in creation order, or only those that start with ``prefix``."""
        query, args = "SELECT * FROM api_keys", ()
        if prefix is not None:
            query, args = f"{query} WHERE prefix = ?", (prefix,)
        with self._lock:
            rows = self._conn.execute(f"{query} ORDER BY id", args).fetchall()
        return [
            StoredKey(
                id=row["id"],
                prefix=row["prefix"],
                key_hash=row["key_hash"],
                name=row["name"],
                scopes=tuple(row["scopes"].split(",")),
                created_at=row["created_at"],
                expires_at=row["expires_at"],
                revoked_at=row["revoked_at"],
            )
            for row in rows
        ]

    def revoke_api_key(self, key_id: int, at_s: float) -> bool:
        """Returns False when the key does not exist or was revoked before."""
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE api_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (at_s, key_id),
            )
            return cursor.rowcount == 1

    # -- wiring -------------------------------------------------------------------------------

    def attach(self, manager: FleetManager) -> None:
        """Log every event the manager publishes and save tasks whenever their state changes."""

        def record(event: Event) -> None:
            with self.transaction():
                self.append_event(event.at_s, event_kind(event), event_to_dict(event))
                if isinstance(event, TaskStateChanged | TaskPriorityChanged):
                    task = manager.task(event.task_id)
                    if task is not None:
                        self.save_task(task)
                    self.set_meta(ORDER_SEQ, str(manager.order_seq))

        manager.bus.subscribe(Event, record)

    def recover(self, manager: FleetManager) -> RestoreSummary:
        """Hand the stored tasks to a new manager. Call :meth:`attach` first, so the changes
        recovery makes are saved too."""
        order_seq = int(self.get_meta(ORDER_SEQ, "0") or 0)
        return manager.restore(self.list_tasks(), order_seq=order_seq)
