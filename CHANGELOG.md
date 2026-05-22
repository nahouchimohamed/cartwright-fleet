# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[semantic versioning](https://semver.org/).

## [0.1.0] - 2026-12-07

First release.

### Added

- Warehouse maps in YAML with an ASCII grid, named stations (charger, standby, dock, pick bay)
  and one-way lanes; `cartwright map-check` validates a map and draws it as SVG. The `demo-dc` and
  `corridor` maps are bundled.
- A\* routing, multi-stop routes and cached distance fields.
- VDA 5050 v2.1 subset over WebSocket: `order`, `instantActions`, `state` and `connection`, with
  validation of orders and updates, node actions `pick`, `load` and `unload`, and the instant
  actions `startPause`, `stopPause`, `cancelOrder`, `startCharging`, `stopCharging` and
  `confirmPick`.
- Node-lock traffic control with a released base and a horizon, a wait-for graph, deadlock
  detection and side-steps, and routes around robots that stay put.
- Task allocation with `hungarian`, `greedy` and `auction` strategies, a battery rule and robot
  capabilities.
- Charging, parking and making room for other robots.
- Pick assist: robots wait at a pick for a picker's confirmation.
- Task persistence in SQLite with versioned migrations; unfinished tasks return to the queue after
  a restart.
- HTTP API for tasks, CSV pick-list import, robots, the map and API keys with `read`, `dispatch`
  and `admin` scopes; one error shape for every failure.
- Webhooks to the WMS: HMAC-signed, at least once, ordered per task, retried with exponential
  backoff and jitter, with dead letters and a transactional outbox.
- Live dashboard at `/ui` with the map, robots, events and a task table with confirm and cancel.
- Prometheus metrics, structured JSON logs, `/healthz` and `/readyz`.
- Simulated robots and pickers: `cartwright sim` to watch a fleet, `cartwright bench` to measure
  one.
- Dockerfile, compose file and a CI workflow.

### Known limitations

- Simulated robots only; not tested on hardware and not safety-certified.
- A subset of VDA 5050 v2.1 over WebSocket; there is no MQTT transport.
- With more than about eight robots on `demo-dc` the traffic around the docks can still gridlock.
- One instance per database.
