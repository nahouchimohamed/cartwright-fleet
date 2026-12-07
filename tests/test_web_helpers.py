"""The dashboard's pure helpers, run with node. Skipped where node is not installed."""

import json
import shutil
import subprocess
import typing
from dataclasses import fields

import pytest

from cartwright import events
from cartwright.api.app import WEB_DIR

NODE = shutil.which("node")
FLAGS = ["--experimental-default-type=module", "--input-type=module"]

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def run_js(body: str) -> object:
    """Run ``body`` as a module with the dashboard's modules imported, return what it printed."""
    imports = "\n".join(
        f"import * as {name} from {json.dumps((WEB_DIR / f'{name}.js').as_uri())};"
        for name in ("blocks", "events", "map", "robots", "tasks")
    )
    run = f"const out = await (async () => {{ {body} }})();"
    source = f"{imports}\n{run}\nconsole.log(JSON.stringify(out));"
    done = subprocess.run(
        [NODE, *FLAGS, "-e", source],
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    if done.returncode != 0 and "bad option" in done.stderr:
        pytest.skip("this node does not know --experimental-default-type")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def sample(event_type: type[events.Event]) -> dict[str, object]:
    """An event of the given class with plausible values, in the form the feed sends."""
    hints = typing.get_type_hints(event_type)
    values: dict[str, object] = {}
    for field in fields(event_type):
        hint = hints[field.name]
        if hint is float:
            values[field.name] = 12.0
        elif hint is int:
            values[field.name] = 3
        elif typing.get_origin(hint) is tuple:
            values[field.name] = ("amr-01", "amr-02")
        else:
            values[field.name] = "amr-07"
    return events.event_to_dict(event_type(**values))


def all_event_types() -> list[type[events.Event]]:
    return [
        cls
        for cls in vars(events).values()
        if isinstance(cls, type) and issubclass(cls, events.Event) and cls is not events.Event
    ]


@pytest.mark.parametrize("event_type", all_event_types(), ids=lambda cls: cls.__name__)
def test_every_event_has_its_own_wording(event_type):
    event = sample(event_type)
    text = run_js(f"return events.describe({json.dumps(event)});")
    assert isinstance(text, str) and text
    assert "undefined" not in text and "[object" not in text
    assert text != event["kind"].replace("_", " "), f"{event['kind']} has no wording in events.js"


def test_a_task_change_names_the_task_the_states_and_the_robot():
    event = {
        "kind": "task_state_changed",
        "at_s": 1.0,
        "task_id": "t-00007",
        "old": "ASSIGNED",
        "new": "IN_PROGRESS",
        "robot": "amr-03",
    }
    text = run_js(f"return events.describe({json.dumps(event)});")
    assert text == "t-00007 assigned → in_progress on amr-03"


def test_a_blockage_says_who_closed_the_node():
    base = {"kind": "blockage_added", "at_s": 1.0, "node": "x4y2", "expires_s": None}
    robot = run_js(f"return events.describe({json.dumps({**base, 'source': 'robot:amr-03'})});")
    assert robot == "x4y2 closed after amr-03 reported an obstacle"
    operator = run_js(f"return events.describe({json.dumps({**base, 'source': 'api'})});")
    assert operator == "x4y2 closed by an operator"


def test_a_node_opens_again_by_itself_or_by_hand():
    base = {"kind": "blockage_expired", "at_s": 1.0, "node": "x4y2"}
    assert run_js(f"return events.describe({json.dumps({**base, 'removed': False})});") == (
        "x4y2 open again"
    )
    assert run_js(f"return events.describe({json.dumps({**base, 'removed': True})});") == (
        "x4y2 reopened by an operator"
    )


@pytest.mark.parametrize(
    ("reason", "detail", "node", "expected"),
    [
        (
            "offline",
            None,
            "x4y2",
            "amr-03 is stuck (critical) on t-00007: not reporting, last seen at x4y2",
        ),
        (
            "error",
            "motor fault",
            "x4y2",
            "amr-03 is stuck (critical) on t-00007: reports an error (motor fault)",
        ),
        (
            "obstacle",
            "box in the aisle",
            "x4y2",
            "amr-03 is stuck (critical) on t-00007: something is in its way (box in the aisle)",
        ),
        (
            "closed_node",
            "x5y2",
            "x4y2",
            "amr-03 is stuck (critical) on t-00007: x5y2 ahead is closed",
        ),
        ("blocked", "amr-05", "x4y2", "amr-03 is stuck (critical) on t-00007: waiting for amr-05"),
        (
            "no_progress",
            None,
            "x4y2",
            "amr-03 is stuck (critical) on t-00007: no progress for 125 s",
        ),
    ],
)
def test_a_stuck_robot_says_why(reason, detail, node, expected):
    event = {
        "kind": "robot_stuck",
        "at_s": 130.0,
        "serial": "amr-03",
        "task_id": "t-00007",
        "level": "critical",
        "reason": reason,
        "stuck_s": 125.0,
        "node": node,
        "detail": detail,
    }
    assert run_js(f"return events.describe({json.dumps(event)});") == expected


def test_a_robot_that_moves_again_says_for_how_long_it_was_stuck():
    event = {"kind": "robot_recovered", "at_s": 160.0, "serial": "amr-03", "stuck_s": 37.6}
    text = run_js(f"return events.describe({json.dumps(event)});")
    assert text == "amr-03 is moving again after 38 s"


def test_a_robot_that_is_fine_has_no_badge():
    assert run_js('return robots.stuckNote({ serial: "amr-01", stuck: null });') is None
    assert run_js('return robots.stuckNote({ serial: "amr-01" });') is None


def test_a_slow_robot_and_a_stuck_one_get_different_badges():
    robot = {
        "serial": "amr-01",
        "node": "x4y2",
        "stuck": {"level": "warning", "reason": "blocked", "since_s": 12.0, "detail": "amr-02"},
    }
    warning = run_js(f"return robots.stuckNote({json.dumps(robot)});")
    assert warning == {"level": "warning", "label": "slow", "text": "waiting for amr-02"}
    robot["stuck"].update(level="critical", reason="offline", detail=None)
    critical = run_js(f"return robots.stuckNote({json.dumps(robot)});")
    assert critical == {
        "level": "critical",
        "label": "stuck",
        "text": "not reporting, last seen at x4y2",
    }


def test_a_quarantine_says_whether_the_faults_or_an_operator_caused_it():
    base = {"kind": "robot_quarantined", "at_s": 1.0, "serial": "amr-03"}
    faults = run_js(
        f"return events.describe({json.dumps({**base, 'reason': 'faults', 'faults': 3})});"
    )
    assert faults == "amr-03 taken out of service after 3 fatal errors"
    operator = run_js(f"return events.describe({json.dumps({**base, 'reason': 'operator'})});")
    assert operator == "amr-03 taken out of service by an operator"


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(45, "45 s"), (119, "119 s"), (120, "2 min"), (3000, "50 min"), (7200, "2 h"), (30000, "8 h")],
)
def test_a_release_says_how_long_the_robot_was_out(seconds, expected):
    event = {"kind": "robot_released", "at_s": 1.0, "serial": "amr-03", "quarantined_s": seconds}
    text = run_js(f"return events.describe({json.dumps(event)});")
    assert text == f"amr-03 back in service after {expected}"


