from cartwright.events import (
    DeadlockDetected,
    Event,
    EventBus,
    TaskStateChanged,
    event_kind,
    event_to_dict,
)


def make_event(task_id="t1"):
    return TaskStateChanged(at_s=1.5, task_id=task_id, old="QUEUED", new="ASSIGNED", robot="amr-1")


def test_subscribers_are_called_in_order():
    bus = EventBus()
    seen = []
    bus.subscribe(TaskStateChanged, lambda e: seen.append(("a", e.task_id)))
    bus.subscribe(TaskStateChanged, lambda e: seen.append(("b", e.task_id)))
    bus.publish(make_event())
    assert seen == [("a", "t1"), ("b", "t1")]


def test_subscription_is_by_type():
    bus = EventBus()
    tasks, everything = [], []
    bus.subscribe(TaskStateChanged, tasks.append)
    bus.subscribe(Event, everything.append)
    bus.publish(make_event())
    bus.publish(DeadlockDetected(at_s=2.0, robots=("a", "b")))
    assert len(tasks) == 1
    assert len(everything) == 2


def test_unsubscribe_stops_delivery_and_is_idempotent():
    bus = EventBus()
    seen = []
    unsubscribe = bus.subscribe(Event, seen.append)
    bus.publish(make_event())
    unsubscribe()
    unsubscribe()
    bus.publish(make_event())
    assert len(seen) == 1


def test_failing_subscriber_is_isolated():
    bus = EventBus()
    seen = []

    def broken(event):
        raise RuntimeError("boom")

    bus.subscribe(Event, broken)
    bus.subscribe(Event, seen.append)
    bus.publish(make_event())
    assert len(seen) == 1
    assert bus.handler_errors == 1


def test_subscribing_during_publish_does_not_receive_current_event():
    bus = EventBus()
    late = []

    def add_late(event):
        bus.subscribe(Event, late.append)

    bus.subscribe(Event, add_late)
    bus.publish(make_event())
    assert late == []
    bus.publish(make_event())
    assert len(late) == 1


def test_event_to_dict_has_kind_and_plain_values():
    data = event_to_dict(DeadlockDetected(at_s=3.0, robots=("a", "b")))
    assert data == {"kind": "deadlock_detected", "at_s": 3.0, "robots": ["a", "b"]}
    assert event_kind(make_event()) == "task_state_changed"
