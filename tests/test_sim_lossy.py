import random

import pytest

from cartwright.fleet import Outbound
from cartwright.protocol.enums import BlockingType, Topic
from cartwright.protocol.messages import Action, InstantActions
from cartwright.sim import Link, LinkQuality, LossyHub, SimRobot
from sim_helpers import states_of


def link(seed=1, **quality):
    return Link(LinkQuality(**quality), random.Random(seed))


def run_through(quality, count=200, seed=1):
    """Push one message per second through a link and collect what comes out each second."""
    through = link(seed, **quality)
    arrived = []
    for second in range(count):
        through.push(second, float(second))
        arrived.extend(through.due(float(second)))
    arrived.extend(through.due(count + 1000.0))
    return through, arrived


def test_a_clean_link_passes_everything_at_once_and_in_order():
    through, arrived = run_through({})
    assert arrived == list(range(200))
    assert (through.sent, through.dropped, through.duplicated, through.delivered) == (
        200,
        0,
        0,
        200,
    )


def test_about_the_given_share_of_messages_is_dropped():
    through, arrived = run_through({"drop": 0.3}, count=2000)
    assert 500 < through.dropped < 700
    assert len(arrived) == 2000 - through.dropped
    assert arrived == sorted(arrived)


def test_duplicated_messages_arrive_twice():
    through, arrived = run_through({"duplicate": 0.25}, count=1000)
    assert 180 < through.duplicated < 320
    assert len(arrived) == 1000 + through.duplicated
    assert set(arrived) == set(range(1000))


def test_a_message_waits_for_its_delay():
    through = link(delay_s=2.0)
    through.push("order", 10.0)
    assert through.due(11.9) == [] and len(through) == 1
    assert through.due(12.0) == ["order"] and len(through) == 0


def test_jitter_never_adds_more_than_it_says():
    through = link(delay_s=1.0, jitter_s=2.0)
    for index in range(100):
        through.push(index, 0.0)
    assert through.due(0.99) == []
    assert len(through.due(3.0)) == 100


def test_a_held_back_message_is_overtaken_by_later_ones():
    through, arrived = run_through({"reorder": 0.3, "reorder_hold_s": 3.0}, count=300)
    assert sorted(arrived) == list(range(300))
    assert arrived != sorted(arrived)
    late = [b for a, b in zip(arrived, arrived[1:], strict=False) if b < a]
    assert late, "something arrived after a message that was sent later"


def test_the_same_seed_loses_the_same_messages():
    quality = {"drop": 0.2, "duplicate": 0.1, "reorder": 0.1, "jitter_s": 1.0}
    again = run_through(quality, seed=7)[1]
    assert again == run_through(quality, seed=7)[1]
    assert again != run_through(quality, seed=8)[1]


def test_features_that_are_off_do_not_use_up_random_numbers():
    only_drop = run_through({"drop": 0.2}, seed=3)[1]
    with_idle_options = run_through({"drop": 0.2, "duplicate": 0.0, "reorder": 0.0}, seed=3)[1]
    assert only_drop == with_idle_options


@pytest.mark.parametrize("field", ["drop", "duplicate", "reorder"])
@pytest.mark.parametrize("value", [-0.1, 1.0, 2.0])
def test_a_probability_must_be_at_least_zero_and_below_one(field, value):
    with pytest.raises(ValueError, match=f"{field} must be at least 0 and below 1"):
        LinkQuality(**{field: value})


@pytest.mark.parametrize("field", ["delay_s", "jitter_s", "reorder_hold_s"])
def test_a_time_cannot_be_negative(field):
    with pytest.raises(ValueError, match=f"{field} must not be negative"):
        LinkQuality(**{field: -1.0})


# -- the hub ------------------------------------------------------------------------------------


def state_request(robot):
    message = InstantActions(
        header_id=0,
        timestamp="2026-03-02T09:30:00.000Z",
        manufacturer="cartwright",
        serial_number=robot.serial,
        actions=[
            Action(action_type="stateRequest", action_id="i-1", blocking_type=BlockingType.NONE)
        ],
    )
    return Outbound(robot.serial, Topic.INSTANT_ACTIONS, message.to_wire())


def test_messages_to_a_robot_are_delayed_by_the_down_link(corridor_wh):
    hub = LossyHub(down=LinkQuality(delay_s=2.0))
    robot = hub.add(SimRobot("amr-1", corridor_wh, "x0y0"))
    assert hub.deliver([state_request(robot)], 0.0) == 0
    assert hub.deliver([], 1.0) == 0
    assert hub.deliver([], 2.0) == 1
    assert len(states_of(robot.step(3.0))) == 2


def test_states_from_a_robot_are_delayed_by_the_up_link(corridor_wh):
    hub = LossyHub(up=LinkQuality(delay_s=2.0))
    hub.add(SimRobot("amr-1", corridor_wh, "x0y0"))
    first = hub.step(1.0)
    second = hub.step(2.0)
    third = hub.step(3.0)
    assert first == [] and second == []
    assert [u.topic for u in third] == [Topic.CONNECTION, Topic.STATE]


def test_the_two_directions_are_independent(corridor_wh):
    hub = LossyHub(down=LinkQuality(drop=0.5), seed=4)
    robot = hub.add(SimRobot("amr-1", corridor_wh, "x0y0"))
    delivered = sum(hub.deliver([state_request(robot)], float(t)) for t in range(200))
    assert delivered == hub.down.delivered and 60 < delivered < 140
    assert all(hub.step(float(t)) for t in range(200))


def test_an_unknown_robot_still_counts_as_dropped_by_the_hub(corridor_wh):
    hub = LossyHub()
    ghost = SimRobot("ghost", corridor_wh, "x0y0")
    assert hub.deliver([state_request(ghost)], 0.0) == 0
    assert hub.dropped == 1
