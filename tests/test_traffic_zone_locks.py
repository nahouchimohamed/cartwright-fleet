import pytest

from cartwright.traffic import LockError, LockTable
from cartwright.traffic.locks import ZoneLimit

ZONE = frozenset({"a", "b", "c"})


@pytest.fixture
def locks():
    return LockTable([ZoneLimit("aisle", ZONE, 2)])


def test_a_zone_takes_robots_up_to_its_capacity(locks):
    assert locks.try_lock("r1", "a")
    assert locks.try_lock("r2", "b")
    assert not locks.try_lock("r3", "c")
    assert locks.holder("c") is None
    assert locks.occupants("aisle") == ("r1", "r2")


def test_a_robot_already_inside_may_take_more_nodes(locks):
    assert locks.try_lock("r1", "a")
    assert locks.try_lock("r2", "b")
    assert locks.try_lock("r1", "c")
    assert locks.occupants("aisle") == ("r1", "r2")


def test_nodes_outside_the_zone_are_not_limited(locks):
    assert locks.try_lock("r1", "a")
    assert locks.try_lock("r2", "b")
    assert locks.try_lock("r3", "outside")


def test_leaving_the_zone_makes_room(locks):
    locks.try_lock("r1", "a")
    locks.try_lock("r2", "b")
    locks.unlock("r1", "a")
    assert locks.occupants("aisle") == ("r2",)
    assert locks.try_lock("r3", "a")


def test_a_robot_stays_inside_until_it_holds_no_node_of_the_zone(locks):
    locks.try_lock("r1", "a")
    locks.try_lock("r1", "b")
    locks.try_lock("r2", "c")
    locks.unlock("r1", "a")
    assert locks.occupants("aisle") == ("r1", "r2")
    assert not locks.try_lock("r3", "a")
    locks.unlock("r1", "b")
    assert locks.try_lock("r3", "a")


def test_release_all_empties_the_zone_of_that_robot(locks):
    locks.try_lock("r1", "a")
    locks.try_lock("r1", "b")
    locks.try_lock("r2", "c")
    locks.release_all("r1")
    assert locks.occupants("aisle") == ("r2",)


def test_available_to_takes_the_capacity_into_account(locks):
    locks.try_lock("r1", "a")
    locks.try_lock("r2", "b")
    assert not locks.available_to("r3", "c")
    assert locks.available_to("r1", "c")
    assert locks.available_to("r3", "outside")


def test_full_zone_names_the_zone_that_is_in_the_way(locks):
    locks.try_lock("r1", "a")
    locks.try_lock("r2", "b")
    assert locks.full_zone("r3", "c") == "aisle"
    assert locks.full_zone("r1", "c") is None
    assert locks.full_zone("r3", "outside") is None


def test_force_lock_places_a_robot_in_a_full_zone(locks):
    locks.try_lock("r1", "a")
    locks.try_lock("r2", "b")
    assert locks.force_lock("r3", "c")
    assert locks.occupants("aisle") == ("r1", "r2", "r3")
    assert locks.full_zone("r4", "a") == "aisle"


def test_force_lock_still_respects_the_holder(locks):
    locks.try_lock("r1", "a")
    assert not locks.force_lock("r2", "a")


def test_overlapping_zones_must_all_have_room():
    locks = LockTable(
        [ZoneLimit("west", frozenset({"a", "b"}), 1), ZoneLimit("east", frozenset({"b", "c"}), 2)]
    )
    assert locks.try_lock("r1", "a")
    assert not locks.try_lock("r2", "b")
    assert locks.try_lock("r2", "c")
    assert locks.try_lock("r3", "b") is False
    assert locks.full_zone("r3", "b") == "west"


def test_a_zone_limit_must_have_a_unique_name_and_a_positive_capacity():
    with pytest.raises(LockError, match="duplicate zone"):
        LockTable([ZoneLimit("z", ZONE, 1), ZoneLimit("z", ZONE, 1)])
    with pytest.raises(LockError, match="capacity of at least 1"):
        LockTable([ZoneLimit("z", ZONE, 0)])


def test_zone_queries_list_what_was_configured(locks):
    assert locks.zones() == ("aisle",)
    assert locks.capacity("aisle") == 2
    assert LockTable().zones() == ()
