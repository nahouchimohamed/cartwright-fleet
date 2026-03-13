from api_helpers import running_api
from cartwright import __version__
from cartwright.store import SqliteStore


def test_the_service_is_alive(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_ready_when_nothing_is_wrong(corridor_wh):
    with running_api(corridor_wh, {"amr-1": "x0y0"}, store=SqliteStore()) as (client, fleet, _):
        fleet.run(2)
        response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "ticks": 2, "robots": 1}


def test_not_ready_when_the_store_is_gone(corridor_wh):
    store = SqliteStore()
    with running_api(corridor_wh, store=store) as (client, _, _):
        store.close()
        response = client.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready" and body["problems"][0].startswith("store:")


def test_not_ready_until_the_tick_loop_has_run(corridor_wh):
    with running_api(corridor_wh) as (client, _, service):
        service.expects_ticks = True
        first = client.get("/readyz").json()
        service.last_tick_at = service.clock()
        second = client.get("/readyz")
    assert first["problems"] == ["tick loop has not run yet"]
    assert second.status_code == 200


def test_not_ready_when_ticks_stop(corridor_wh):
    now = [100.0]
    with running_api(corridor_wh, clock=lambda: now[0]) as (client, _, service):
        service.expects_ticks = True
        service.last_tick_at = 100.0
        now[0] = 104.0
        assert client.get("/readyz").status_code == 200
        now[0] = 160.0
        body = client.get("/readyz").json()
    assert body["problems"] == ["tick loop stalled for 60s"]


def test_a_failed_tick_is_reported(corridor_wh):
    with running_api(corridor_wh) as (client, _, service):
        service.expects_ticks = True
        service.last_tick_at = service.clock()
        service.last_tick_error = "ValueError: boom"
        body = client.get("/readyz").json()
    assert body["problems"] == ["last tick failed: ValueError: boom"]


def test_the_map_is_served_as_json(demo_wh):
    with running_api(demo_wh) as (client, _, _):
        body = client.get("/v1/map").json()
    assert (body["name"], body["width"], body["height"]) == (
        demo_wh.name,
        demo_wh.width,
        demo_wh.height,
    )
    assert body["grid"] == list(demo_wh.grid)
    kinds = {station["kind"] for station in body["stations"]}
    assert {"charger", "standby", "dock", "pick_bay"} <= kinds
    assert body["stations"] == sorted(body["stations"], key=lambda s: s["name"])


def test_the_map_is_served_as_svg(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        response = client.get("/v1/map.svg")
    assert response.headers["content-type"] == "image/svg+xml"
    assert response.text.startswith("<svg")


def test_every_response_carries_a_request_id(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        generated = client.get("/healthz").headers["x-request-id"]
        echoed = client.get("/healthz", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"]
    assert len(generated) == 12 and echoed == "abc-123"


def test_unknown_paths_use_the_error_shape(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        response = client.get("/v1/nothing")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_wrong_methods_use_the_error_shape(corridor_wh):
    with running_api(corridor_wh) as (client, _, _):
        response = client.post("/v1/map")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"
