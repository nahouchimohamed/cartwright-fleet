from cartwright.traffic.controller import _waits_on


def test_waits_on_follows_the_chain_to_the_target():
    waits = {"a": "b", "b": "c", "c": "d"}
    assert _waits_on(waits, "a", "d")
    assert _waits_on(waits, "b", "c")


def test_waits_on_is_false_for_robots_that_do_not_wait_for_the_target():
    waits = {"a": "b", "b": "c"}
    assert not _waits_on(waits, "c", "a")
    assert not _waits_on(waits, "a", "z")
    assert not _waits_on({}, "a", "b")


def test_waits_on_ends_on_a_cycle_that_does_not_contain_the_target():
    waits = {"a": "b", "b": "c", "c": "b"}
    assert not _waits_on(waits, "a", "z")