def test_every_robot_status_has_a_colour_on_the_map():
    from cartwright.metrics import ROBOT_STATUSES

    colours = run_js("return map.STATUS_COLORS;")
    assert sorted(colours) == sorted(ROBOT_STATUSES)


def test_an_unknown_event_is_worded_from_its_kind():
    text = run_js('return events.describe({ kind: "robot_got_lost", at_s: 0 });')
    assert text == "robot got lost"


def test_clock_labels_tell_wall_time_from_simulated_seconds():
    assert run_js("return events.clockLabel(42.4);") == "42 s"
    assert "2" in run_js("return events.clockLabel(1.7e9);")


def test_nodes_are_parsed_into_columns_and_rows():
    assert run_js('return map.parseNode("x12y5");') == [12, 5]
    assert run_js('return [map.parseNode("nowhere"), map.parseNode(null)];') == [None, None]


def test_the_battery_colour_warns_below_a_quarter():
    colours = run_js("return [0.1, 0.4, 0.9].map(map.batteryColor);")
    assert len(set(colours)) == 3 and colours[0] == "#d94f4f"


def test_a_closed_node_says_who_closed_it_and_until_when():
    robot = {"node": "x4y2", "source": "robot:amr-03", "since_s": 1.0, "expires_s": 90.0}
    operator = {"node": "x4y2", "source": "api", "since_s": 1.0, "expires_s": None}
    assert run_js(f"return blocks.blockReason({json.dumps(robot)});") == (
        "amr-03 reported an obstacle"
    )
    assert run_js(f"return blocks.blockReason({json.dumps(operator)});") == (
        "closed by an operator"
    )
    assert run_js(f"return blocks.blockUntil({json.dumps(robot)});") == "until 90 s"
    assert run_js(f"return blocks.blockUntil({json.dumps(operator)});") == "until opened"


