# Configuration and operations

## Running it

From a checkout, with Python 3.11 or newer:

```sh
pip install .
cartwright serve --map demo-dc --dev        # authentication off, for a first look
```

The dashboard is at <http://127.0.0.1:8000/ui/>. `cartwright sim` starts the same server with
simulated robots and a simulated picker, so there is something to watch:

```sh
cartwright sim --robots 6 --backlog 12 --seed 1
```

With Docker, the image listens on port 8000, keeps its database in `/data` and ships the demo
map. Without `--dev` it needs a robot token, and the first API key is made with the same image:

```sh
export CARTWRIGHT_ROBOT_TOKEN="$(openssl rand -hex 24)"
docker compose up --build -d
docker compose run --rm cartwright keys create --name wms --scopes dispatch
```

Cartwright does not terminate TLS. Put it behind a reverse proxy that does, and let that proxy
pass WebSocket upgrades for `/ws/`.

## Commands

| Command | What it does |
| --- | --- |
| `cartwright serve` | Runs the manager and its API. `--config`, `--db`, `--host`, `--port` and `--map` override the settings; `--dev` turns authentication off. |
| `cartwright sim` | `serve` with simulated robots (`--robots`, `--backlog`, `--seed`, `--tick-s`) and a picker that confirms picks (`--no-picker` leaves them waiting). |
| `cartwright bench` | Plays a seeded workload through the manager and prints the measurements as JSON (see below). |
| `cartwright map-check FILE\|NAME` | Validates a map, prints what is in it, and with `--svg FILE` draws it. |
| `cartwright keys create\|list\|revoke` | Manages API keys in the database. |

## Settings

Settings come from, in increasing priority: built-in defaults, a YAML file given with
`--config`, environment variables, and the command line flags listed above. Every problem found
is reported at once, and an unknown key is an error.

An environment variable is `CARTWRIGHT_<SECTION>__<KEY>`, for example
`CARTWRIGHT_TRAFFIC__LOOKAHEAD=6`. Values are read as YAML, so `true`, `0.5` and `8000` work.

```yaml
server:
  host: 0.0.0.0
  port: 8000
  map: maps/my-warehouse.yaml
fleet:
  strategy: hungarian
battery:
  low: 0.25
store:
  path: /var/lib/cartwright/cartwright.db
wms:
  webhook_url: https://wms.example.com/hooks/cartwright
log:
  format: json
```

| Key | Default | Meaning |
| --- | --- | --- |
| `server.host` | `127.0.0.1` | Address to listen on. |
| `server.port` | `8000` | Port to listen on. |
| `server.map` | none | A map file, or the name of a bundled map (`demo-dc`, `corridor`). |
| `fleet.tick_s` | `1.0` | Seconds between ticks. |
| `fleet.heartbeat_timeout_s` | `10.0` | A robot that sent nothing for this long is marked lost. |
| `fleet.strategy` | `hungarian` | `hungarian`, `greedy` or `auction`. |
| `fleet.dispatch` | `auto` | `auto` lets the allocator assign tasks. `claim` leaves it to `POST /v1/robots/{serial}/claim`. |
| `fleet.allocation_window` | `32` | How many queued tasks the allocator looks at per tick. |
| `fleet.park_idle` | `true` | Send idle robots to a free standby cell. |
| `fleet.order_resend_s` | `8.0` | How long a robot may take to report an order or update before it is sent again. |
| `fleet.stuck_warning_s` | `30.0` | A robot with an order that makes no progress for this long is reported stuck (warning). |
| `fleet.stuck_critical_s` | `120.0` | The warning becomes critical after this long. Must be above `stuck_warning_s`. |
| `fleet.quarantine_after` | `3` | A robot that reports this many fatal errors within `quarantine_window_s` is taken out of service. `0` never does. |
| `fleet.quarantine_window_s` | `900.0` | The time those fatal errors have to fall in. |
| `traffic.lookahead` | `4` | Nodes ahead of a robot that are locked and released (1 to 16). |
| `traffic.side_step_depth` | `6` | How far from its node a robot may step aside to break a deadlock (1 to 20). |
| `traffic.replan_after` | `3` | Ticks behind a parked robot before a route around it is looked for. |
| `traffic.aging_ticks` | `50` | Ticks a robot waits for a lock before its priority rises by one, up to 9. |
| `traffic.obstacle_ttl_s` | `60` | Seconds a node stays closed after a robot reported an obstacle on it. Every new report extends it. |
| `battery.low` | `0.25` | Robots below this charge go to a charger. |
| `battery.resume` | `0.8` | Charging stops here, unless work is waiting that needs more. Must be above `low`. |
| `battery.min_task` | `0.2` | Charge a robot must keep in reserve after a task. |
| `battery.drain_per_node` | `0.002` | Charge a robot is assumed to use per node driven. |
| `store.path` | `cartwright.db` | The SQLite file. |
| `wms.webhook_url` | none | Where task changes are posted. Needs a `secret`. |
| `wms.secret` | none | Signs deliveries. Set it with `CARTWRIGHT_WMS__SECRET`, not in a file. |
| `wms.timeout_s` | `5.0` | Per attempt. |
| `wms.max_retries` | `5` | Retries after the first attempt (0 to 20). |
| `wms.base_delay_s` | `1.0` | The first retry waits this long, then twice as long each time. |
| `wms.max_delay_s` | `60.0` | The longest wait between retries. |
| `log.level` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `log.format` | `json` | `json` or `text`. |

