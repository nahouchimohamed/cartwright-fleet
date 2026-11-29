from api_helpers import running_api
from cartwright import __version__
from cartwright.allocation import Capabilities
from cartwright.sim import Fault, FaultKind
from cartwright.store import SqliteStore
from cartwright.tasks import Requirements, Task, TaskState
from fleet_helpers import settings

NO_PARKING = settings(fleet={"park_idle": False})
TRANSPORT = {"kind": "TRANSPORT", "pickup": "x2y0", "dropoff": "x6y0"}


def scrape(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
    return response.text.splitlines()


def test_the_endpoint_exposes_the_registry(corridor_wh):
    with running_api(corridor_wh, config=NO_PARKING) as (client, _, _):
        lines = scrape(client)
    assert f'cartwright_build_info{{version="{__version__}"}} 1' in lines
    assert "# TYPE cartwright_tasks gauge" in lines
    assert 'cartwright_deadlocks_total{outcome="resolved"} 0' in lines


def test_task_and_robot_numbers_follow_the_work(corridor_wh):
    with running_api(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING) as (client, fleet, _):
        client.post("/v1/tasks", json=TRANSPORT)
        client.post("/v1/tasks", json={**TRANSPORT, "pickup": "x3y0"})
        fleet.run_until(
            lambda: fleet.manager.task("t-00001").state is TaskState.DONE, max_ticks=100
        )
        lines = scrape(client)
    assert 'cartwright_tasks{state="DONE"} 1' in lines
    assert 'cartwright_task_transitions_total{state="DONE"} 1' in lines
    assert 'cartwright_task_transitions_total{state="QUEUED"} 2' in lines
    assert 'cartwright_robots{status="working"} 1' in lines
    assert 'cartwright_robots{status="idle"} 0' in lines
    battery = [
        line for line in lines if line.startswith('cartwright_robot_battery_ratio{serial="amr-1"}')
    ]
    assert len(battery) == 1 and 0.9 < float(battery[0].split()[-1]) < 1.0
    ticks = [line for line in lines if line.startswith("cartwright_ticks_total ")]
    assert int(ticks[0].split()[-1]) == fleet.ticks


def test_picks_are_counted(corridor_wh):
    pick = {
        "kind": "PICK_ASSIST",
        "picks": [{"location": "x2y0", "sku": "S", "qty": 1}],
        "dropoff": "x6y0",
    }
    with running_api(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING) as (client, fleet, _):
        client.post("/v1/tasks", json=pick)
        fleet.run_until(
            lambda: fleet.manager.awaiting_confirmation("t-00001") is not None, max_ticks=40
        )
        fleet.run(1)
        client.post("/v1/tasks/t-00001/confirm")
        fleet.run_until(lambda: fleet.manager.task("t-00001").state is TaskState.DONE, max_ticks=80)
        lines = scrape(client)
    assert "cartwright_picks_requested_total 1" in lines
    assert "cartwright_picks_confirmed_total 1" in lines


def test_deadlocks_are_counted(corridor_wh):
    with running_api(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"}) as (client, fleet, _):
        fleet.manager.register_robot("amr-1", Capabilities.of(classes=("amr", "cold")))
        fleet.manager.register_robot("amr-2", Capabilities.of(classes=("amr", "dry")))
        east = fleet.manager.submit(
            Task.transport("x6y0", "x5y0", requirements=Requirements(classes=["cold"]))
        )
        west = fleet.manager.submit(
            Task.transport("x0y0", "x1y0", requirements=Requirements(classes=["dry"]))
        )
        fleet.run_until(
            lambda: east.state is TaskState.DONE and west.state is TaskState.DONE, max_ticks=120
        )
        lines = scrape(client)
    assert 'cartwright_deadlocks_total{outcome="detected"} 1' in lines
    assert 'cartwright_deadlocks_total{outcome="resolved"} 1' in lines
    assert 'cartwright_deadlocks_total{outcome="unresolved"} 0' in lines


def test_http_requests_are_counted_by_route_not_by_path(corridor_wh):
    with running_api(corridor_wh, config=NO_PARKING) as (client, _, _):
        client.post("/v1/tasks", json=TRANSPORT)
        client.get("/v1/tasks/t-00001")
        client.get("/v1/tasks/t-00001")
        client.get("/v1/tasks/t-00404")
        client.get("/no/such/path")
        lines = scrape(client)
    assert 'cartwright_http_requests_total{method="POST",route="/v1/tasks",status="201"} 1' in lines
    assert (
        'cartwright_http_requests_total{method="GET",route="/v1/tasks/{task_id}",status="200"} 2'
        in lines
    )
    assert (
        'cartwright_http_requests_total{method="GET",route="/v1/tasks/{task_id}",status="404"} 1'
        in lines
    )
    assert 'cartwright_http_requests_total{method="GET",route="unmatched",status="404"} 1' in lines


def test_links_and_dashboards_are_counted(corridor_wh):
    with running_api(corridor_wh, config=NO_PARKING) as (client, _, _):
        with client.websocket_connect("/ws/robots/amr-1"), client.websocket_connect("/ws/events"):
            lines = scrape(client)
        after = scrape(client)
    assert "cartwright_robot_links 1" in lines and "cartwright_dashboard_clients 1" in lines
    assert "cartwright_robot_links 0" in after and "cartwright_dashboard_clients 0" in after


def test_metrics_need_no_key(corridor_wh):
    with running_api(corridor_wh, dev=False, store=SqliteStore()) as (client, _, _):
        assert client.get("/metrics").status_code == 200


def test_stuck_robots_are_counted_and_listed_by_level(corridor_wh):
    config = settings(fleet={"park_idle": False, "stuck_warning_s": 5, "stuck_critical_s": 15})
    with running_api(corridor_wh, {"amr-1": "x0y0"}, config=config) as (client, fleet, _):
        assert 'cartwright_robots_stuck{level="warning"} 0' in scrape(client)
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run(2)
        fleet.hub.robot("amr-1").inject(
            Fault(tick=1, serial="amr-1", kind=FaultKind.FATAL, duration=40)
        )
        fleet.run_until(lambda: bool(fleet.manager.health.stuck()), max_ticks=30)
        warning = scrape(client)
        fleet.run_until(
            lambda: fleet.manager.health.stuck()["amr-1"].level == "critical", max_ticks=30
        )
        critical = scrape(client)
    assert 'cartwright_robots_stuck{level="warning"} 1' in warning
    assert 'cartwright_robots_stuck{level="critical"} 0' in warning
    assert 'cartwright_robots_stuck{level="warning"} 0' in critical
    assert 'cartwright_robots_stuck{level="critical"} 1' in critical
    assert 'cartwright_robot_stuck_total{level="warning",reason="error"} 1' in critical
    assert 'cartwright_robot_stuck_total{level="critical",reason="error"} 1' in critical


def test_quarantined_robots_have_their_own_status(corridor_wh):
    with running_api(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"}, config=NO_PARKING) as (
        client,
        fleet,
        _,
    ):
        fleet.run(2)
        fleet.manager.quarantine_robot("amr-1")
        lines = scrape(client)
    assert 'cartwright_robots{status="quarantined"} 1' in lines
    assert 'cartwright_robots{status="idle"} 1' in lines