DRAW_CLOSED = """
  globalThis.window = { devicePixelRatio: 1 };
  globalThis.ResizeObserver = class { observe() {} };
  const calls = [];
  const ctx = new Proxy({}, {
    get: (_, name) => (...args) => { calls.push([name, ...args]); },
    set: () => true,
  });
  const canvas = {
    getContext: () => ctx,
    parentElement: { clientWidth: 264 },
    style: {},
    addEventListener() {},
  };
  const view = new map.MapView(canvas);
  view.setMap({
    name: "t", width: 3, height: 2, grid: ["...", "..."], stations: [], one_way: [], blocked: [],
  });
  calls.length = 0;
  view.setBlocks(BLOCKS);
  return {
    crosses: calls.filter(([name]) => name === "stroke").length,
    squares: calls.filter(([name, x, y]) => name === "fillRect" && x % 80 === 0 && y % 80 === 0)
      .map(([, x, y, w, h]) => [x, y, w, h]),
  };
"""


def test_closed_nodes_are_drawn_where_they_are():
    blocks = [{"node": "x1y0", "source": "api"}, {"node": "x2y1", "source": "robot:amr-1"}]
    drawn = run_js(DRAW_CLOSED.replace("BLOCKS", json.dumps(blocks)))
    assert drawn["crosses"] == 2
    assert [80, 0, 80, 80] in drawn["squares"] and [160, 80, 80, 80] in drawn["squares"]


def test_a_closed_node_that_is_not_a_grid_node_is_skipped():
    stray = json.dumps([{"node": "somewhere", "source": "api"}])
    drawn = run_js(DRAW_CLOSED.replace("BLOCKS", stray))
    assert drawn["crosses"] == 0


def task(identifier, state, priority=5, **extra):
    return {
        "id": identifier,
        "state": state,
        "priority": priority,
        "kind": "PICK_ASSIST",
        "stops": [{}, {}],
        "stop_index": 0,
        "awaiting_pick": None,
        "failure_reason": None,
        "finished_at_s": None,
        **extra,
    }


def test_open_tasks_come_first_by_state_then_priority_and_finished_ones_newest_first():
    tasks = [
        task("t-3", "QUEUED", 5),
        task("t-9", "DONE", finished_at_s=10.0),
        task("t-1", "QUEUED", 8),
        task("t-2", "IN_PROGRESS", 1),
        task("t-8", "FAILED", finished_at_s=20.0),
        task("t-4", "ASSIGNED", 5),
    ]
    ordered = run_js(f"return tasks.orderTasks({json.dumps(tasks)}).map((t) => t.id);")
    assert ordered == ["t-2", "t-4", "t-1", "t-3", "t-8", "t-9"]


def test_progress_says_what_a_waiting_robot_needs():
    waiting = task(
        "t-1", "IN_PROGRESS", awaiting_pick={"location": "x4y9", "sku": "SKU-1", "qty": 3}
    )
    assert run_js(f"return tasks.progressLabel({json.dumps(waiting)});") == (
        "waiting for 3 × SKU-1 at x4y9"
    )
    failed = task("t-2", "FAILED", failure_reason="no route")
    assert run_js(f"return tasks.progressLabel({json.dumps(failed)});") == "no route"
    moving = task("t-3", "IN_PROGRESS", stop_index=1)
    assert run_js(f"return tasks.progressLabel({json.dumps(moving)});") == "stop 2 of 2"
