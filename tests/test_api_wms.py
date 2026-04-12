from api_helpers import running_api
from cartwright.api.auth import KeyBook
from cartwright.store import SqliteStore
from cartwright.tasks import TaskState
from cartwright.wms import RetryPolicy, SqliteOutbox, WebhookDispatcher
from fleet_helpers import settings
from wms_helpers import Receiver, sender_for

NO_PARKING = settings(fleet={"park_idle": False})
TRANSPORT = {
    "kind": "TRANSPORT",
    "pickup": "x2y0",
    "dropoff": "x6y0",
    "external_ref": "WMS-1001",
}
LATER = 1e12


def wired(answer: int | Exception = 400):
    store = SqliteStore()
    outbox = SqliteOutbox(store)
    outbox.install()
    receiver = Receiver(answer)
    policy = RetryPolicy(max_retries=2, jitter=0.0)
    return store, receiver, WebhookDispatcher(outbox, sender_for(receiver), policy=policy)


def deliver_all(client, dispatcher) -> None:
    while client.portal.call(dispatcher.run_once, LATER):
        pass


def test_without_a_webhook_the_endpoints_say_so(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        response = client.get("/v1/wms/outbox")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "wms_not_configured"
        assert client.post("/v1/wms/outbox/1/retry").status_code == 404


def test_messages_that_gave_up_are_listed_and_can_be_sent_again(corridor_wh):
    store, receiver, dispatcher = wired(400)
    with running_api(
        corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING, store=store, webhooks=dispatcher
    ) as (client, fleet, _):
        assert client.post("/v1/tasks", json=TRANSPORT).status_code == 201
        fleet.run_until(
            lambda: fleet.manager.task("t-00001").state is TaskState.DONE, max_ticks=200
        )
        assert client.get("/v1/wms/outbox").json()["pending"] == 3
        deliver_all(client, dispatcher)
        body = client.get("/v1/wms/outbox").json()
        assert (body["pending"], body["dead"]) == (0, 3)
        letter = body["dead_letters"][0]
        assert letter["task_id"] == "t-00001" and letter["event"] == "task.state_changed"
        assert letter["last_error"] == "HTTP 400" and letter["attempts"] == 1

        receiver.answers = [200]
        for dead in body["dead_letters"]:
            revived = client.post(f"/v1/wms/outbox/{dead['id']}/retry")
            assert revived.status_code == 200 and revived.json()["attempts"] == 0
        assert client.get("/v1/wms/outbox").json()["pending"] == 3
        deliver_all(client, dispatcher)
        assert client.get("/v1/wms/outbox").json() == {"pending": 0, "dead": 0, "dead_letters": []}
    assert receiver.states()[-3:] == ["ASSIGNED", "IN_PROGRESS", "DONE"]


def test_a_letter_that_does_not_exist_cannot_be_retried(corridor_wh):
    store, _, dispatcher = wired()
    with running_api(corridor_wh, store=store, webhooks=dispatcher) as (client, _, _):
        response = client.post("/v1/wms/outbox/12/retry")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "dead_letter_not_found"


def test_only_an_admin_key_may_look(corridor_wh):
    store, _, dispatcher = wired()
    keys = KeyBook(store)
    operator = keys.create("ops", ["dispatch"], now_s=0.0)[1]
    admin = keys.create("root", ["admin"], now_s=0.0)[1]
    with running_api(corridor_wh, dev=False, store=store, webhooks=dispatcher) as (client, _, _):
        assert client.get("/v1/wms/outbox").status_code == 401
        refused = client.get("/v1/wms/outbox", headers={"X-API-Key": operator})
        assert refused.status_code == 403
        assert (
            client.post("/v1/wms/outbox/1/retry", headers={"X-API-Key": operator}).status_code
            == 403
        )
        assert client.get("/v1/wms/outbox", headers={"X-API-Key": admin}).status_code == 200


def test_the_queue_and_the_attempts_are_exported(corridor_wh):
    store, receiver, dispatcher = wired(503)
    with running_api(
        corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING, store=store, webhooks=dispatcher
    ) as (client, fleet, _):
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run_until(
            lambda: fleet.manager.task("t-00001").state is TaskState.ASSIGNED, max_ticks=50
        )
        client.portal.call(dispatcher.run_once, LATER)
        lines = client.get("/metrics").text.splitlines()
    assert 'cartwright_webhook_attempts_total{outcome="retried"} 1' in lines
    assert 'cartwright_webhook_attempts_total{outcome="delivered"} 0' in lines
    assert 'cartwright_webhook_attempts_total{outcome="dead"} 0' in lines
    assert 'cartwright_webhook_queue{state="pending"} 1' in lines
    assert 'cartwright_webhook_queue{state="dead"} 0' in lines
    assert len(receiver.requests) == 1


def test_an_app_without_a_webhook_exports_no_webhook_series(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        assert "cartwright_webhook" not in client.get("/metrics").text
