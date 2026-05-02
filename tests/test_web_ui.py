"""The dashboard is plain files; these tests check how it is served and that it matches the API."""

import re

import pytest

from api_helpers import running_api
from cartwright.api.app import WEB_DIR

ROBOTS = {"amr-01": "x10y13", "amr-02": "x12y13"}


@pytest.fixture
def served(demo_wh):
    with running_api(demo_wh, ROBOTS) as running:
        yield running


def test_the_dashboard_is_served_as_a_page(served):
    client, _, _ = served
    page = client.get("/ui/")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert "<title>Cartwright</title>" in page.text


def test_the_root_and_the_bare_path_lead_to_it(served):
    client, _, _ = served
    for path in ("/", "/ui"):
        moved = client.get(path, follow_redirects=False)
        assert moved.status_code in (302, 307)
        assert moved.headers["location"].endswith("/ui/")


def test_scripts_and_styles_have_their_own_content_types(served):
    client, _, _ = served
    assert "javascript" in client.get("/ui/app.js").headers["content-type"]
    assert client.get("/ui/style.css").headers["content-type"].startswith("text/css")


def test_the_page_may_only_run_its_own_scripts(served):
    client, _, _ = served
    headers = client.get("/ui/").headers
    policy = headers["content-security-policy"]
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" in client.get("/ui/app.js").headers


def test_the_markup_has_nothing_inline_that_the_policy_would_block():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert 'style="' not in html
    assert re.findall(r"<script(?![^>]*\bsrc=)", html) == []
    assert not re.search(r"\son\w+=", html)


def test_every_file_the_page_loads_exists():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    assets = re.findall(r'(?:src|href)="([^"#]+)"', html)
    assert {"style.css", "app.js"} <= set(assets)
    for asset in assets:
        assert (WEB_DIR / asset).is_file(), asset
    for script in WEB_DIR.glob("*.js"):
        for module in re.findall(r'from "\./([\w.-]+)"', script.read_text(encoding="utf-8")):
            assert (WEB_DIR / module).is_file(), f"{script.name} imports {module}"


def test_the_page_needs_no_key_but_the_data_does(demo_wh):
    with running_api(demo_wh, dev=False) as (client, _, _):
        assert client.get("/ui/").status_code == 200
        assert client.get("/v1/map").status_code == 401


def test_the_map_has_what_the_script_draws(served):
    client, _, _ = served
    layout = client.get("/v1/map").json()
    assert set(layout) >= {"name", "width", "height", "grid", "stations", "one_way", "blocked"}
    assert all(set(s) == {"name", "kind", "node"} for s in layout["stations"])
    assert all(set(rule) == {"rect", "direction"} for rule in layout["one_way"])
    script = (WEB_DIR / "map.js").read_text(encoding="utf-8")
    for kind in {s["kind"] for s in layout["stations"]}:
        assert kind in script, f"map.js has no colour for {kind}"


def test_the_feed_has_what_the_script_reads(served):
    client, fleet, service = served
    fleet.run(3)
    with client.websocket_connect("/ws/events") as ws:
        snapshot = ws.receive_json()
    assert snapshot["type"] == "snapshot"
    assert set(snapshot) >= {"tick", "now_s", "robots", "tasks"}
    robot = snapshot["robots"][0]
    assert set(robot) >= {"serial", "status", "online", "node", "battery", "task_id"}
    app = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    for state in snapshot["tasks"]:
        assert state in app, f"app.js does not list the task state {state}"


def test_every_element_a_script_looks_up_is_in_the_page():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    present = set(re.findall(r'id="([^"]+)"', html))
    for script in WEB_DIR.glob("*.js"):
        wanted = set(re.findall(r'\$\("([\w-]+)"\)', script.read_text(encoding="utf-8")))
        assert wanted <= present, f"{script.name} looks for {sorted(wanted - present)}"


PICKING = {
    "kind": "PICK_ASSIST",
    "picks": [{"location": "x3y4", "sku": "SKU-1", "qty": 2}],
    "dropoff": "dock-1",
}


def test_the_task_list_has_what_the_table_shows(served):
    client, _, _ = served
    client.post("/v1/tasks", json={**PICKING, "external_ref": "SO-100", "priority": 7})
    (task,) = client.get("/v1/tasks?state=QUEUED&limit=200").json()["items"]
    assert set(task) >= {
        "id",
        "kind",
        "state",
        "priority",
        "external_ref",
        "robot",
        "stops",
        "stop_index",
        "awaiting_pick",
        "failure_reason",
        "finished_at_s",
    }
    assert task["state"] == "QUEUED" and task["awaiting_pick"] is None
    script = (WEB_DIR / "tasks.js").read_text(encoding="utf-8")
    for state in ("IN_PROGRESS", "ASSIGNED", "QUEUED", "DONE", "FAILED", "CANCELLED"):
        assert state in script


def test_the_table_waits_for_the_pick_the_manager_reports(served):
    client, fleet, _ = served
    created = client.post("/v1/tasks", json=PICKING).json()
    fleet.run_until(
        lambda: client.get(f"/v1/tasks/{created['id']}").json()["awaiting_pick"] is not None,
        max_ticks=200,
    )
    waiting = client.get(f"/v1/tasks/{created['id']}").json()["awaiting_pick"]
    assert set(waiting) >= {"location", "sku", "qty"}
    assert client.post(f"/v1/tasks/{created['id']}/confirm").status_code == 200
    fleet.run_until(
        lambda: client.get(f"/v1/tasks/{created['id']}").json()["awaiting_pick"] is None,
        max_ticks=20,
    )


def test_the_buttons_call_endpoints_that_behave_as_the_script_expects(served):
    client, _, _ = served
    task = client.post("/v1/tasks", json=PICKING).json()
    refused = client.post(f"/v1/tasks/{task['id']}/confirm")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "not_awaiting_confirmation"
    cancelled = client.post(f"/v1/tasks/{task['id']}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["state"] == "CANCELLED"
    again = client.post(f"/v1/tasks/{task['id']}/cancel")
    assert again.status_code == 409 and again.json()["error"]["code"] == "task_finished"
    script = (WEB_DIR / "tasks.js").read_text(encoding="utf-8")
    assert "/v1/tasks/${encodeURIComponent(task.id)}/${verb}" in script
    assert '"confirm"' in script and '"cancel"' in script
