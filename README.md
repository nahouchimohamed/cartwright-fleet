# Cartwright

[![ci](https://github.com/nahouchimohamed/cartwright-fleet/actions/workflows/ci.yml/badge.svg)](https://github.com/nahouchimohamed/cartwright-fleet/actions/workflows/ci.yml)

Fleet manager for pick-assist warehouse robots. It takes orders from a warehouse management system
(WMS), decides which robot does what, keeps the robots out of each other's way, and tells the WMS
how it went. Robots connect over WebSocket and speak a subset of VDA 5050 v2.1.

![The demo-dc sample map](docs/demo-dc.svg)

## What it does

- **Task intake** over HTTP, one task at a time or as a CSV pick list. The WMS order id makes
  every call idempotent.
- **Allocation** of queued tasks to idle robots with the Hungarian method, a greedy rule or an
  auction, taking battery, payload and robot class into account.
- **Traffic control** with node locks, a released base and a horizon as in VDA 5050, deadlock
  detection and side-steps.
- **Charging and parking**: low robots go to a charger, idle robots to a standby cell.
- **Pick assist**: a robot stops at a pick and waits until a picker confirms, from the dashboard
  or the API.
- **A live dashboard** with the map, the robots and a task table, at `/ui`.
- **Signed webhooks** to the WMS with retries, ordering per task and dead letters, written to a
  transactional outbox.
- **Operations**: API keys with scopes, SQLite storage with migrations, Prometheus metrics at
  `/metrics`, JSON logs, `/healthz` and `/readyz`.
- **A simulator and a benchmark** that run the same code as the server.

## Try it

```sh
pip install .
cartwright sim --robots 6
```

Open <http://127.0.0.1:8000/ui/> to watch six simulated robots work through a backlog on the
sample map. With Docker:

```sh
export CARTWRIGHT_ROBOT_TOKEN="$(openssl rand -hex 24)"
docker compose up --build -d
docker compose run --rm cartwright keys create --name wms --scopes dispatch
```

Create a task:

```sh
curl -X POST http://127.0.0.1:8000/v1/tasks \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"kind": "PICK_ASSIST", "external_ref": "SO-1001",
       "picks": [{"location": "x4y2", "sku": "SKU-17", "qty": 2}], "dropoff": "dock-1"}'
```

## Benchmark

Twelve simulated robots clear 300 pick-assist tasks on the `demo-dc` map, all released at once.
One tick is one second of simulated time.

```sh
cartwright bench --strategy all --robots 12 --tasks 300 --seed 1
```

| Strategy | Ticks | Mean wait | p95 task | Deadlocks detected / resolved / standing | Utilization |
| --- | --- | --- | --- | --- | --- |
| hungarian | 3466 | 1335.6 | 2990 | 0 / 0 / 0 | 81.1% |
| greedy | 3321 | 1514.6 | 3114 | 1 / 1 / 0 | 84.3% |
| auction | 3334 | 1339.3 | 3008 | 0 / 0 / 0 | 83.8% |

The run is deterministic: the same arguments give the same numbers. Mean wait is the time from
submission until a robot is assigned, p95 task is the time until the task is done. This is one
seed on one map, with simulated robots.

## Documentation

- [Architecture](docs/architecture.md): modules, the tick, traffic control, allocation, storage.
- [Robot protocol](docs/protocol.md): what is implemented of VDA 5050 and what is not.
- [Configuration and operations](docs/operations.md): settings, API keys, the HTTP API, webhooks,
  metrics, backups.

## Development

```sh
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest
```

Python 3.11 or newer.

## Status and limits

- Everything so far has been exercised with simulated robots. It has not been tested on hardware
  and is not safety-certified. It must not be the only thing keeping robots apart from people.
- Only a subset of VDA 5050 v2.1 is implemented, over WebSocket. MQTT is not implemented.
- Locks keep robots from colliding, but they do not guarantee that a dense fleet never gridlocks.
  The demo map parks twelve robots (four chargers, six standby cells, two docks). Robots beyond
  that wait in the lanes, and runs with more robots than parking can stall: with seed 1, 14 and
  20 robots did on the demo map. A bigger fleet needs a map with more parking.
- One instance per database; there is no clustering.

## License

MIT
