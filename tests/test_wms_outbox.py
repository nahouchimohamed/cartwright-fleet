import asyncio
import json

from cartwright.store import SqliteStore
from cartwright.tasks import Task, TaskState
from cartwright.wms import SIGNATURE_HEADER, RetryPolicy, SqliteOutbox, WebhookDispatcher, verify
from cartwright.wms.webhook import PRUNE_EVERY_S
from fleet_helpers import make_fleet, settings
from wms_helpers import SECRET, Receiver, sender_for

NO_PARKING = settings(fleet={"park_idle": False})
LATER = 1e12
"""A time after every retry has come due."""


def add(outbox: SqliteOutbox, task_id: str, number: int, now_s: float = 0.0):
    return outbox.add(
        task_id=task_id,
        event="task.state_changed",
        delivery_id=f"d-{number}",
        body=b"{}",
        now_s=now_s,
    )


def wired(wh, path=":memory:"):
    """A store whose task changes also write their messages, and a fleet saved into it."""
    store = SqliteStore(path)
    outbox = SqliteOutbox(store)
    outbox.install()
    fleet, _ = make_fleet(wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    store.attach(fleet.manager)
    return store, outbox, fleet


def finish(fleet, *tasks: Task) -> None:
    fleet.run_until(
        lambda: all(fleet.manager.task(t.id).state is TaskState.DONE for t in tasks),
        max_ticks=300,
    )


async def drain(dispatcher: WebhookDispatcher) -> int:
    """Run passes until nothing is due. Returns how many passes sent something."""
    passes = 0
    while await dispatcher.run_once(LATER):
        passes += 1
    return passes


class Amnesiac:
    """A queue that loses every result: the process died after the POST, before saving it."""

    def __init__(self, queue: SqliteOutbox) -> None:
        self.queue = queue

    def due(self, now_s: float, limit: int = 100):
        return self.queue.due(now_s, limit)

    def record(self, delivery) -> None:
        pass


# -- the table --------------------------------------------------------------------------------


def test_the_table_comes_with_the_third_migration():
    store = SqliteStore()
    assert store.schema_version >= 3
    assert store.outbox_counts() == {"pending": 0, "dead": 0}


def test_each_task_offers_only_its_oldest_open_message():
    outbox = SqliteOutbox(SqliteStore())
    for number, task_id in enumerate(["t-1", "t-1", "t-2", "t-1"], start=1):
        add(outbox, task_id, number)
    assert [d.delivery_id for d in outbox.due(0.0)] == ["d-1", "d-3"]
    assert outbox.counts() == {"pending": 4, "dead": 0}


def test_a_body_comes_back_byte_for_byte():
    outbox = SqliteOutbox(SqliteStore())
    body = '{"name":"caf\u00e9","n":[1, 2]}'.encode()
    outbox.add(task_id="t-1", event="x", delivery_id="d-1", body=body, now_s=0.0)
    (row,) = outbox.due(0.0)
    assert row.body == body and isinstance(row.body, bytes)


def test_recording_a_result_moves_the_row_on():
    outbox = SqliteOutbox(SqliteStore())
    add(outbox, "t-1", 1)
    add(outbox, "t-1", 2)
    first = outbox.due(0.0)[0]
    first.attempts, first.next_attempt_at, first.last_error = 1, 5.0, "HTTP 503"
    outbox.record(first)
    assert outbox.due(4.9) == []
    (again,) = outbox.due(5.0)
    assert (again.delivery_id, again.attempts, again.last_error) == ("d-1", 1, "HTTP 503")
    first.delivered_at = 6.0
    outbox.record(first)
    assert [d.delivery_id for d in outbox.due(6.0)] == ["d-2"]
    assert outbox.counts() == {"pending": 1, "dead": 0}


def test_a_dead_letter_can_be_revived_once():
    outbox = SqliteOutbox(SqliteStore())
    add(outbox, "t-1", 1)
    letter = outbox.due(0.0)[0]
    letter.attempts, letter.dead_at, letter.last_error = 4, 9.0, "HTTP 404"
    outbox.record(letter)
    assert outbox.counts() == {"pending": 0, "dead": 1}
    assert outbox.dead()[0].last_error == "HTTP 404"
    revived = outbox.retry(letter.id)
    assert revived is not None
    assert (revived.attempts, revived.dead_at, revived.last_error) == (0, None, None)
    assert outbox.counts() == {"pending": 1, "dead": 0}
    assert outbox.retry(letter.id) is None
    assert outbox.retry(999) is None


def test_only_old_deliveries_are_pruned():
    outbox = SqliteOutbox(SqliteStore())
    for number in range(1, 5):
        add(outbox, f"t-{number}", number)
    rows = {d.delivery_id: d for d in outbox.due(0.0)}
    rows["d-1"].delivered_at = 10.0
    rows["d-2"].delivered_at = 50.0
    rows["d-3"].dead_at = 10.0
    for row in rows.values():
        outbox.record(row)
    assert outbox.prune(delivered_before=30.0) == 1
    assert outbox.counts() == {"pending": 1, "dead": 1}
    assert outbox.prune(delivered_before=30.0) == 0
    assert outbox.prune(delivered_before=60.0) == 1


# -- written with the change ------------------------------------------------------------------


async def test_changes_and_their_messages_are_saved_together(corridor_wh):
    store, outbox, fleet = wired(corridor_wh)
    mine = fleet.manager.submit(Task.transport("x2y0", "x6y0", external_ref="WMS-1001"))
    own = fleet.manager.submit(Task.transport("x2y0", "x4y0"))
    finish(fleet, mine, own)
    assert store.get_task(mine.id).state is TaskState.DONE
    assert outbox.counts() == {"pending": 3, "dead": 0}
    receiver = Receiver(200)
    dispatcher = WebhookDispatcher(outbox, sender_for(receiver))
    assert await drain(dispatcher) == 3
    assert receiver.states() == ["ASSIGNED", "IN_PROGRESS", "DONE"]
    assert all(verify(r.content, SECRET, r.headers[SIGNATURE_HEADER]) for r in receiver.requests)
    assert {json.loads(r.content)["task"]["external_ref"] for r in receiver.requests} == {
        "WMS-1001"
    }
    assert outbox.counts() == {"pending": 0, "dead": 0}


def test_a_message_that_cannot_be_written_rolls_the_change_back(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    store = SqliteStore()
    store.attach(fleet.manager)

    def refuse(event, manager):
        raise RuntimeError("disk full")

    store.on_record(refuse)
    fleet.manager.submit(Task.transport("x2y0", "x6y0", external_ref="WMS-1001"))
    assert store.get_task("t-00001") is None
    assert store.events() == []
    assert fleet.manager.bus.handler_errors == 1


async def test_unsent_messages_survive_a_restart_and_a_lost_answer_means_a_repeat(
    tmp_path, corridor_wh
):
    path = tmp_path / "cartwright.db"
    store, outbox, fleet = wired(corridor_wh, path)
    task = fleet.manager.submit(Task.transport("x2y0", "x6y0", external_ref="WMS-1001"))
    finish(fleet, task)
    before = Receiver(200)
    await WebhookDispatcher(Amnesiac(outbox), sender_for(before)).run_once(LATER)
    store.close()

    after = Receiver(200)
    dispatcher = WebhookDispatcher(SqliteOutbox(SqliteStore(path)), sender_for(after))
    assert await drain(dispatcher) == 3
    assert len(before.seen()) == 1 and after.seen()[0] == before.seen()[0]
    assert len(set(after.seen())) == 3
    assert after.states() == ["ASSIGNED", "IN_PROGRESS", "DONE"]


# -- results are kept -------------------------------------------------------------------------


async def test_the_retry_schedule_is_kept_in_the_database():
    store = SqliteStore()
    outbox = SqliteOutbox(store)
    add(outbox, "t-1", 1)
    policy = RetryPolicy(base_delay_s=2.0, jitter=0.0)
    dispatcher = WebhookDispatcher(outbox, sender_for(Receiver(503)), policy=policy)
    await dispatcher.run_once(10.0)
    assert store.due_outbox(11.9) == []
    (row,) = store.due_outbox(12.0)
    assert (row.attempts, row.last_error) == (1, "HTTP 503")


async def test_a_dead_letter_is_parked_and_can_be_sent_again():
    outbox = SqliteOutbox(SqliteStore())
    add(outbox, "t-1", 1)
    receiver = Receiver(400, 200)
    dispatcher = WebhookDispatcher(outbox, sender_for(receiver))
    await dispatcher.run_once(0.0)
    assert outbox.counts() == {"pending": 0, "dead": 1}
    (letter,) = outbox.dead()
    assert (letter.last_error, letter.attempts) == ("HTTP 400", 1)
    assert outbox.retry(letter.id) is not None
    assert await dispatcher.run_once(1.0) == 1
    assert outbox.counts() == {"pending": 0, "dead": 0}
    assert receiver.seen() == ["d-1", "d-1"]


async def test_the_loop_prunes_what_went_through_long_ago():
    class Spy:
        def __init__(self) -> None:
            self.pruned: list[float] = []

        def due(self, now_s, limit=100):
            return []

        def prune(self, delivered_before):
            self.pruned.append(delivered_before)
            return 0

    clock = [0.0]
    spy = Spy()
    dispatcher = WebhookDispatcher(
        spy, sender_for(Receiver(200)), clock=lambda: clock[0], retention_s=100.0
    )
    loop = asyncio.create_task(dispatcher.run(poll_s=0.001))
    await asyncio.sleep(0.03)
    assert spy.pruned == []
    clock[0] = PRUNE_EVERY_S + 500
    await asyncio.sleep(0.05)
    loop.cancel()
    assert spy.pruned == [clock[0] - 100.0]
