# Architecture

Cartwright is one process. A synchronous core decides what every robot does, and a thin
asynchronous shell connects it to robots, a warehouse system (WMS) and people.

```
  WMS ── HTTP ──▶  API (FastAPI) ──▶  FleetManager  ◀── WebSocket ──  robots
   ▲                  │   ▲                │                          (VDA 5050 subset)
   │                  │   └── EventFeed ◀──┤ events
   │                  ▼                    ▼
   └── webhooks ◀── outbox ◀──────────  SQLite store
```

![The demo-dc sample map](demo-dc.svg)

`maps/demo-dc.yaml` is 26 by 14 cells. Eighteen shelf blocks of 3 by 3 cells stand in three bands
with cross aisles between them. The depot along the bottom holds four chargers, six standby cells
and two docks. The two right-hand columns form a one-way loop (column 24 runs south, column 25
north); the four pick bays sit on the north-bound lane.

## Layers

| Package | What it does |
| --- | --- |
| `map` | YAML maps with an ASCII grid, named stations and one-way rules; SVG rendering. |
| `routing` | A\* routes, multi-stop routes, and BFS distance fields with an LRU cache. |
| `protocol` | VDA 5050 v2.1 message models, the WebSocket envelope codec and order validation. |
| `traffic` | Node locks, the wait-for graph and deadlock resolution. |
| `allocation` | The cost of a robot–task pair and three strategies that match them. |
| `tasks` | Tasks, stops and the validated lifecycle. |
| `fleet` | The manager: robot registry, order building, dispatch and the idle policy. |
| `store` | SQLite persistence with versioned migrations. |
| `wms` | Webhook delivery from a transactional outbox, and CSV pick-list import. |
| `api` | HTTP and WebSocket endpoints, API keys, the tick loop. |
| `sim` | Simulated robots, a lock-step driver, workloads and the `bench` runner. |
| `web` | The dashboard: plain HTML, CSS and JavaScript served at `/ui`. |

Dependencies point downwards. The core (`map` to `fleet`) imports nothing from `api`, `store`
or `wms`; the store and the webhook dispatcher subscribe to the manager's event bus.

Shared modules at the top level: `events` (the bus and the typed events), `config` (layered
settings), `metrics` (a small Prometheus registry), `logging` (structured logs with robot and task
context), `server` (assembles a service from settings) and `cli`.

## Time and determinism

`FleetManager` never reads a clock, sleeps or draws a random number. The caller passes `now_s`
to `tick(now_s)` and gets back the messages to send. Simulated robots use a seeded generator.
A scenario therefore runs the same way every time, and the tests step the manager and the
simulated robots in lock-step instead of waiting.

## One tick

1. Robots that stopped reporting are marked lost.
2. Reported positions move the traffic controller forward; finished stops complete tasks and
   picks that robots wait on are raised as events.
3. The idle policy runs: robots below `battery.low` (or without enough charge for the work
   that is queued) are sent to a charger, charged robots are stopped at `battery.resume`.
4. The allocator matches idle robots with queued tasks.
5. Idle robots are parked on free standby cells, and an idle robot that another robot has been
   waiting behind is moved off the node.
6. The traffic controller releases the next nodes of every route.
7. Every robot whose released base grew gets an order or an order update.

## Traffic control

Control is lock based, in the way the VDA 5050 base and horizon work.

- A robot always holds the lock on its current node.
- Each tick, in the order *higher priority, longer wait, serial*, a robot locks up to
  `traffic.lookahead` nodes of its route and stops at the first node another robot holds.
  The locked prefix is the released **base** and is what the robot may drive; the rest is the
  **horizon**.
- A node is unlocked when the robot has driven past it.
- Robots that wait on each other form a cycle in the wait-for graph. The lowest-priority robot
  of the cycle that has room steps into a free node that is on nobody's route and no station
  (`traffic.side_step_depth` limits the search), and returns to its route once the robot it made
  room for has passed. When no robot of a cycle can step aside, `DeadlockUnresolved` is
  published and counted.
- A robot that waits behind one that stands still for good (parked, charging) looks for a route
  around it after `traffic.replan_after` ticks.

## Allocation

Idle robots are matched with the first `fleet.allocation_window` queued tasks (highest priority,
then oldest).

