import sqlite3

import pytest

from cartwright.store import MIGRATIONS, MigrationError, SchemaTooNew, SqliteStore, migrate
from cartwright.store.migrations import current_version


def tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row[0] for row in rows}


def test_a_new_database_gets_every_migration():
    store = SqliteStore()
    assert store.schema_version == len(MIGRATIONS)
    assert {"tasks", "events", "meta"} <= tables(store._conn)


def test_reopening_a_database_keeps_its_data_and_version(tmp_path):
    path = tmp_path / "fleet.db"
    first = SqliteStore(path)
    first.set_meta("order_seq", "41")
    first.close()
    second = SqliteStore(path)
    assert second.schema_version == len(MIGRATIONS)
    assert second.get_meta("order_seq") == "41"


def test_file_databases_use_the_write_ahead_log(tmp_path):
    store = SqliteStore(tmp_path / "fleet.db")
    mode = store._conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode == "wal"


def test_migrations_run_in_order_from_the_stored_version():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    steps = ["CREATE TABLE a (x INTEGER);", "ALTER TABLE a ADD COLUMN y TEXT;"]
    assert migrate(conn, steps[:1]) == 1
    assert current_version(conn) == 1
    assert migrate(conn, steps) == 2
    assert [row[1] for row in conn.execute("PRAGMA table_info(a)")] == ["x", "y"]


def test_a_current_database_is_left_alone():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    steps = ["CREATE TABLE a (x INTEGER);"]
    migrate(conn, steps)
    conn.execute("INSERT INTO a VALUES (1)")
    assert migrate(conn, steps) == 1
    assert conn.execute("SELECT COUNT(*) FROM a").fetchone()[0] == 1


def test_a_failing_migration_is_rolled_back_with_its_version_bump():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    steps = [
        "CREATE TABLE a (x INTEGER);",
        "CREATE TABLE b (x INTEGER); INSERT INTO missing VALUES (1);",
    ]
    with pytest.raises(MigrationError, match="migration 2 failed"):
        migrate(conn, steps)
    assert current_version(conn) == 1
    assert "b" not in tables(conn)
    assert "a" in tables(conn)


def test_a_database_from_a_newer_release_is_refused(tmp_path):
    path = tmp_path / "fleet.db"
    SqliteStore(path).close()
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaTooNew, match="schema version"):
        SqliteStore(path)


def test_the_shipped_migrations_are_not_empty():
    assert all(step.strip() for step in MIGRATIONS)