`CARTWRIGHT_ROBOT_TOKEN` is not a setting; `serve` reads it directly.

## Access

- **Robots** open `/ws/robots/{serial}?token=<CARTWRIGHT_ROBOT_TOKEN>`. Without a token set,
  and without `--dev`, no robot can connect, and the server says so in its log.
- **People and systems** use API keys in the `X-API-Key` header. A key has one or more scopes:
  `read` (watch), `dispatch` (create, change and cancel tasks, control robots) and `admin`
  (the WMS outbox). Each scope includes the ones before it.

  ```sh
  cartwright keys create --name wms --scopes dispatch --expires-in-days 90
  cartwright keys list
  cartwright keys revoke 3
  ```

  The key is printed once. The database keeps a SHA-256 hash and the first eight characters.
- `--dev` skips both checks and gives every request admin rights. Never use it on a network
  you share.
- `/healthz`, `/readyz` and `/metrics` need no key. Keep them off the public internet.
- The dashboard asks for a key and stores it in the browser. Browsers cannot set headers on a
  WebSocket, so its live feed sends the key as `?api_key=`; a reverse proxy may log that URL.

Errors always have the shape `{"error": {"code": "...", "message": "...", "details": null}}`.
Every response carries an `X-Request-ID`, which is also in the log lines for that request.

## The HTTP API

`/docs` serves the OpenAPI description. In short:

| Method and path | Scope | Purpose |
| --- | --- | --- |
| `GET /v1/map`, `/v1/map.svg` | read | The warehouse as JSON, or drawn. |
| `GET /v1/map/blocks` | read | The nodes that are closed for now, who closed them and until when. |
| `POST /v1/map/blocks` | dispatch | Close a node: `{"node": "x4y0", "ttl_s": 600}`. Without `ttl_s` it stays closed. |
| `DELETE /v1/map/blocks/{node}` | dispatch | Open a node again. |
| `GET /v1/robots`, `/v1/robots/{serial}` | read | Status, node, battery, current task, errors, and `stuck` while the robot has an order and is not getting anywhere. |
| `POST /v1/robots/{serial}/pause`, `/resume` | dispatch | Stop a robot where it is, or let it go on. |
| `POST /v1/robots/{serial}/quarantine`, `/release-quarantine` | dispatch | Take a robot out of service, or put it back. It keeps the order it has but is given no new work, not even a trip to a charger. A robot that reports `fleet.quarantine_after` fatal errors within `fleet.quarantine_window_s` is quarantined by itself. Releasing a robot that is not quarantined is a `409 not_quarantined`. |
| `POST /v1/robots/{serial}/cancel-order` | dispatch | Take the order away; its task is queued again. |
| `POST /v1/robots/{serial}/claim` | dispatch | Give a queued task to this robot (`fleet.dispatch: claim`). |
| `POST /v1/tasks` | dispatch | Create a `PICK_ASSIST` or `TRANSPORT` task. |
| `GET /v1/tasks?state=&limit=` | read | Tasks in the order they were created, oldest first, optionally of one state. `limit` is 50 by default and 200 at most; there is no paging yet. |
| `GET /v1/tasks/{id}` | read | One task, including the pick it waits at. |
| `PATCH /v1/tasks/{id}` | dispatch | Change the priority (0 to 9, higher first). |
| `POST /v1/tasks/{id}/cancel` | dispatch | Cancel a task that has not finished. |
| `POST /v1/tasks/{id}/confirm` | dispatch | The picker has loaded the items. Confirming twice is harmless. |
| `POST /v1/tasks/import?dropoff=&priority=` | dispatch | Create tasks from a CSV pick list. |
| `GET /v1/wms/outbox` | admin | Counts and the dead letters. |
| `POST /v1/wms/outbox/{id}/retry` | admin | Put a dead letter back in line. |
| `GET /v1/whoami` | read | The name and scopes of the key in use. |

