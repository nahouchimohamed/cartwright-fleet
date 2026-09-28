import pytest

from api_helpers import running_api
from cartwright.api.auth import KeyBook
from cartwright.store import SqliteStore
from cartwright.tasks import TaskState
from fleet_helpers import settings

NO_PARKING = settings(fleet={"park_idle": False})

TRANSPORT = {"kind": "TRANSPORT", "pickup": "x2y0", "dropoff": "x6y0"}


def api(wh, robots=None, **options):
    return running_api(wh, robots, config=NO_PARKING, **options)


def test_nothing_is_closed_to_begin_with(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        assert client.get("/v1/map/blocks").json() == {"items": []}


def test_a_closed_node_is_listed_with_its_source_and_time(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        fleet.run(3)
        created = client.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": 30})
        listed = client.get("/v1/map/blocks").json()["items"]
        now = fleet.manager.now_s
    assert created.status_code == 201
    expected = {"node": "x4y0", "source": "api", "since_s": now, "expires_s": now + 30}
    assert created.json() == expected and listed == [expected]


def test_a_node_without_a_time_stays_closed_until_it_is_opened(corridor_wh):
    with api(corridor_wh) as (client, fleet, _):
        body = client.post("/v1/map/blocks", json={"node": "x4y0"}).json()
        fleet.run(100)
        still = client.get("/v1/map/blocks").json()["items"]
    assert body["expires_s"] is None and [b["node"] for b in still] == ["x4y0"]


def test_closing_a_closed_node_extends_it(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        first = client.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": 10})
        longer = client.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": 60})
        shorter = client.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": 5})
    assert [r.status_code for r in (first, longer, shorter)] == [201, 200, 200]
    assert first.json()["expires_s"] == 10
    assert longer.json()["expires_s"] == 60 and shorter.json()["expires_s"] == 60


def test_a_closed_node_that_has_no_end_does_not_get_one(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        client.post("/v1/map/blocks", json={"node": "x4y0"})
        again = client.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": 5})
    assert again.status_code == 200 and again.json()["expires_s"] is None


def test_a_node_opens_when_its_time_is_up(corridor_wh):
    with api(corridor_wh) as (client, fleet, _):
        client.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": 3})
        fleet.run(2)
        during = client.get("/v1/map/blocks").json()["items"]
        fleet.run(4)
        after = client.get("/v1/map/blocks").json()["items"]
    assert [b["node"] for b in during] == ["x4y0"] and after == []


def test_a_node_can_be_opened_by_hand(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        client.post("/v1/map/blocks", json={"node": "x4y0"})
        client.post("/v1/map/blocks", json={"node": "x2y0"})
        opened = client.delete("/v1/map/blocks/x4y0")
        listed = client.get("/v1/map/blocks").json()["items"]
    assert opened.status_code == 204 and opened.content == b""
    assert [b["node"] for b in listed] == ["x2y0"]


def test_opening_a_node_that_is_not_closed_is_a_404(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        response = client.delete("/v1/map/blocks/x4y0")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "block_not_found"


def test_a_node_the_map_does_not_have_cannot_be_closed(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        response = client.post("/v1/map/blocks", json={"node": "x99y99"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "block_rejected"
    assert "x99y99" in response.json()["error"]["message"]


@pytest.mark.parametrize("ttl", [0, -5, 8 * 24 * 3600])
def test_a_time_out_of_range_is_refused(corridor_wh, ttl):
    with api(corridor_wh) as (client, _, _):
        response = client.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": ttl})
        listed = client.get("/v1/map/blocks").json()["items"]
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert listed == []


def test_a_task_behind_a_closed_node_waits_until_it_opens(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        client.post("/v1/map/blocks", json={"node": "x4y0"})
        task_id = client.post("/v1/tasks", json=TRANSPORT).json()["id"]
        fleet.run(15)
        waiting = fleet.manager.task(task_id).state
        client.delete("/v1/map/blocks/x4y0")
        fleet.run_until(lambda: fleet.manager.task(task_id).state is TaskState.DONE, max_ticks=80)
    assert waiting is TaskState.QUEUED


def test_an_obstacle_a_robot_runs_into_is_listed(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        fleet.place_obstacle("x4y0")
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run_until(lambda: "x4y0" in fleet.manager.blockages, max_ticks=60)
        listed = client.get("/v1/map/blocks").json()["items"]
    assert [(b["node"], b["source"]) for b in listed] == [("x4y0", "robot:amr-1")]


def test_changing_blocks_needs_the_dispatch_scope(corridor_wh):
    store = SqliteStore()
    read = KeyBook(store).create("watch", ["read"], now_s=0.0)[1]
    dispatch = KeyBook(store).create("ops", ["dispatch"], now_s=0.0)[1]
    with running_api(corridor_wh, store=store, dev=False) as (client, _, _):
        denied = [
            client.post("/v1/map/blocks", json={"node": "x4y0"}, headers={"X-API-Key": read}),
            client.delete("/v1/map/blocks/x4y0", headers={"X-API-Key": read}),
        ]
        listed = client.get("/v1/map/blocks", headers={"X-API-Key": read})
        closed = client.post(
            "/v1/map/blocks", json={"node": "x4y0"}, headers={"X-API-Key": dispatch}
        )
        opened = client.delete("/v1/map/blocks/x4y0", headers={"X-API-Key": dispatch})
    assert [r.status_code for r in denied] == [403, 403]
    assert (listed.status_code, closed.status_code, opened.status_code) == (200, 201, 204)


def test_the_service_saves_the_closed_nodes_when_they_change(corridor_wh):
    store = SqliteStore()
    with api(corridor_wh, store=store) as (client, _, service):
        client.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": 3})
        client.post("/v1/map/blocks", json={"node": "x2y0"})
        saved = {b.node: b.expires_s for b in store.load_blockages()}
        client.delete("/v1/map/blocks/x2y0")
        after_opening = [b.node for b in store.load_blockages()]
        client.portal.call(service.step, 5.0)
        after_expiry = store.load_blockages()
    assert saved == {"x2y0": None, "x4y0": 3.0}
    assert after_opening == ["x4y0"] and after_expiry == []
