from api_helpers import running_api
from cartwright.api.auth import KeyBook
from cartwright.store import SqliteStore
from cartwright.tasks import TaskState
from fleet_helpers import settings

NO_PARKING = settings(fleet={"park_idle": False})
HEADER = "order_id,priority,sku,qty,location\n"
LIST = HEADER + "SO-1,7,BOLT,40,x2y0\nSO-1,7,NUT,40,x3y0\nSO-2,,WASHER,12,x4y0\n"
CSV = {"content-type": "text/csv"}


def upload(client, text, *, dropoff="x6y0", headers=None, **params):
    query = {"dropoff": dropoff, **params}
    return client.post(
        "/v1/tasks/import", params=query, content=text, headers={**CSV, **(headers or {})}
    )


def test_every_order_becomes_a_task(corridor_wh):
    with running_api(corridor_wh, config=NO_PARKING) as (client, fleet, _):
        response = upload(client, LIST, priority=3)
    assert response.status_code == 201
    assert response.json() == {
        "created": [
            {"order_id": "SO-1", "task_id": "t-00001"},
            {"order_id": "SO-2", "task_id": "t-00002"},
        ],
        "existing": [],
        "rejected": [],
    }
    first, second = fleet.manager.tasks()
    assert first.state is TaskState.QUEUED and first.priority == 7
    assert [(s.location, s.sku, s.qty) for s in first.stops[:2]] == [
        ("x2y0", "BOLT", 40),
        ("x3y0", "NUT", 40),
    ]
    assert first.stops[-1].location == "x6y0"
    assert second.priority == 3


def test_sending_the_same_list_again_changes_nothing(corridor_wh):
    with running_api(corridor_wh, config=NO_PARKING) as (client, fleet, _):
        upload(client, LIST)
        again = upload(client, LIST)
        assert len(fleet.manager.tasks()) == 2
    assert again.status_code == 200
    body = again.json()
    assert body["created"] == [] and body["rejected"] == []
    assert [o["task_id"] for o in body["existing"]] == ["t-00001", "t-00002"]


def test_an_order_id_cannot_be_reused_for_other_lines(corridor_wh):
    changed = HEADER + "SO-1,7,BOLT,41,x2y0\nSO-3,,SCREW,1,x2y0\n"
    with running_api(corridor_wh, config=NO_PARKING) as (client, _, _):
        upload(client, LIST)
        response = upload(client, changed)
    body = response.json()
    assert response.status_code == 201
    assert body["rejected"] == [
        {"order_id": "SO-1", "reason": "the order id belongs to a different task"}
    ]
    assert [o["order_id"] for o in body["created"]] == ["SO-3"]


def test_an_order_the_map_cannot_serve_does_not_stop_the_others(corridor_wh):
    text = HEADER + "SO-1,,BOLT,1,x2y0\nSO-2,,NUT,1,nowhere\n"
    with running_api(corridor_wh, config=NO_PARKING) as (client, fleet, _):
        response = upload(client, text)
        assert [t.external_ref for t in fleet.manager.tasks()] == ["SO-1"]
    body = response.json()
    assert [o["order_id"] for o in body["created"]] == ["SO-1"]
    assert body["rejected"][0]["order_id"] == "SO-2"
    assert "nowhere" in body["rejected"][0]["reason"]


def test_nothing_is_a_task_when_every_order_is_rejected(corridor_wh):
    with running_api(corridor_wh, config=NO_PARKING) as (client, _, _):
        response = upload(client, HEADER + "SO-1,,BOLT,1,nowhere\n")
    assert response.status_code == 200
    assert response.json()["created"] == []


def test_a_bad_file_is_refused_whole_and_every_problem_is_listed(corridor_wh):
    text = HEADER + "SO-1,,BOLT,1,x2y0\nSO-2,,NUT,0,x2y0\nSO-3,12,SCREW,1,x2y0\n"
    with running_api(corridor_wh, config=NO_PARKING) as (client, fleet, _):
        response = upload(client, text)
        assert fleet.manager.tasks() == []
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_pick_list"
    assert error["message"] == "2 problem(s) in the pick list"
    assert [d["line"] for d in error["details"]] == [3, 4]


def test_the_drop_off_is_required(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        response = client.post("/v1/tasks/import", content=LIST, headers=CSV)
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == "query.dropoff"


def test_a_priority_outside_the_range_is_refused(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        assert upload(client, LIST, priority=10).status_code == 422


def test_a_huge_upload_is_refused(corridor_wh):
    with running_api(corridor_wh) as (client, fleet, _):
        response = upload(client, "x" * 2_000_001)
        assert fleet.manager.tasks() == []
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


def test_importing_needs_the_dispatch_scope(corridor_wh):
    store = SqliteStore()
    keys = KeyBook(store)
    reader = keys.create("screen", ["read"], now_s=0.0)[1]
    dispatcher = keys.create("wms", ["dispatch"], now_s=0.0)[1]
    with running_api(corridor_wh, dev=False, store=store) as (client, fleet, _):
        assert upload(client, LIST).status_code == 401
        assert upload(client, LIST, headers={"X-API-Key": reader}).status_code == 403
        assert fleet.manager.tasks() == []
        assert upload(client, LIST, headers={"X-API-Key": dispatcher}).status_code == 201