```
cost = route length (robot → first stop → every later stop) + 3 × (9 − priority)
```

A pair is infeasible, and costs 1e6, when the robot is not in `AUTOMATIC` mode, reports a fatal
error, does not meet the task's requirements (totes, payload, robot class), cannot reach a stop,
or has a battery below `battery.min_task + route length × battery.drain_per_node`.

| Strategy | Behaviour |
| --- | --- |
| `hungarian` | Minimum total cost over all pairs (`scipy.optimize.linear_sum_assignment`). The default. |
| `greedy` | Tasks in priority order, each to the nearest feasible robot that is free. |
| `auction` | Bertsekas auction algorithm on the same cost matrix. |

## Robots without a task

Charging, parking and making room are ordinary tasks flagged `auto`, so traffic control and the
event stream treat them like any other work.

- **Charging.** A robot below `battery.low` goes to the nearest free charger. A robot between
  `battery.low` and what queued work needs also charges, up to 98 percent, otherwise long pick
  lists would never fit its battery. Charging otherwise stops at `battery.resume`.
- **Parking.** Idle robots go to the nearest free standby cell.
- **Making room.** An idle robot that another robot has waited behind for three ticks moves to
  the nearest free node that is on no route and is not a station. This matters when no standby
  cell is free and an idle robot is left standing on a dock.

## Persistence

SQLite through the standard library. `PRAGMA user_version` tracks the schema; a migration runs in
its own transaction together with the version bump, and a database written by a newer release
is refused.

| Table | Contents |
| --- | --- |
| `tasks` | One row per task, with the full task as JSON and the WMS order id as a unique key. |
| `events` | The event log. |
| `api_keys` | SHA-256 of each key, an 8-character prefix, scopes, expiry and revocation. |
| `outbox` | Webhook deliveries: attempts, next attempt, delivered or dead. |
| `meta` | Small key-value settings. |

Tasks and their outbox rows are written in one transaction. When the process starts, tasks that
were not finished return to `QUEUED` and automatic charge and park trips are cancelled; the old
orders went away with the old process. Robots report their own state and are picked up again as
they reconnect.

## Delivery to the WMS

Every state change of a task that came from the WMS (it has an order id) adds a row to the outbox
in the same transaction as the task. The first `QUEUED` is not sent, because the answer to the
create call already told the WMS, and neither are the charge and park trips the manager makes for
itself.

A worker sends the oldest row of every task, so the events of one task arrive in order while
different tasks do not wait for each other. Each delivery carries an HMAC signature and a delivery
id that stays the same across retries, so delivery is at least once. After the configured number of
retries, with exponential backoff and jitter, a message is parked as dead, and a dead letter does
not hold back later events of its task. `POST /v1/wms/outbox/{id}/retry` (the `id` of a dead
letter) puts it back. See [operations](operations.md) for the headers and settings.

## HTTP and WebSocket

- Robots open `/ws/robots/{serial}` with a token and exchange the four VDA 5050 topics in a
  small envelope. The first state a robot sends makes it known to the manager.
- Dashboards and tools open `/ws/events` and receive a snapshot of the fleet after every tick,
  plus every event.
- Everything else is plain HTTP under `/v1`. API keys carry the scopes `read`, `dispatch` and
  `admin`, and every error has the shape `{"error": {"code", "message", "details"}}`.

The tick loop runs on the same event loop as the endpoints, so a request never sees a
half-finished tick.

## Simulation

`SimRobot` speaks the same protocol as a real robot: it follows the released base of its order,
reports `lastNodeId` and battery, runs node actions and honours instant actions. `SimFleet` steps
a manager and its robots together. `cartwright sim` starts a server with a simulated fleet and a
simulated picker, and `cartwright bench` plays a seeded workload through the same code and prints
the measurements.

## Limits

- One process and one SQLite file. There is no clustering.
- Robots connect over WebSocket. MQTT is not implemented, and neither are VDA 5050's `visualization`
  topic, zones, factsheet or the full set of instant actions.
- Locks keep robots from colliding; they do not make a dense fleet deadlock-free. On the demo map
  the traffic around the docks can still gridlock with more than about eight robots.
- It has been exercised with simulated robots only.
