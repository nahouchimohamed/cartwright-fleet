import pytest
from starlette.websockets import WebSocketDisconnect

from api_helpers import drain, running_api
from cartwright.api.auth import KeyBook
from cartwright.protocol.enums import InstantActionType
from cartwright.sim import SimRobot
from cartwright.store import SqliteStore
from cartwright.tasks import TaskState
from fleet_helpers import settings

NO_PARKING = settings(fleet={"park_idle": False})
TRANSPORT = {"kind": "TRANSPORT", "pickup": "x2y0", "dropoff": "x6y0"}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def api(wh, clock=None, **options):
    options.setdefault("config", NO_PARKING)
    return running_api(wh, clock=clock or Clock(), **options)


def publish(ws, robot, now):
    for uplink in robot.step(now):
        ws.send_json({"topic": uplink.topic.value, "payload": uplink.payload})
    drain(ws)


def step(client, service, ws, robot, clock):
    """One round trip: the robot reports, the manager ticks, the robot hears the result."""
    clock.now += 1.0
    publish(ws, robot, clock.now)
    client.portal.call(service.step)
    received = drain(ws)
    for message in received:
        robot.receive(message["topic"], message["payload"], clock.now)
    return received


def test_a_robot_with_the_right_token_is_let_in(corridor_wh):
    with api(corridor_wh, dev=False, store=SqliteStore(), robot_token="s3cret") as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1?token=s3cret") as ws:
            assert drain(ws) == []
            assert svc.links.connected() == ["amr-1"]


@pytest.mark.parametrize("path", ["/ws/robots/amr-1", "/ws/robots/amr-1?token=wrong"])
def test_a_robot_with_the_wrong_token_is_refused(corridor_wh, path):
    with api(corridor_wh, dev=False, store=SqliteStore(), robot_token="s3cret") as (c, _, svc):
        with pytest.raises(WebSocketDisconnect) as refused, c.websocket_connect(path):
            pass
        assert refused.value.code == 1008
        assert svc.links.connected() == []


def test_without_a_configured_token_robots_are_refused(corridor_wh):
    with api(corridor_wh, dev=False, store=SqliteStore()) as (c, _, _):
        with pytest.raises(WebSocketDisconnect), c.websocket_connect("/ws/robots/amr-1?token=x"):
            pass


def test_dev_mode_needs_no_token(corridor_wh):
    with api(corridor_wh) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1"):
            assert svc.links.connected() == ["amr-1"]


def test_reports_from_the_robot_reach_the_manager(corridor_wh):
    clock = Clock()
    robot = SimRobot("amr-1", corridor_wh, "x3y0")
    with api(corridor_wh, clock) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1") as ws:
            clock.now = 1.0
            publish(ws, robot, clock.now)
            record = svc.manager.registry.get("amr-1")
            assert record.online and record.node == "x3y0" and record.last_seen_s == 1.0


def test_the_manager_pushes_orders_to_the_robot(corridor_wh):
    clock = Clock()
    robot = SimRobot("amr-1", corridor_wh, "x0y0")
    with api(corridor_wh, clock) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1") as ws:
            step(c, svc, ws, robot, clock)
            c.post("/v1/tasks", json=TRANSPORT)
            pushed = step(c, svc, ws, robot, clock)
    orders = [m for m in pushed if m["topic"] == "order"]
    assert len(orders) == 1
    assert orders[0]["payload"]["orderId"] == "ord-000001"
    assert orders[0]["payload"]["serialNumber"] == "amr-1"


def test_a_robot_finishes_a_task_over_the_websocket(corridor_wh):
    clock = Clock()
    robot = SimRobot("amr-1", corridor_wh, "x0y0")
    with api(corridor_wh, clock) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1") as ws:
            step(c, svc, ws, robot, clock)
            c.post("/v1/tasks", json=TRANSPORT)
            for _ in range(80):
                step(c, svc, ws, robot, clock)
                if svc.manager.task("t-00001").state is TaskState.DONE:
                    break
            assert svc.manager.task("t-00001").state is TaskState.DONE
            assert robot.node == "x6y0"


def test_messages_for_robots_without_a_link_are_counted(corridor_wh):
    clock = Clock()
    robot = SimRobot("amr-1", corridor_wh, "x0y0")
    with api(corridor_wh, clock) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1") as ws:
            step(c, svc, ws, robot, clock)
        svc.manager.register_robot("amr-2")
        svc.manager.send_instant("amr-2", InstantActionType.STATE_REQUEST)
        c.portal.call(svc.step)
    assert svc.links.undelivered == 1


def test_bad_messages_get_an_error_and_the_link_stays_up(corridor_wh):
    with api(corridor_wh) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1") as ws:
            ws.send_text("this is not json")
            assert ws.receive_json()["topic"] == "error"
            ws.send_json([1, 2, 3])
            assert ws.receive_json()["payload"]["message"] == "a message must be a JSON object"
            ws.send_json({"topic": "order", "payload": {}})
            assert ws.receive_json()["topic"] == "error"
            ws.send_json({"topic": "state", "payload": "nope"})
            assert ws.receive_json()["topic"] == "error"
            ws.send_bytes(b"\x00\x01")
            assert ws.receive_json()["topic"] == "error"
            assert drain(ws) == []
        assert svc.manager.rejected_messages == 0


