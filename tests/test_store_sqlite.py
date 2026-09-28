import json
import threading

import pytest

from cartwright.store import DuplicateExternalRef, SqliteStore, StoreError
from cartwright.tasks import Requirements, Task, TaskState
from cartwright.traffic import Blockage


@pytest.fixture
def store():
    return SqliteStore()


def make(task_id, **fields):
    task = Task.transport("x1y0", "x2y0", id=task_id, **fields)
    task.created_at_s = task.updated_at_s = 5.0
    return task


class TestTasks:
    def test_a_task_comes_back_as_it_went_in(self, store):
        task = Task.pick_assist(
            [("x2y0", "SKU-1", 3), ("x4y0", "SKU-2", 1)],
            "x6y0",
            id="t-1",
            priority=8,
            external_ref="WMS-9",
            requirements=Requirements(totes=2, classes=["cold"]),
        )
        task.transition(TaskState.ASSIGNED, 3.0, robot="amr-1")
        store.save_task(task)
        assert store.get_task("t-1") == task

    def test_saving_again_replaces_the_stored_task(self, store):
        task = make("t-1")
        store.save_task(task)
        task.transition(TaskState.ASSIGNED, 9.0, robot="amr-2")
        store.save_task(task)
        assert store.count_tasks() == 1
        stored = store.get_task("t-1")
        assert stored.state is TaskState.ASSIGNED and stored.robot == "amr-2"

    def test_unknown_tasks_are_none(self, store):
        assert store.get_task("t-404") is None
        assert store.find_task_by_ref("nope") is None

    def test_tasks_are_found_by_external_ref(self, store):
        store.save_task(make("t-1", external_ref="WMS-1"))
        store.save_task(make("t-2", external_ref="WMS-2"))
        assert store.find_task_by_ref("WMS-2").id == "t-2"

    def test_an_external_ref_belongs_to_one_task(self, store):
        store.save_task(make("t-1", external_ref="WMS-1"))
        with pytest.raises(DuplicateExternalRef) as raised:
            store.save_task(make("t-2", external_ref="WMS-1"))
        assert raised.value.external_ref == "WMS-1"
        assert store.get_task("t-2") is None

    def test_tasks_without_a_ref_do_not_collide(self, store):
        store.save_task(make("t-1"))
        store.save_task(make("t-2"))
        assert store.count_tasks() == 2

    def test_a_task_needs_an_id(self, store):
        with pytest.raises(StoreError, match="needs an id"):
            store.save_task(make(""))

    def test_listing_keeps_the_order_tasks_were_first_saved(self, store):
        for task_id in ("t-3", "t-1", "t-2"):
            store.save_task(make(task_id))
        later = store.get_task("t-3")
        later.transition(TaskState.CANCELLED, 8.0)
        store.save_task(later)
        assert [t.id for t in store.list_tasks()] == ["t-3", "t-1", "t-2"]

    def test_listing_can_filter_by_state(self, store):
        queued, done = make("t-1"), make("t-2")
        done.transition(TaskState.CANCELLED, 6.0)
        store.save_task(queued)
        store.save_task(done)
        assert [t.id for t in store.list_tasks(TaskState.QUEUED)] == ["t-1"]
        both = store.list_tasks([TaskState.QUEUED, TaskState.CANCELLED])
        assert [t.id for t in both] == ["t-1", "t-2"]
        assert store.list_tasks([]) == []


class TestEvents:
    def test_events_come_back_oldest_first_with_their_payload(self, store):
        first = store.append_event(1.0, "task_state_changed", {"task_id": "t-1", "new": "QUEUED"})
        second = store.append_event(2.5, "robot_state_changed", {"serial": "amr-1"})
        events = store.events()
        assert [e.id for e in events] == [first, second]
        assert events[0].payload == {"task_id": "t-1", "new": "QUEUED"}
        assert (events[1].at_s, events[1].kind) == (2.5, "robot_state_changed")

    def test_ids_grow_and_are_never_reused(self, store):
        ids = [store.append_event(float(i), "x", {}) for i in range(5)]
        assert ids == sorted(set(ids))

    def test_reading_continues_after_an_id(self, store):
        ids = [store.append_event(float(i), "x", {"i": i}) for i in range(5)]
        rest = store.events(after_id=ids[2])
        assert [e.payload["i"] for e in rest] == [3, 4]

    def test_events_can_be_filtered_by_kind_and_limited(self, store):
        for i in range(6):
            store.append_event(float(i), "even" if i % 2 == 0 else "odd", {"i": i})
        assert [e.payload["i"] for e in store.events(kind="odd")] == [1, 3, 5]
        assert [e.payload["i"] for e in store.events(limit=2)] == [0, 1]


class TestMeta:
    def test_values_are_stored_by_key(self, store):
        assert store.get_meta("order_seq") is None
        assert store.get_meta("order_seq", "0") == "0"
        store.set_meta("order_seq", "12")
        store.set_meta("order_seq", "13")
        assert store.get_meta("order_seq") == "13"


class TestTransactions:
    def test_writes_in_a_block_commit_together(self, store):
        with store.transaction():
            store.save_task(make("t-1"))
            store.append_event(1.0, "x", {})
        assert store.count_tasks() == 1 and len(store.events()) == 1

    def test_an_error_rolls_everything_back(self, store):
        with pytest.raises(RuntimeError), store.transaction():
            store.save_task(make("t-1"))
            store.append_event(1.0, "x", {})
            raise RuntimeError("boom")
        assert store.count_tasks() == 0 and store.events() == []

    def test_nested_blocks_join_the_outer_one(self, store):
        with pytest.raises(RuntimeError), store.transaction():
            with store.transaction():
                store.save_task(make("t-1"))
            store.save_task(make("t-2"))
            raise RuntimeError("boom")
        assert store.count_tasks() == 0

    def test_the_store_works_after_a_rollback(self, store):
        with pytest.raises(RuntimeError), store.transaction():
            raise RuntimeError("boom")
        store.save_task(make("t-1"))
        assert store.count_tasks() == 1


def test_several_threads_can_share_one_store(tmp_path):
    store = SqliteStore(tmp_path / "fleet.db")
    errors = []

    def work(worker):
        try:
            for i in range(40):
                store.save_task(make(f"t-{worker}-{i}"))
                store.append_event(float(i), "x", {"worker": worker})
        except Exception as exc:  # pragma: no cover - only reached on failure
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert store.count_tasks() == 160 and len(store.events(limit=1000)) == 160


class TestBlockages:
    def test_closed_nodes_come_back_as_they_went_in(self, store):
        saved = [Blockage("x2y0", "api", 5.0, None), Blockage("x4y0", "robot:amr-1", 7.0, 70.5)]
        store.save_blockages(saved)
        assert store.load_blockages() == saved

    def test_nothing_saved_means_nothing_closed(self, store):
        assert store.load_blockages() == []

    def test_saving_replaces_what_was_saved(self, store):
        store.save_blockages([Blockage("x2y0", "api", 5.0)])
        store.save_blockages([])
        assert store.load_blockages() == []

    def test_an_entry_that_cannot_be_read_is_skipped(self, store):
        good = {"node": "x2y0", "source": "api", "since_s": 1, "expires_s": None}
        store.set_meta("blockages", json.dumps([good, {"node": "x4y0"}, "junk"]))
        assert [b.node for b in store.load_blockages()] == ["x2y0"]

    def test_text_that_is_not_json_is_ignored(self, store):
        store.set_meta("blockages", "{not json")
        assert store.load_blockages() == []
