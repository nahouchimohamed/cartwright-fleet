from api_helpers import running_api
from cartwright.store import SqliteStore
from cartwright.tasks import TaskState
from fleet_helpers import settings

NO_PARKING = settings(fleet={"park_idle": False})

TRANSPORT = {"kind": "TRANSPORT", "pickup": "x2y0", "dropoff": "x4y0"}
PICK = {
    "kind": "PICK_ASSIST",
    "picks": [{"location": "x2y0", "sku": "SKU-1", "qty": 2}],
    "dropoff": "x4y0",
}


def api(wh, robots=None, **options):
    return running_api(wh, robots, config=NO_PARKING, **options)


def test_a_transport_task_is_created(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        response = client.post("/v1/tasks", json={**TRANSPORT, "external_ref": "WMS-1"})
    assert response.status_code == 201
    assert response.headers["location"] == "/v1/tasks/t-00001"
    body = response.json()
    assert body["id"] == "t-00001" and body["state"] == "QUEUED" and body["priority"] == 5
    assert body["external_ref"] == "WMS-1" and body["robot"] is None
    assert [s["action"] for s in body["stops"]] == ["load", "unload"]
    assert body["awaiting_pick"] is None


def test_a_pick_assist_task_is_created(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        body = client.post("/v1/tasks", json={**PICK, "priority": 8}).json()
    assert body["kind"] == "PICK_ASSIST" and body["priority"] == 8
    assert [(s["action"], s["sku"], s["qty"]) for s in body["stops"]] == [
        ("pick", "SKU-1", 2),
        ("unload", None, None),
    ]


def test_requirements_are_kept(corridor_wh):
    request = {**TRANSPORT, "requirements": {"totes": 2, "payload_kg": 20, "classes": ["tote"]}}
    with api(corridor_wh) as (client, fleet, _):
        client.post("/v1/tasks", json=request)
    requirements = fleet.manager.task("t-00001").requirements
    assert (requirements.totes, requirements.payload_kg, requirements.classes) == (2, 20, ["tote"])


def test_the_same_external_ref_returns_the_same_task(corridor_wh):
    request = {**TRANSPORT, "external_ref": "WMS-7"}
    with api(corridor_wh) as (client, fleet, _):
        first = client.post("/v1/tasks", json=request)
        again = client.post("/v1/tasks", json={**request, "priority": 9})
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.headers["idempotent-replayed"] == "true"
    assert again.json()["id"] == first.json()["id"] and again.json()["priority"] == 5
    assert len(fleet.manager.tasks()) == 1


def test_an_external_ref_cannot_be_reused_for_other_work(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        client.post("/v1/tasks", json={**TRANSPORT, "external_ref": "WMS-7"})
        clash = client.post(
            "/v1/tasks", json={**TRANSPORT, "dropoff": "x5y0", "external_ref": "WMS-7"}
        )
    assert clash.status_code == 409
    error = clash.json()["error"]
    assert error["code"] == "external_ref_conflict" and error["details"] == {"task_id": "t-00001"}


def test_locations_off_the_map_are_rejected(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        response = client.post("/v1/tasks", json={**TRANSPORT, "pickup": "nowhere"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "task_rejected" and "nowhere" in error["message"]


def test_malformed_bodies_say_which_fields_are_wrong(corridor_wh):
    bad = {**PICK, "priority": 12, "picks": [{"location": "x2y0", "sku": "S", "qty": 0}]}
    with api(corridor_wh) as (client, _, _):
        response = client.post("/v1/tasks", json=bad)
        unknown_kind = client.post("/v1/tasks", json={"kind": "CHARGE", "dropoff": "x1y0"})
    assert response.status_code == 422
    error = response.json()["error"]
    fields = {d["field"] for d in error["details"]}
    assert error["code"] == "invalid_request"
    assert {"body.PICK_ASSIST.priority", "body.PICK_ASSIST.picks.0.qty"} <= fields
    assert unknown_kind.status_code == 422


def test_a_task_can_be_fetched(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        client.post("/v1/tasks", json=TRANSPORT)
        found = client.get("/v1/tasks/t-00001")
        missing = client.get("/v1/tasks/t-00042")
    assert found.status_code == 200 and found.json()["id"] == "t-00001"
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "task_not_found"


def test_tasks_are_listed_in_submission_order(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        for _ in range(3):
            client.post("/v1/tasks", json=TRANSPORT)
        listed = client.get("/v1/tasks").json()["items"]
        limited = client.get("/v1/tasks", params={"limit": 2}).json()["items"]
    assert [t["id"] for t in listed] == ["t-00001", "t-00002", "t-00003"]
    assert [t["id"] for t in limited] == ["t-00001", "t-00002"]


def test_the_list_can_be_filtered_by_state(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        for _ in range(2):
            client.post("/v1/tasks", json=TRANSPORT)
        client.post("/v1/tasks/t-00001/cancel")
        queued = client.get("/v1/tasks", params={"state": "QUEUED"}).json()["items"]
        cancelled = client.get("/v1/tasks", params={"state": "CANCELLED"}).json()["items"]
        bad = client.get("/v1/tasks", params={"state": "LOST"})
        too_many = client.get("/v1/tasks", params={"limit": 500})
    assert [t["id"] for t in queued] == ["t-00002"]
    assert [t["id"] for t in cancelled] == ["t-00001"]
    assert bad.status_code == 422 and too_many.status_code == 422


def test_cancelling_a_task(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        client.post("/v1/tasks", json=TRANSPORT)
        cancelled = client.post("/v1/tasks/t-00001/cancel")
        again = client.post("/v1/tasks/t-00001/cancel")
        missing = client.post("/v1/tasks/t-00042/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["state"] == "CANCELLED"
    assert again.status_code == 409 and again.json()["error"]["code"] == "task_finished"
    assert missing.status_code == 404


def test_cancelling_a_task_a_robot_is_driving(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run_until(
            lambda: fleet.manager.task("t-00001").state is TaskState.IN_PROGRESS, max_ticks=40
        )
        assert client.post("/v1/tasks/t-00001/cancel").status_code == 200
        fleet.run_until(lambda: not fleet.hub.robot("amr-1").is_busy, max_ticks=20)


def test_priority_can_be_changed(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        client.post("/v1/tasks", json=TRANSPORT)
        changed = client.patch("/v1/tasks/t-00001", json={"priority": 9})
        invalid = client.patch("/v1/tasks/t-00001", json={"priority": 10})
        empty = client.patch("/v1/tasks/t-00001", json={})
        missing = client.patch("/v1/tasks/t-00042", json={"priority": 1})
        client.post("/v1/tasks/t-00001/cancel")
        finished = client.patch("/v1/tasks/t-00001", json={"priority": 1})
    assert changed.status_code == 200 and changed.json()["priority"] == 9
    assert invalid.status_code == 422 and empty.status_code == 422
    assert missing.status_code == 404
    assert finished.status_code == 409


def test_confirming_a_pick_lets_the_robot_go_on(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        client.post("/v1/tasks", json=PICK)
        fleet.run_until(
            lambda: fleet.manager.awaiting_confirmation("t-00001") is not None, max_ticks=40
        )
        waiting = client.get("/v1/tasks/t-00001").json()["awaiting_pick"]
        assert waiting == {"location": "x2y0", "action": "pick", "sku": "SKU-1", "qty": 2}
        assert client.post("/v1/tasks/t-00001/confirm").status_code == 200
        assert client.post("/v1/tasks/t-00001/confirm").status_code == 200
        fleet.run_until(lambda: fleet.manager.task("t-00001").state is TaskState.DONE, max_ticks=80)
        assert client.get("/v1/tasks/t-00001").json()["awaiting_pick"] is None


def test_confirming_without_a_waiting_robot_is_refused(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        client.post("/v1/tasks", json=PICK)
        refused = client.post("/v1/tasks/t-00001/confirm")
        missing = client.post("/v1/tasks/t-00042/confirm")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "not_awaiting_confirmation"
    assert missing.status_code == 404


def test_api_changes_reach_the_store(corridor_wh):
    store = SqliteStore()
    with api(corridor_wh, store=store) as (client, _, _):
        client.post("/v1/tasks", json={**TRANSPORT, "external_ref": "WMS-1"})
        client.patch("/v1/tasks/t-00001", json={"priority": 2})
        client.post("/v1/tasks", json=TRANSPORT)
        client.post("/v1/tasks/t-00002/cancel")
    assert store.find_task_by_ref("WMS-1").priority == 2
    assert store.get_task("t-00002").state is TaskState.CANCELLED
