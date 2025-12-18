import pytest

from cartwright.traffic import LockError, LockTable


def test_a_free_node_can_be_locked():
    locks = LockTable()
    assert locks.is_free("x1y0")
    assert locks.try_lock("amr-1", "x1y0")
    assert locks.holder("x1y0") == "amr-1"
    assert not locks.is_free("x1y0")
    assert "x1y0" in locks


def test_a_node_held_by_another_robot_cannot_be_taken():
    locks = LockTable()
    locks.try_lock("amr-1", "x1y0")
    assert not locks.try_lock("amr-2", "x1y0")
    assert locks.holder("x1y0") == "amr-1"


def test_locking_a_node_you_hold_is_idempotent():
    locks = LockTable()
    assert locks.try_lock("amr-1", "x1y0")
    assert locks.try_lock("amr-1", "x1y0")
    assert len(locks) == 1
    assert locks.held_by("amr-1") == {"x1y0"}


def test_available_to_covers_free_and_own_nodes():
    locks = LockTable()
    locks.try_lock("amr-1", "x1y0")
    assert locks.available_to("amr-1", "x1y0")
    assert not locks.available_to("amr-2", "x1y0")
    assert locks.available_to("amr-2", "x2y0")


def test_unlock_frees_the_node_for_others():
    locks = LockTable()
    locks.try_lock("amr-1", "x1y0")
    locks.unlock("amr-1", "x1y0")
    assert locks.is_free("x1y0")
    assert locks.held_by("amr-1") == frozenset()
    assert locks.try_lock("amr-2", "x1y0")


def test_unlock_by_a_non_holder_is_an_error():
    locks = LockTable()
    locks.try_lock("amr-1", "x1y0")
    with pytest.raises(LockError, match="amr-2 does not hold x1y0"):
        locks.unlock("amr-2", "x1y0")
    with pytest.raises(LockError):
        locks.unlock("amr-1", "x9y9")
    assert locks.holder("x1y0") == "amr-1"


def test_release_all_returns_and_frees_every_node_of_a_robot():
    locks = LockTable()
    for node in ("x1y0", "x2y0", "x3y0"):
        locks.try_lock("amr-1", node)
    locks.try_lock("amr-2", "x4y0")
    assert locks.release_all("amr-1") == {"x1y0", "x2y0", "x3y0"}
    assert len(locks) == 1
    assert locks.release_all("amr-1") == frozenset()
    assert locks.holder("x4y0") == "amr-2"


def test_held_by_returns_a_copy():
    locks = LockTable()
    locks.try_lock("amr-1", "x1y0")
    held = locks.held_by("amr-1")
    locks.try_lock("amr-1", "x2y0")
    assert held == {"x1y0"}
    assert locks.held_by("amr-1") == {"x1y0", "x2y0"}


def test_snapshot_is_ordered_by_node():
    locks = LockTable()
    locks.try_lock("amr-2", "x9y0")
    locks.try_lock("amr-1", "x10y0")
    locks.try_lock("amr-1", "x1y0")
    assert list(locks.snapshot()) == ["x10y0", "x1y0", "x9y0"]
    assert locks.snapshot()["x9y0"] == "amr-2"
