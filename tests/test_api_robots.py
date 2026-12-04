from api_helpers import running_api
from cartwright.api.auth import KeyBook
from cartwright.sim import Fault, FaultKind, FaultPlan
from cartwright.store import SqliteStore
from cartwright.tasks import TaskState
from fleet_helpers import OrderAudit, run_audited, settings

NO_PARKING = settings(fleet={"park_idle": False})
QUICK_ALARM = settings(fleet={"park_idle": False, "stuck_warning_s": 5, "stuck_critical_s": 15})
CLAIM_MODE = settings(fleet={"dispatch": "claim", "park_idle": False})

TRANSPORT = {"kind": "TRANSPORT", "pickup": "x2y0", "dropoff": "x6y0"}


def api(wh, robots=None, config=NO_PARKING, **options):
    return running_api(wh, robots, config=config, **options)


def test_no_robots_means_an_empty_list(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        assert client.get("/v1/robots").json() == {"items": []}


def test_robots_are_listed_with_their_state(corridor_wh):
    with api(corridor_wh, {"amr-2": "x4y0", "amr-1": "x0y0"}) as (client, fleet, _):
        fleet.run(2)
        items = client.get("/v1/robots").json()["items"]
    assert [r["serial"] for r in items] == ["amr-1", "amr-2"]
    first = items[0]
    assert first["status"] == "idle" and first["online"] is True and first["node"] == "x0y0"
    assert first["charging"] is False and first["driving"] is False
    assert 0.9 <= first["battery"] <= 1.0
    assert first["task_id"] is None and first["order_id"] is None and first["errors"] == []
    assert first["stuck"] is None
    assert first["capabilities"] == {"totes": 1, "max_payload_kg": 25.0, "classes": ["amr"]}


def test_a_working_robot_shows_its_task_and_order(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run_until(
            lambda: fleet.manager.task("t-00001").state is TaskState.IN_PROGRESS, max_ticks=40
        )
        body = client.get("/v1/robots/amr-1").json()
    assert body["status"] == "working" and body["task_id"] == "t-00001"
    assert body["order_id"] == "ord-000001"


def test_a_robot_with_a_fault_reports_its_errors(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        fleet.run(2)
        fleet.hub.robot("amr-1").inject(
            Fault(tick=1, serial="amr-1", kind=FaultKind.FATAL, duration=5)
        )
        fleet.run(2)
        body = client.get("/v1/robots/amr-1").json()
    assert body["status"] == "error"
    assert body["errors"] and body["errors"][0]["level"] == "FATAL"


def test_an_unknown_robot_is_a_404(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        response = client.get("/v1/robots/amr-9")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "robot_not_found"


def test_pause_and_resume_reach_the_robot(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        audit = OrderAudit()
        client.post("/v1/tasks", json=TRANSPORT)
        run_audited(
            fleet,
            audit,
            until=lambda: fleet.manager.task("t-00001").state is TaskState.IN_PROGRESS,
            max_ticks=40,
        )
        paused = client.post("/v1/robots/amr-1/pause")
        run_audited(fleet, audit, until=lambda: fleet.ticks >= 20, max_ticks=40)
        stopped_at = fleet.hub.robot("amr-1").node
        resumed = client.post("/v1/robots/amr-1/resume")
        run_audited(
            fleet,
            audit,
            until=lambda: fleet.manager.task("t-00001").state is TaskState.DONE,
            max_ticks=200,
        )
    assert paused.status_code == resumed.status_code == 202
    assert paused.json() == {"serial": "amr-1", "action": "pause", "action_id": "i-000001"}
    assert resumed.json()["action_id"] == "i-000002"
    assert audit.instants["amr-1"] == ["startPause", "stopPause"]
    assert stopped_at != "x6y0"


def test_controls_reject_unknown_robots(corridor_wh):
    with api(corridor_wh) as (client, _, _):
        for action in ("pause", "resume", "cancel-order", "quarantine", "release-quarantine"):
            response = client.post(f"/v1/robots/amr-9/{action}")
            assert response.status_code == 404, action
        claim = client.post("/v1/robots/amr-9/claim", json={"task_id": "t-1"})
    assert claim.status_code == 404


def test_cancelling_an_order_returns_the_task_to_the_queue(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run_until(
            lambda: fleet.manager.task("t-00001").state is TaskState.IN_PROGRESS, max_ticks=40
        )
        body = client.post("/v1/robots/amr-1/cancel-order").json()
        task = client.get("/v1/tasks/t-00001").json()
    assert body["serial"] == "amr-1" and body["task"]["id"] == "t-00001"
    assert task["state"] == "QUEUED" and task["robot"] is None


def test_cancelling_the_order_of_an_idle_robot_is_harmless(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        fleet.run(2)
        response = client.post("/v1/robots/amr-1/cancel-order")
    assert response.status_code == 200 and response.json() == {"serial": "amr-1", "task": None}


def test_a_robot_can_claim_a_queued_task(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}, config=CLAIM_MODE) as (client, fleet, _):
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run(3)
        assert client.get("/v1/tasks/t-00001").json()["state"] == "QUEUED"
        claimed = client.post("/v1/robots/amr-1/claim", json={"task_id": "t-00001"})
        fleet.run_until(
            lambda: fleet.manager.task("t-00001").state is TaskState.DONE, max_ticks=200
        )
    assert claimed.status_code == 200
    assert claimed.json()["state"] == "ASSIGNED" and claimed.json()["robot"] == "amr-1"


def test_claims_that_cannot_work_are_refused(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}, config=CLAIM_MODE) as (client, fleet, _):
        client.post("/v1/tasks", json=TRANSPORT)
        client.post("/v1/tasks", json={**TRANSPORT, "pickup": "x3y0"})
        fleet.run(3)
        client.post("/v1/robots/amr-1/claim", json={"task_id": "t-00001"})
        busy = client.post("/v1/robots/amr-1/claim", json={"task_id": "t-00002"})
        taken = client.post("/v1/robots/amr-1/claim", json={"task_id": "t-00001"})
        missing = client.post("/v1/robots/amr-1/claim", json={"task_id": "t-00042"})
        invalid = client.post("/v1/robots/amr-1/claim", json={})
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "claim_rejected"
    assert "not available" in busy.json()["error"]["message"]
    assert taken.status_code == 409 and "not QUEUED" in taken.json()["error"]["message"]
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "task_not_found"
    assert invalid.status_code == 422


def test_reading_needs_no_more_than_the_read_scope(corridor_wh):
    store = SqliteStore()
    book = KeyBook(store)
    read = book.create("viewer", ["read"], now_s=0.0)[1]
    dispatch = book.create("operator", ["dispatch"], now_s=0.0)[1]
    with api(corridor_wh, {"amr-1": "x0y0"}, dev=False, store=store) as (client, fleet, _):
        fleet.run(2)
        listing = client.get("/v1/robots", headers={"X-API-Key": read})
        denied = client.post("/v1/robots/amr-1/pause", headers={"X-API-Key": read})
        allowed = client.post("/v1/robots/amr-1/pause", headers={"X-API-Key": dispatch})
    assert listing.status_code == 200 and denied.status_code == 403
    assert allowed.status_code == 202


def test_a_robot_that_is_not_getting_anywhere_is_marked_stuck(corridor_wh):
    robots = {"amr-1": "x0y0", "amr-2": "x6y0"}
    with api(corridor_wh, robots, config=QUICK_ALARM) as (client, fleet, _):
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run(2)
        fleet.hub.robot("amr-1").inject(
            Fault(tick=1, serial="amr-1", kind=FaultKind.FATAL, duration=30)
        )
        fleet.run_until(lambda: bool(fleet.manager.health.stuck()), max_ticks=30)
        busy = client.get("/v1/robots/amr-1").json()
        listed = {r["serial"]: r["stuck"] for r in client.get("/v1/robots").json()["items"]}
    assert busy["stuck"]["level"] == "warning" and busy["stuck"]["reason"] == "error"
    assert busy["stuck"]["detail"] == "injected fatal fault"
    assert busy["stuck"]["since_s"] < fleet.manager.now_s
    assert listed["amr-2"] is None
    assert listed["amr-1"] == busy["stuck"]


def test_an_operator_can_quarantine_a_robot_and_release_it(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"}) as (client, fleet, _):
        fleet.run(2)
        held = client.post("/v1/robots/amr-1/quarantine")
        client.post("/v1/tasks", json=TRANSPORT)
        fleet.run_until(
            lambda: fleet.manager.task("t-00001").state is TaskState.DONE, max_ticks=100
        )
        task = client.get("/v1/tasks/t-00001").json()
        listed = {r["serial"]: r for r in client.get("/v1/robots").json()["items"]}
        released = client.post("/v1/robots/amr-1/release-quarantine")
    assert held.status_code == 200 and held.json()["status"] == "quarantined"
    assert held.json()["quarantine"]["reason"] == "operator"
    assert held.json()["quarantine"]["faults"] == 0
    assert task["robot"] == "amr-2"
    assert listed["amr-1"]["quarantine"] is not None and listed["amr-2"]["quarantine"] is None
    assert released.status_code == 200 and released.json()["quarantine"] is None
    assert released.json()["status"] == "idle"


def test_quarantining_twice_is_harmless(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        fleet.run(2)
        first = client.post("/v1/robots/amr-1/quarantine").json()
        fleet.run(3)
        second = client.post("/v1/robots/amr-1/quarantine").json()
    assert first["quarantine"] == second["quarantine"]


def test_releasing_a_robot_that_is_not_quarantined_is_a_conflict(corridor_wh):
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        fleet.run(2)
        response = client.post("/v1/robots/amr-1/release-quarantine")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_quarantined"


def test_a_robot_that_keeps_failing_is_quarantined_and_says_why(corridor_wh):
    plan = FaultPlan([Fault(t, "amr-1", FaultKind.FATAL, 3) for t in (3, 10, 17)])
    with api(corridor_wh, {"amr-1": "x0y0"}) as (client, fleet, _):
        fleet.faults = plan
        fleet.run(30)
        body = client.get("/v1/robots/amr-1").json()
    assert body["status"] == "quarantined"
    assert body["quarantine"]["reason"] == "faults" and body["quarantine"]["faults"] == 3
