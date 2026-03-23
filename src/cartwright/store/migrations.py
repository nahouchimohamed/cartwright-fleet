"""Versioned schema changes, applied in order and tracked with ``PRAGMA user_version``.

``MIGRATIONS[n]`` takes a database from version ``n`` to ``n + 1``. Never edit a migration that
has shipped: add a new one at the end. Each step runs in its own transaction together with the
version bump, so a failed step leaves the database where it was.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence


class MigrationError(RuntimeError):
    pass


class SchemaTooNew(MigrationError):
    """The database was written by a newer release than this one."""


MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE tasks (
        id           TEXT PRIMARY KEY,
        external_ref TEXT UNIQUE,
        state        TEXT NOT NULL,
        updated_at   REAL NOT NULL,
        json         TEXT NOT NULL
    );
    CREATE INDEX tasks_state ON tasks (state);

    CREATE TABLE events (
        id    INTEGER PRIMARY KEY AUTOINCREMENT,
        ts    REAL NOT NULL,
        kind  TEXT NOT NULL,
        json  TEXT NOT NULL
    );
    CREATE INDEX events_kind ON events (kind, id);

    CREATE TABLE meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE api_keys (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        prefix     TEXT NOT NULL,
        key_hash   TEXT NOT NULL UNIQUE,
        name       TEXT NOT NULL,
        scopes     TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL,
        revoked_at REAL
    );
    CREATE INDEX api_keys_prefix ON api_keys (prefix);
    """,
)


def current_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: sqlite3.Connection, migrations: Sequence[str] = MIGRATIONS) -> int:
    """Apply every migration the database has not seen yet and return its version."""
    version = current_version(conn)
    if version > len(migrations):
        raise SchemaTooNew(
            f"database is at schema version {version}, this release knows up to {len(migrations)}"
        )
    for number in range(version, len(migrations)):
        script = f"BEGIN;\n{migrations[number]}\nPRAGMA user_version = {number + 1};\nCOMMIT;"
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.rollback()
            raise MigrationError(f"migration {number + 1} failed: {exc}") from exc
    return len(migrations)
