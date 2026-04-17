import pytest
from fastapi.testclient import TestClient

from cartwright.config import Settings
from cartwright.server import MapNotFound, build_app, find_map
from cartwright.sim import SimOptions
from cartwright.tasks import TaskState
from cartwright.wms import SqliteOutbox
from fleet_helpers import settings as make_settings

TRANSPORT = {"kind": "TRANSPORT", "pickup": "x2y0", "dropoff": "x4y0", "external_ref": "WMS-1"}


def app_for(wh, tmp_path=None, **options):
    config = options.pop("config", None) or Settings()
    if tmp_path is not None:
        config = Settings.model_validate(
            {**config.model_dump(), "store": {"path": str(tmp_path / "cw.db")}}
        )
    else:
        config = Settings.model_validate({**config.model_dump(), "store": {"path": ":memory:"}})
    options.setdefault("dev", True)
    options.setdefault("tick_loop", False)
    return build_app(config, wh, **options)


# -- maps -------------------------------------------------------------------------------------


def test_a_map_is_found_by_path_or_by_name(tmp_path, monkeypatch, maps_dir):
    assert find_map(maps_dir / "corridor.yaml") == maps_dir / "corridor.yaml"
    monkeypatch.setattr("cartwright.server.BUNDLED_MAPS", (tmp_path, maps_dir))
    assert find_map("corridor") == maps_dir / "corridor.yaml"
    (tmp_path / "corridor.yaml").write_text("name: local\n", encoding="utf-8")
    assert find_map("corridor") == tmp_path / "corridor.yaml"


def test_an_unknown_map_is_named(monkeypatch, maps_dir):
    monkeypatch.setattr("cartwright.server.BUNDLED_MAPS", (maps_dir,))
    with pytest.raises(MapNotFound, match="'atlantis'"):
        find_map("atlantis")


# -- the service ------------------------------------------------------------------------------


def test_unfinished_tasks_come_back_after_a_restart(corridor_wh, tmp_path):
    first = app_for(corridor_wh, tmp_path)
    with TestClient(first) as client:
        assert client.post("/v1/tasks", json=TRANSPORT).status_code == 201
    first.state.service.store.close()

    second = app_for(corridor_wh, tmp_path)
    with TestClient(second) as client:
        (task,) = client.get("/v1/tasks").json()["items"]
        assert (task["id"], task["external_ref"], task["state"]) == ("t-00001", "WMS-1", "QUEUED")
        again = client.post("/v1/tasks", json=TRANSPORT)
        assert again.status_code == 200 and again.headers["idempotent-replayed"] == "true"
    second.state.service.store.close()


def test_a_webhook_is_wired_only_when_configured(corridor_wh, tmp_path):
    assert app_for(corridor_wh).state.service.webhooks is None
    config = make_settings(wms={"webhook_url": "https://wms.example.com/h", "secret": "s3cret"})
    service = app_for(corridor_wh, tmp_path, config=config).state.service
    assert service.webhooks is not None
    assert isinstance(service.webhooks.queue, SqliteOutbox)
    assert service.webhooks.sender.url == "https://wms.example.com/h"
    assert service.webhooks.policy.max_retries == 5


def test_task_changes_are_queued_for_the_wms(corridor_wh, tmp_path):
    config = make_settings(wms={"webhook_url": "https://wms.example.com/h", "secret": "s3cret"})
    app = app_for(corridor_wh, tmp_path, config=config)
    service = app.state.service
    with TestClient(app) as client:
        client.post("/v1/tasks", json=TRANSPORT)
        client.post("/v1/tasks/t-00001/cancel")
        assert service.webhooks.queue.counts() == {"pending": 1, "dead": 0}
    service.store.close()


def test_the_robot_token_is_kept(corridor_wh):
    service = app_for(corridor_wh, dev=False, robot_token="abc").state.service
    assert service.robot_token == "abc" and service.accepts_robot("abc")
    assert not service.accepts_robot("other")


# -- the simulation ---------------------------------------------------------------------------


def stepping(app, ticks: int, *, tick_s: float = 1.0):
    """Ticks the service ``ticks`` times and returns what each simulated robot did."""
    service = app.state.service
    sim = service.step_hooks[0].__self__
    visits = []
    with TestClient(app) as client:
        for number in range(1, ticks + 1):
            client.portal.call(service.step, number * tick_s)
            visits.append({r.serial: r.node for r in sim.hub.robots})
        robots = client.get("/v1/robots").json()["items"]
    return service, robots, visits


def test_simulated_robots_join_the_fleet_and_finish_work(demo_wh):
    app = app_for(demo_wh, simulate=SimOptions(robots=3, backlog=4, seed=2))
    service, robots, visits = stepping(app, 400)
    assert sorted(r["serial"] for r in robots) == ["amr-01", "amr-02", "amr-03"]
    done = service.manager.tasks(TaskState.DONE)
    assert len(done) >= 5
    assert all(len(set(at.values())) == 3 for at in visits), "two robots shared a node"
    assert service.manager.rejected_messages == 0


def test_the_backlog_is_kept_topped_up(demo_wh):
    app = app_for(demo_wh, simulate=SimOptions(robots=2, backlog=6, picker=False))
    service, _, _ = stepping(app, 30)
    open_tasks = [t for t in service.manager.tasks() if not t.is_terminal and not t.auto]
    assert len(open_tasks) == 6


def test_without_a_backlog_the_work_comes_from_the_api(demo_wh):
    app = app_for(demo_wh, simulate=SimOptions(robots=2, backlog=0))
    service, _, _ = stepping(app, 20)
    assert [t for t in service.manager.tasks() if not t.auto] == []


def test_a_picker_that_is_switched_off_leaves_picks_waiting(demo_wh):
    app = app_for(demo_wh, simulate=SimOptions(robots=2, backlog=3, picker=False, seed=3))
    service, _, _ = stepping(app, 250)
    waiting = [t for t in service.manager.tasks() if service.manager.awaiting_confirmation(t.id)]
    assert waiting, "a robot should be waiting for a confirmation"
    assert not any(t.kind.value == "PICK_ASSIST" for t in service.manager.tasks(TaskState.DONE))


def test_a_map_with_too_few_standby_stations_is_refused(corridor_wh):
    with pytest.raises(ValueError, match="2 standby stations for 3 robots"):
        app_for(corridor_wh, simulate=SimOptions(robots=3))
