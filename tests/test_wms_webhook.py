import json
import random

import httpx
import pytest

from cartwright.events import TaskStateChanged
from cartwright.tasks import Task, TaskState
from cartwright.wms import (
    DELIVERY_HEADER,
    EVENT_HEADER,
    SIGNATURE_HEADER,
    Delivery,
    MemoryQueue,
    Outcome,
    RetryPolicy,
    WebhookDispatcher,
    WebhookSender,
    sign,
    task_event,
    verify,
)
from fleet_helpers import make_fleet, settings

URL = "https://wms.example.com/hooks/cartwright"
SECRET = "whsec-test"
NO_PARKING = settings(fleet={"park_idle": False})


class Receiver:
    """A WMS endpoint that answers from a script and remembers every request."""

    def __init__(self, *answers: int | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    def seen(self) -> list[str]:
        return [request.headers[DELIVERY_HEADER] for request in self.requests]


def sender_for(receiver: Receiver) -> WebhookSender:
    client = httpx.AsyncClient(transport=httpx.MockTransport(receiver))
    return WebhookSender(URL, SECRET, client=client)


def delivery(task_id: str = "t-00001", number: int = 1, body: bytes = b'{"n":1}') -> Delivery:
    return Delivery(number, f"d-{number}", task_id, "task.state_changed", body, created_at=0.0)


def dispatcher_for(receiver: Receiver, **policy) -> tuple[WebhookDispatcher, MemoryQueue]:
    queue = MemoryQueue()
    options = {"max_retries": 3, "base_delay_s": 1.0, "max_delay_s": 8.0, "jitter": 0.0}
    dispatcher = WebhookDispatcher(
        queue, sender_for(receiver), policy=RetryPolicy(**{**options, **policy})
    )
    return dispatcher, queue


def enqueue(queue: MemoryQueue, task_id: str, number: int) -> Delivery:
    return queue.add(
        task_id=task_id, event="task.state_changed", delivery_id=f"d-{number}", body=b"{}", now_s=0
    )


# -- signing ----------------------------------------------------------------------------------


def test_signature_matches_a_published_hmac_vector():
    body = b"The quick brown fox jumps over the lazy dog"
    expected = "sha256=f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8"
    assert sign(body, "key") == expected


def test_verify_accepts_what_sign_made_and_nothing_else():
    body = b'{"state":"DONE"}'
    signature = sign(body, SECRET)
    assert verify(body, SECRET, signature)
    assert not verify(body + b" ", SECRET, signature)
    assert not verify(body, "another-secret", signature)
    assert not verify(body, SECRET, signature.removeprefix("sha256="))
    assert not verify(body, SECRET, "sha256=\u00e9")


# -- retry timing -----------------------------------------------------------------------------


def test_delay_doubles_until_the_cap():
    policy = RetryPolicy(base_delay_s=1.0, max_delay_s=10.0, jitter=0.0)
    assert [policy.delay(retry) for retry in range(1, 7)] == [1, 2, 4, 8, 10, 10]


def test_jitter_stays_inside_its_band():
    policy = RetryPolicy(base_delay_s=4.0, max_delay_s=60.0, jitter=0.25)
    rng = random.Random(7)
    delays = [policy.delay(1, rng) for _ in range(200)]
    assert all(3.0 <= delay <= 5.0 for delay in delays)
    assert len(set(delays)) > 100


# -- one attempt ------------------------------------------------------------------------------


async def test_the_request_is_signed_and_carries_the_delivery_id():
    receiver = Receiver(204)
    item = delivery(body=b'{"task":"t-00001"}')
    result = await sender_for(receiver).send(item)
    assert result.outcome is Outcome.DELIVERED and result.status == 204
    (request,) = receiver.requests
    assert str(request.url) == URL and request.method == "POST"
    assert request.content == item.body
    assert request.headers["content-type"] == "application/json"
    assert request.headers["user-agent"].startswith("cartwright/")
    assert request.headers[EVENT_HEADER] == "task.state_changed"
    assert request.headers[DELIVERY_HEADER] == "d-1"
    assert verify(request.content, SECRET, request.headers[SIGNATURE_HEADER])


@pytest.mark.parametrize("status", [200, 201, 202, 204])
async def test_success_answers_are_delivered(status):
    assert (await sender_for(Receiver(status)).send(delivery())).outcome is Outcome.DELIVERED


@pytest.mark.parametrize("status", [408, 425, 429, 500, 502, 503, 504])
async def test_answers_that_may_pass_are_retried(status):
    result = await sender_for(Receiver(status)).send(delivery())
    assert result.outcome is Outcome.RETRY
    assert result.status == status and result.error == f"HTTP {status}"


@pytest.mark.parametrize("status", [301, 400, 401, 403, 404, 410, 422])
async def test_answers_that_will_not_change_are_dead_at_once(status):
    result = await sender_for(Receiver(status)).send(delivery())
    assert result.outcome is Outcome.DEAD
    assert result.status == status


async def test_a_timeout_is_retried():
    result = await sender_for(Receiver(httpx.ReadTimeout("slow"))).send(delivery())
    assert result.outcome is Outcome.RETRY and result.error == "timed out"


async def test_a_refused_connection_is_retried_with_its_reason():
    result = await sender_for(Receiver(httpx.ConnectError("refused"))).send(delivery())
    assert result.outcome is Outcome.RETRY
    assert result.status is None and "ConnectError: refused" in result.error


# -- the dispatcher ---------------------------------------------------------------------------


async def test_a_delivery_that_goes_through_leaves_the_queue():
    dispatcher, queue = dispatcher_for(Receiver(200))
    item = enqueue(queue, "t-1", 1)
    assert await dispatcher.run_once(0.0) == 1
    assert item.delivered_at == 0.0 and item.attempts == 1
    assert len(queue) == 0 and queue.dead() == []
    assert (dispatcher.delivered, dispatcher.retried, dispatcher.dead) == (1, 0, 0)
    assert await dispatcher.run_once(1.0) == 0


async def test_retries_back_off_and_end_in_the_dead_letter_list():
    receiver = Receiver(503)
    dispatcher, queue = dispatcher_for(receiver)
    item = enqueue(queue, "t-1", 1)
    attempted_at = []
    for now in [0.0, 0.5, 1.0, 2.0, 3.0, 6.0, 7.0, 20.0]:
        if await dispatcher.run_once(now):
            attempted_at.append(now)
    # attempt 1 at 0, retries 1, 2 and 3 wait 1, 2 and 4 seconds
    assert attempted_at == [0.0, 1.0, 3.0, 7.0]
    assert item.attempts == 4 and item.dead_at == 7.0 and item.last_error == "HTTP 503"
    assert queue.dead() == [item] and len(queue) == 0
    assert (dispatcher.retried, dispatcher.dead) == (3, 1)
    assert set(receiver.seen()) == {"d-1"}


async def test_a_delivery_that_recovers_keeps_its_id():
    receiver = Receiver(503, 502, 200)
    dispatcher, queue = dispatcher_for(receiver)
    item = enqueue(queue, "t-1", 1)
    for now in [0.0, 1.0, 3.0]:
        await dispatcher.run_once(now)
    assert item.delivered_at == 3.0 and item.attempts == 3
    assert receiver.seen() == ["d-1", "d-1", "d-1"]
    assert (dispatcher.delivered, dispatcher.retried, dispatcher.dead) == (1, 2, 0)


async def test_an_answer_that_will_not_change_is_not_retried():
    receiver = Receiver(400)
    dispatcher, queue = dispatcher_for(receiver)
    item = enqueue(queue, "t-1", 1)
    await dispatcher.run_once(0.0)
    assert item.dead_at == 0.0 and item.attempts == 1 and item.last_error == "HTTP 400"
    assert len(receiver.requests) == 1


async def test_without_retries_the_first_failure_is_final():
    dispatcher, queue = dispatcher_for(Receiver(503), max_retries=0)
    item = enqueue(queue, "t-1", 1)
    await dispatcher.run_once(0.0)
    assert item.dead_at == 0.0 and queue.dead() == [item]


async def test_a_task_waits_for_its_earlier_event():
    receiver = Receiver(503, 200)
    dispatcher, queue = dispatcher_for(receiver)
    first = enqueue(queue, "t-1", 1)
    second = enqueue(queue, "t-1", 2)
    other = enqueue(queue, "t-2", 3)
    await dispatcher.run_once(0.0)
    assert receiver.seen() == ["d-1", "d-3"]
    assert second.attempts == 0 and other.delivered_at == 0.0
    await dispatcher.run_once(0.5)
    assert second.attempts == 0
    await dispatcher.run_once(1.0)
    assert first.delivered_at == 1.0 and second.attempts == 0
    await dispatcher.run_once(1.0)
    assert second.delivered_at == 1.0
    assert receiver.seen() == ["d-1", "d-3", "d-1", "d-2"]


async def test_a_dead_letter_does_not_hold_back_the_next_event():
    receiver = Receiver(400, 200)
    dispatcher, queue = dispatcher_for(receiver)
    first = enqueue(queue, "t-1", 1)
    second = enqueue(queue, "t-1", 2)
    await dispatcher.run_once(0.0)
    assert first.dead_at == 0.0 and second.attempts == 0
    await dispatcher.run_once(0.0)
    assert second.delivered_at == 0.0


async def test_different_tasks_go_out_in_the_same_pass():
    receiver = Receiver(200)
    dispatcher, queue = dispatcher_for(receiver)
    for number in range(1, 6):
        enqueue(queue, f"t-{number}", number)
    assert await dispatcher.run_once(0.0) == 5
    assert sorted(receiver.seen()) == [f"d-{n}" for n in range(1, 6)]
    assert len(queue) == 0


# -- what is reported -------------------------------------------------------------------------


def wms_task(**fields) -> Task:
    task = Task.transport("x2y0", "x6y0", external_ref="WMS-1001", priority=7, **fields)
    task.id = "t-00001"
    return task


def change(old: str, new: str, robot: str | None = None, at_s: float = 1_700_000_000.25):
    return TaskStateChanged(at_s=at_s, task_id="t-00001", old=old, new=new, robot=robot)


def test_the_body_says_what_changed():
    built = task_event(change("ASSIGNED", "IN_PROGRESS", "amr-3"), wms_task())
    assert built is not None
    delivery_id, name, body = built
    assert name == "task.state_changed"
    assert json.loads(body) == {
        "delivery_id": delivery_id,
        "event": "task.state_changed",
        "occurred_at": "2023-11-14T22:13:20.250Z",
        "previous_state": "ASSIGNED",
        "task": {
            "id": "t-00001",
            "external_ref": "WMS-1001",
            "kind": "TRANSPORT",
            "state": "IN_PROGRESS",
            "priority": 7,
            "robot": "amr-3",
            "failure_reason": None,
        },
    }
    compact = json.dumps(json.loads(body), sort_keys=True, separators=(",", ":"))
    assert body == compact.encode()


def test_a_failure_carries_its_reason():
    task = wms_task()
    task.failure_reason = "robot lost its position"
    _, _, body = task_event(change("IN_PROGRESS", "FAILED", "amr-3"), task)
    assert json.loads(body)["task"]["failure_reason"] == "robot lost its position"
    _, _, other = task_event(change("IN_PROGRESS", "QUEUED"), task)
    assert json.loads(other)["task"]["failure_reason"] is None


def test_every_delivery_gets_its_own_id():
    ids = {task_event(change("QUEUED", "ASSIGNED", "amr-1"), wms_task())[0] for _ in range(5)}
    assert len(ids) == 5


def test_what_the_wms_already_knows_is_not_sent():
    assert task_event(change("NEW", "QUEUED"), wms_task()) is None
    own = Task.park("x0y0")
    own.id = "t-00002"
    assert task_event(change("QUEUED", "ASSIGNED", "amr-1"), own) is None
    auto = wms_task(auto=True)
    assert task_event(change("QUEUED", "ASSIGNED", "amr-1"), auto) is None


def test_attached_to_a_manager_it_reports_the_lifecycle_of_wms_tasks(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    queue = MemoryQueue()
    dispatcher = WebhookDispatcher(queue, sender_for(Receiver(200)))
    dispatcher.attach(fleet.manager)
    mine = fleet.manager.submit(Task.transport("x2y0", "x6y0", external_ref="WMS-1001"))
    own = fleet.manager.submit(Task.transport("x2y0", "x4y0"))
    fleet.run_until(
        lambda: all(fleet.manager.task(t.id).state is TaskState.DONE for t in (mine, own)),
        max_ticks=200,
    )
    reported = [json.loads(item.body) for item in queue.pending()]
    assert [(r["previous_state"], r["task"]["state"]) for r in reported] == [
        ("QUEUED", "ASSIGNED"),
        ("ASSIGNED", "IN_PROGRESS"),
        ("IN_PROGRESS", "DONE"),
    ]
    assert {r["task"]["id"] for r in reported} == {mine.id}
    assert {r["task"]["external_ref"] for r in reported} == {"WMS-1001"}
    assert {r["task"]["robot"] for r in reported} == {"amr-1"}
    assert [item.id for item in queue.pending()] == [1, 2, 3]
