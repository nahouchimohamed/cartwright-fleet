import pytest

from cartwright.traffic import TrafficController


def line(a: int, b: int) -> list[str]:
    step = 1 if b >= a else -1
    return [f"x{i}y0" for i in range(a, b + step, step)]


def head_on(corridor_wh, *, west_priority=0, east_priority=0, west="west", east="east"):
    """Two robots that both want the middle of the corridor: x1 to x4 against x5 to x2."""
    traffic = TrafficController(corridor_wh)
    traffic.add_robot(west, "x1y0", priority=west_priority)
    traffic.add_robot(east, "x5y0", priority=east_priority)
    traffic.set_route(west, line(1, 4))
    traffic.set_route(east, line(5, 2))
    return traffic


def test_the_higher_priority_robot_gets_the_contested_nodes(corridor_wh):
    traffic = head_on(corridor_wh, west_priority=2, east_priority=6)
    traffic.step()
    assert traffic.released("east") == tuple(line(5, 2))
    assert traffic.released("west") == ("x1y0",)
    assert traffic.blocked_by("west") == "east"


def test_priority_beats_the_serial(corridor_wh):
    traffic = head_on(corridor_wh, west_priority=6, east_priority=2, west="zulu", east="alpha")
    traffic.step()
    assert traffic.released("zulu") == tuple(line(1, 4))
    assert traffic.blocked_by("alpha") == "zulu"


def test_equal_priority_and_wait_fall_back_to_the_serial(corridor_wh):
    traffic = head_on(corridor_wh, west="alpha", east="zulu")
    traffic.step()
    assert traffic.released("alpha") == tuple(line(1, 4))
    assert traffic.released("zulu") == ("x5y0",)


def test_the_longer_wait_wins_before_the_serial(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("blocker", "x3y0")
    traffic.add_robot("zulu", "x2y0")
    traffic.set_route("zulu", line(2, 4))
    for _ in range(3):
        traffic.step()
    assert traffic.wait_ticks("zulu") == 3
    traffic.add_robot("alpha", "x4y0")
    traffic.set_route("alpha", line(4, 2))
    traffic.remove_robot("blocker")
    traffic.step()
    assert traffic.released("zulu") == ("x2y0", "x3y0")
    assert traffic.blocked_by("alpha") == "zulu"
    assert traffic.released("alpha") == ("x4y0",)


def test_the_outcome_does_not_depend_on_registration_order(corridor_wh):
    def build(order):
        traffic = TrafficController(corridor_wh)
        starts = {"a": ("x1y0", line(1, 4)), "b": ("x5y0", line(5, 2)), "c": ("x0y0", line(0, 1))}
        for serial in order:
            traffic.add_robot(serial, starts[serial][0])
        for serial in order:
            traffic.set_route(serial, starts[serial][1])
        traffic.step()
        return {serial: traffic.released(serial) for serial in "abc"}

    assert build("abc") == build("cba") == build("bca")


def test_wait_ticks_count_consecutive_stalled_steps_and_reset_on_progress(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("blocker", "x1y0")
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 3))
    for expected in (1, 2, 3):
        traffic.step()
        assert traffic.wait_ticks("a") == expected
    traffic.remove_robot("blocker")
    traffic.step()
    assert traffic.wait_ticks("a") == 0


def test_a_robot_that_can_still_move_is_not_waiting(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("blocker", "x3y0")
    traffic.add_robot("a", "x0y0")
    traffic.set_route("a", line(0, 5))
    traffic.step()
    traffic.step()
    assert traffic.released("a") == tuple(line(0, 2))
    assert traffic.blocked_by("a") == "blocker"
    assert traffic.wait_ticks("a") == 0


def test_changed_robots_are_reported_sorted_by_serial(corridor_wh):
    traffic = head_on(corridor_wh, west_priority=1, east_priority=5, west="amr-9", east="amr-1")
    traffic.add_robot("amr-5", "x0y0")
    traffic.set_route("amr-5", ["x0y0", "x1y0"])
    result = traffic.step()
    assert result.changed == ("amr-1",)


@pytest.mark.parametrize("priority", [0, 3, 9])
def test_priority_is_reported(corridor_wh, priority):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("a", "x0y0", priority=priority)
    assert traffic.priority("a") == priority
