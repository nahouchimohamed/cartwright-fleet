"""A WMS and a picker talk to the API while three simulated robots do the work."""

from api_helpers import running_api
from cartwright.api.auth import KeyBook
from cartwright.store import SqliteStore
from fleet_helpers import OrderAudit, nodes_of

STANDBY = {"amr-1": "x10y13", "amr-2": "x12y13", "amr-3": "x14y13"}

ORDERS = [
    ("WMS-1001", [("x4y2", "SKU-01", 1), ("x8y2", "SKU-02", 2)], "dock-1"),
    (
        "WMS-1002",
        [("x12y6", "SKU-03", 1), ("x16y6", "SKU-04", 1), ("x20y6", "SKU-05", 3)],
        "dock-2",
    ),
    ("WMS-1003", [("x0y10", "SKU-06", 2)], "dock-1"),
    ("WMS-1004", [("x8y10", "SKU-07", 1), ("x4y10", "SKU-08", 1)], "dock-2"),
]


def pick_order(external_ref, picks, dropoff, **extra):
    return {
        "kind": "PICK_ASSIST",
        "external_ref": external_ref,
        "picks": [{"location": loc, "sku": sku, "qty": qty} for loc, sku, qty in picks],
        "dropoff": dropoff,
        **extra,
    }


class Floor:
    """Steps the fleet and plays the picker: confirm whatever a robot is waiting for."""

    def __init__(self, client, fleet):
        self.client, self.fleet = client, fleet
        self.audit = OrderAudit()
        self.frames: list[dict[str, str]] = []
        self.confirmations = 0

    def tick(self):
        self.audit(self.fleet.step())
        self.frames.append(nodes_of(self.fleet))
        waiting = self.client.get("/v1/tasks", params={"state": "IN_PROGRESS"}).json()["items"]
        for task in waiting:
            if task["awaiting_pick"] is not None:
                self.client.post(f"/v1/tasks/{task['id']}/confirm").raise_for_status()
                self.confirmations += 1

    def run_until(self, done, max_ticks=600):
        for _ in range(max_ticks):
            if done():
                return
            self.tick()
        raise TimeoutError(f"not finished after {max_ticks} ticks")

    def jobs(self):
        """The tasks clients asked for; the robots' own charging and parking trips are left out."""
        items = self.client.get("/v1/tasks", params={"limit": 200}).json()["items"]
        return [t for t in items if t["kind"] in {"PICK_ASSIST", "TRANSPORT"}]

    def states(self):
        return {t["external_ref"] or t["id"]: t["state"] for t in self.jobs()}


def test_a_wms_feeds_orders_and_every_one_is_picked_and_delivered(demo_wh, tmp_path):
    store = SqliteStore(tmp_path / "fleet.db")
    book = KeyBook(store)
    key = book.create("wms", ["dispatch"], now_s=0.0)[1]
    with running_api(demo_wh, STANDBY, store=store, dev=False) as (client, fleet, service):
        client.headers["X-API-Key"] = key
        floor = Floor(client, fleet)
        ids = {}
        for ref, picks, dropoff in ORDERS:
            response = client.post("/v1/tasks", json=pick_order(ref, picks, dropoff))
            assert response.status_code == 201
            ids[ref] = response.json()["id"]
        replay = client.post("/v1/tasks", json=pick_order(*ORDERS[0]))
        assert replay.status_code == 200 and replay.json()["id"] == ids["WMS-1001"]

        floor.run_until(lambda: all(s == "DONE" for s in floor.states().values()))

        finished = {t["external_ref"]: t for t in floor.jobs()}
        robots = client.get("/v1/robots").json()["items"]

    assert set(finished) == set(ids) and all(t["state"] == "DONE" for t in finished.values())
    assert all(t["robot"] in STANDBY and t["finished_at_s"] is not None for t in finished.values())
    assert floor.confirmations == sum(len(picks) for _, picks, _ in ORDERS)
    assert floor.audit.problems == []
    assert all(len(set(frame.values())) == len(frame) for frame in floor.frames)
    assert {r["serial"] for r in robots} == set(STANDBY)
    assert all(r["task_id"] is None or r["status"] in {"working", "charging"} for r in robots)
    stored = {t.id: t.state.value for t in store.list_tasks() if t.id in ids.values()}
    assert stored == {task_id: "DONE" for task_id in ids.values()}
    picks_logged = store.events(kind="pick_requested", limit=100)
    assert len(picks_logged) == floor.confirmations


def test_cancelling_and_reprioritising_while_robots_work(demo_wh):
    with running_api(demo_wh, STANDBY) as (client, fleet, _):
        floor = Floor(client, fleet)
        client.post("/v1/tasks", json=pick_order("WMS-2001", ORDERS[1][1], "dock-2"))
        doomed = client.post(
            "/v1/tasks", json={"kind": "TRANSPORT", "pickup": "x20y2", "dropoff": "dock-1"}
        ).json()["id"]
        late = client.post(
            "/v1/tasks", json={"kind": "TRANSPORT", "pickup": "x0y6", "dropoff": "dock-1"}
        ).json()["id"]

        floor.run_until(lambda: floor.states()["WMS-2001"] == "IN_PROGRESS", max_ticks=100)
        assert client.patch(f"/v1/tasks/{late}", json={"priority": 9}).json()["priority"] == 9
        assert client.post(f"/v1/tasks/{doomed}/cancel").json()["state"] == "CANCELLED"
        floor.run_until(
            lambda: floor.states()["WMS-2001"] == "DONE" and floor.states()[late] == "DONE"
        )
        states = floor.states()
        assert client.post(f"/v1/tasks/{doomed}/cancel").status_code == 409

    assert states[doomed] == "CANCELLED" and states["WMS-2001"] == "DONE"
    assert floor.audit.problems == []
    assert all(len(set(frame.values())) == len(frame) for frame in floor.frames)


def test_a_robot_that_loses_its_order_leaves_the_task_for_someone_else(demo_wh):
    with running_api(demo_wh, STANDBY) as (client, fleet, _):
        floor = Floor(client, fleet)
        task = client.post(
            "/v1/tasks", json={"kind": "TRANSPORT", "pickup": "x20y6", "dropoff": "dock-2"}
        ).json()["id"]
        floor.run_until(lambda: floor.states()[task] == "IN_PROGRESS", max_ticks=100)
        robot = client.get(f"/v1/tasks/{task}").json()["robot"]
        released = client.post(f"/v1/robots/{robot}/cancel-order").json()
        assert released["task"]["id"] == task
        floor.run_until(lambda: floor.states()[task] == "DONE")
    assert floor.audit.problems == []