def test_a_state_that_does_not_validate_is_rejected_by_the_manager(corridor_wh):
    with api(corridor_wh) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1") as ws:
            ws.send_json({"topic": "state", "payload": {"orderId": "x"}})
            drain(ws)
        assert svc.manager.rejected_messages == 1


def test_a_robot_whose_link_drops_goes_offline_at_once(corridor_wh):
    clock = Clock()
    robot = SimRobot("amr-1", corridor_wh, "x0y0")
    with api(corridor_wh, clock) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1") as ws:
            clock.now = 1.0
            publish(ws, robot, clock.now)
            assert svc.manager.robot_status("amr-1") == "idle"
        assert svc.links.connected() == []
        assert svc.manager.robot_status("amr-1") == "offline"
        with c.websocket_connect("/ws/robots/amr-1"):
            assert svc.manager.robot_status("amr-1") == "idle"


def test_a_new_connection_replaces_the_old_one(corridor_wh):
    with api(corridor_wh) as (c, _, svc):
        with c.websocket_connect("/ws/robots/amr-1") as first:
            with c.websocket_connect("/ws/robots/amr-1") as second:
                with pytest.raises(WebSocketDisconnect) as closed:
                    first.receive_json()
                assert closed.value.code == 1000
                assert drain(second) == []
                assert svc.links.connected() == ["amr-1"]
            assert svc.links.connected() == []


def test_dashboards_start_with_a_snapshot(corridor_wh):
    with api(corridor_wh) as (c, _, _):
        c.post("/v1/tasks", json=TRANSPORT)
        with c.websocket_connect("/ws/events") as ws:
            first = ws.receive_json()
    assert first["type"] == "snapshot" and first["robots"] == []
    assert first["tasks"] == {
        "QUEUED": 1,
        "ASSIGNED": 0,
        "IN_PROGRESS": 0,
        "DONE": 0,
        "FAILED": 0,
        "CANCELLED": 0,
    }


def test_dashboards_see_events_then_a_snapshot_after_each_tick(corridor_wh):
    clock = Clock()
    with api(corridor_wh, clock) as (c, _, svc):
        with c.websocket_connect("/ws/events") as ws:
            assert ws.receive_json()["type"] == "snapshot"
            c.post("/v1/tasks", json=TRANSPORT)
            clock.now = 5.0
            c.portal.call(svc.step)
            batch = drain(ws)
    kinds = [m["type"] for m in batch]
    assert kinds == ["event", "snapshot"]
    assert batch[0]["event"]["kind"] == "task_state_changed"
    assert batch[0]["event"]["new"] == "QUEUED" and batch[0]["event"]["task_id"] == "t-00001"
    assert batch[1]["tick"] == 1 and batch[1]["now_s"] == 5.0


def test_every_dashboard_gets_the_same_feed(corridor_wh):
    with api(corridor_wh) as (c, _, svc):
        with c.websocket_connect("/ws/events") as a, c.websocket_connect("/ws/events") as b:
            a.receive_json()
            b.receive_json()
            c.post("/v1/tasks", json=TRANSPORT)
            c.portal.call(svc.step)
            first, second = drain(a), drain(b)
        assert svc.feed.clients == 0
    assert first == second and [m["type"] for m in first] == ["event", "snapshot"]


def test_nothing_is_queued_while_nobody_watches(corridor_wh):
    with api(corridor_wh) as (c, _, svc):
        c.post("/v1/tasks", json=TRANSPORT)
        c.portal.call(svc.step)
        assert svc.feed._pending == []


def test_the_event_feed_needs_a_key_unless_in_dev_mode(corridor_wh):
    store = SqliteStore()
    key = KeyBook(store).create("viewer", ["read"], now_s=0.0)[1]
    with api(corridor_wh, dev=False, store=store, robot_token="t") as (c, _, _):
        with pytest.raises(WebSocketDisconnect) as refused, c.websocket_connect("/ws/events"):
            pass
        assert refused.value.code == 1008
        with c.websocket_connect(f"/ws/events?api_key={key}") as ws:
            assert ws.receive_json()["type"] == "snapshot"
        with c.websocket_connect("/ws/events", headers={"X-API-Key": key}) as ws:
            assert ws.receive_json()["type"] == "snapshot"
        with pytest.raises(WebSocketDisconnect), c.websocket_connect("/ws/events?api_key=nope"):
            pass


def test_snapshots_carry_the_closed_nodes(corridor_wh):
    clock = Clock()
    with api(corridor_wh, clock) as (c, _, svc):
        c.post("/v1/map/blocks", json={"node": "x4y0", "ttl_s": 30})
        with c.websocket_connect("/ws/events") as ws:
            first = ws.receive_json()
            c.delete("/v1/map/blocks/x4y0")
            c.portal.call(svc.step)
            batch = drain(ws)
    assert first["blocks"] == [{"node": "x4y0", "source": "api", "since_s": 0.0, "expires_s": 30.0}]
    assert [m["type"] for m in batch] == ["event", "snapshot"]
    assert batch[0]["event"]["kind"] == "blockage_expired" and batch[0]["event"]["removed"] is True
    assert batch[1]["blocks"] == []