Tasks are `QUEUED`, `ASSIGNED`, `IN_PROGRESS`, `DONE`, `FAILED` or `CANCELLED`.

```sh
curl -X POST http://127.0.0.1:8000/v1/tasks \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"kind": "PICK_ASSIST", "external_ref": "SO-1001", "priority": 5,
       "picks": [{"location": "x4y2", "sku": "SKU-17", "qty": 2}],
       "dropoff": "dock-1"}'
```

Locations are node names (`x4y2`) or station names (`dock-1`). `external_ref` is the WMS's order
id and makes the call idempotent: sending the same order again returns the existing task with
status 200 and an `Idempotent-Replayed: true` header, while the same id with different content is
a `409 external_ref_conflict`.

**Closing a node.** A box in an aisle or a wet floor is not on the map. `POST /v1/map/blocks`
closes the node for `ttl_s` seconds (at most seven days) or until it is opened. Robots stop in
front of it, routes and detours go around it, and a task whose stops can only be reached through
it stays queued until the node opens. A robot whose released route already runs through the node
cancels its order and gets a new one from where it stands. Closing a closed node only extends it:
the later end wins, and a node with no end keeps none. A robot that reports an `obstacle` error on a node closes
that node too, for `traffic.obstacle_ttl_s`. The map's own `blocked` cells cannot be closed this
way, and a node that does not exist is a `422 block_rejected`. The dashboard draws closed nodes
crossed in amber, lists them with who closed them and until when, and has a form to close a node
and a button to open one.

Live updates are on `/ws/events`: a `snapshot` of robots, task counts and closed nodes after
every tick, and an `event` for every change (`task_state_changed`, `task_priority_changed`,
`robot_state_changed`, `pick_requested`, `pick_confirmed`, `deadlock_detected`,
`deadlock_resolved`, `deadlock_unresolved`, `blockage_added`, `blockage_expired`,
`robot_stuck`, `robot_recovered`, `robot_quarantined`, `robot_released`).

## Warehouse system integration

**Pick lists.** `POST /v1/tasks/import?dropoff=dock-1` takes a CSV body with a header row and
the columns `order_id,priority,sku,qty,location` in any order. The rows of one order become one
task that visits the locations in the order they appear. `priority` may be blank. At most 5000
rows and 2 MB. A problem anywhere in the file refuses all of it and lists every problem with its
line number; an order the map cannot serve is reported under `rejected` and the rest are created.
Importing a file again changes nothing for orders that are already there.

**Webhooks.** With `wms.webhook_url` set, every state change of a task that has an
`external_ref` is posted as JSON:

```json
{"delivery_id": "6b0c...", "event": "task.state_changed", "occurred_at": "2026-12-07T09:30:12.000Z",
 "previous_state": "ASSIGNED",
 "task": {"external_ref": "SO-1001", "failure_reason": null, "id": "t-00017", "kind": "PICK_ASSIST",
          "priority": 5, "robot": "amr-3", "state": "IN_PROGRESS"}}
```

| Header | Value |
| --- | --- |
| `X-Cartwright-Signature` | `sha256=` and the hex HMAC-SHA256 of the raw body, keyed with `wms.secret`. |
| `X-Cartwright-Delivery` | The `delivery_id`. It is the same on every retry, so a receiver can drop repeats. |
| `X-Cartwright-Event` | `task.state_changed`. |

Verify the signature over the raw bytes before parsing the body:

```python
import hashlib
import hmac


def valid(body: bytes, secret: str, header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), header.encode())
```

Any 2xx answer counts as delivered. A timeout, a connection error, a 5xx, or a 408, 425 or 429
is retried after `base_delay_s`, twice that, and so on up to `max_delay_s`, with 25 percent
jitter, at most `max_retries` times. Any other answer, or the last failed retry, parks the
message as a dead letter. Delivery is at least once, and the oldest message of each task goes
first. Messages are written to the database together with the task change, so a restart does not
lose them. Delivered messages are deleted after seven days; dead letters are kept until retried.

## Monitoring

`/healthz` answers `200` while the process runs. `/readyz` answers `503` with a list of
`problems` when the database does not answer, the tick loop has not started or has stalled, or
the last tick raised an error.

`/metrics` is in the Prometheus text format:

| Metric | Type | Labels |
| --- | --- | --- |
| `cartwright_tasks` | gauge | `state` |
| `cartwright_task_transitions_total` | counter | `state` |
| `cartwright_robots` | gauge | `status` |
| `cartwright_robot_battery_ratio` | gauge | `serial` |
| `cartwright_robot_links` | gauge | |
| `cartwright_robots_stuck` | gauge | `level` |
| `cartwright_robot_stuck_total` | counter | `level`, `reason` |
| `cartwright_dashboard_clients` | gauge | |
| `cartwright_deadlocks_total` | counter | `outcome` |
| `cartwright_picks_requested_total`, `cartwright_picks_confirmed_total` | counter | |
| `cartwright_ticks_total` | counter | |
| `cartwright_rejected_messages_total` | counter | |
| `cartwright_undelivered_messages_total` | counter | |
| `cartwright_event_handler_errors_total` | counter | |
| `cartwright_webhook_attempts_total` | counter | `outcome` |
| `cartwright_webhook_queue` | gauge | `state` |
| `cartwright_http_requests_total` | counter | `method`, `route`, `status` |
| `cartwright_build_info` | gauge | `version` |

Logs go to stderr, one JSON object per line with `ts`, `level`, `logger`, `msg` and, where known,
`request_id`, `robot` and `task`. `log.format: text` gives a readable line instead.

A robot's `status` is `offline`, `error`, `quarantined`, `working`, `charging` or `idle`. For
`cartwright_deadlocks_total`, `outcome` is `detected` (a cycle of robots waiting on each other),
`resolved` (a robot stepped aside) or `unresolved` (no robot could step aside when the cycle was
first seen). An unresolved cycle often clears by itself once other robots move, so look for it
rising steadily, not for single increments.

Useful to alert on: `cartwright_webhook_queue{state="dead"} > 0`, `cartwright_robots{status="offline"}`
staying above zero, `cartwright_robots_stuck{level="critical"} > 0`, a steady rise of `cartwright_deadlocks_total{outcome="unresolved"}`, and
`/readyz`.

## Data

Everything is in one SQLite file (`store.path`) in WAL mode. The schema version is kept in
`PRAGMA user_version` and migrations run on start; a database from a newer release is refused.
Back up before an upgrade, with the server stopped or with:

```sh
sqlite3 cartwright.db ".backup cartwright-backup.db"
```

When the process starts it loads the tasks from the file. Tasks that were assigned or under way
return to the queue and automatic charge and park trips are dropped. Closed nodes are saved when
they change and closed again on start, with the end time they had; one whose time ran out in the
meantime opens on the first tick. Tasks and events are kept for good; there is no purge command
yet.

## Benchmarks

`cartwright bench` runs a seeded workload with simulated robots through the same code the server
uses, one tick at a time, and prints a JSON result: ticks until the last task finished, tasks
completed and failed, mean wait until assignment and 95th percentile task time in ticks, deadlocks
detected and resolved, deadlocks still standing when the run ended, and robot utilization (the
share of robot-ticks spent on a task).

```sh
cartwright bench --strategy all --robots 6 --tasks 60 --seed 1
```

It exits with status 1 when tasks are left over after `--max-ticks`. The result is the same for
the same arguments and the same release.

## Limits

- One instance per database. There is no clustering or failover.
- Every robot is treated as having one tote, 25 kg of payload and the class `amr`. Different
  capabilities can be declared only when the manager is embedded in Python
  (`FleetManager.register_robot`); there is no setting for them yet.
- Robots connect over WebSocket with a shared token. MQTT is not available.
- The robots in every run so far were simulated.
