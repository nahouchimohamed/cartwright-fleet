# Robot protocol

Robots speak a subset of [VDA 5050](https://www.vda.de/en/topics/automotive-industry/vda-5050)
v2.1 (`version` `"2.1.0"`). The messages are the standard JSON documents; the transport is a
WebSocket instead of MQTT.

## Transport

A robot opens `ws://<host>/ws/robots/<serial>?token=<robot token>`. The token is the value of
`CARTWRIGHT_ROBOT_TOKEN`; `serve --dev` accepts every robot. A second link for the same serial
replaces the first. When the socket closes, the robot is offline from that moment, without
waiting for the heartbeat timeout.

Every WebSocket message is one JSON object:

```json
{"topic": "state", "payload": { "...": "..." }}
```

| Topic | Direction | Notes |
| --- | --- | --- |
| `order` | manager → robot | A new order, or an update of the current one. |
| `instantActions` | manager → robot | One or more instant actions. |
| `state` | robot → manager | The robot's report. The manager relies on regular states to see that it is alive. |
| `connection` | robot → manager | `ONLINE`, `OFFLINE` or `CONNECTIONBROKEN`. |

A robot may send `{"topic": "ping"}` and gets `{"topic": "pong", "payload": {}}` back. A ping does
not count as a sign of life: the manager marks a robot lost when no `state` or `connection`
message arrived for `fleet.heartbeat_timeout_s`. A message that is not an envelope, or whose topic is
neither `state` nor `connection`, is answered with `{"topic": "error", "payload": {"message": ...}}`.

Messages that fail to parse, name another serial, or are older than the last state are counted
(`cartwright_rejected_messages_total`) and dropped. NaN and infinity are not accepted in JSON.

Headers follow the standard: `headerId` counts per topic, `timestamp` is ISO 8601 in UTC, and
`manufacturer` is `cartwright` for messages the manager sends.

## Orders

A route is sent as nodes and edges. Sequence ids run across both (nodes are `2 * index`, edges
`2 * index + 1`). The first `traffic.lookahead` nodes that the robot may drive are `released`
(the base); the rest of the route is the horizon. As the robot moves and locks are granted, the
manager sends an update with the same `orderId`, a higher `orderUpdateId`, and a first node that
equals the last released node of the previous message.

Every `state` names the `orderId` and `orderUpdateId` the robot holds. When the robot still holds
an older update `fleet.order_resend_s` after one was sent, the manager takes the message for lost.
It builds a new update with the next free `orderUpdateId` on the update the robot holds, so the
update starts at the base the robot knows and may release several nodes at once. A robot that
holds another order gets the first message again, followed by that update.

Orders are validated before they are sent, and the same checks are available for robots to
test against:

- the number of edges is the number of nodes minus one, and each edge joins its neighbours;
- sequence ids are consecutive;
- a released edge has released nodes at both ends, and nothing is released after an unreleased
  element;
- action ids are unique within an order;
- a new order starts at sequence id 0 with `orderUpdateId` 0 and a released first node;
- an update has a higher `orderUpdateId`, starts at the end of the released base with the same
  sequence id, releases its first node, and does not change the actions of that node.

Node actions:

| Action | Blocking | Parameters | Meaning |
| --- | --- | --- | --- |
| `pick` | `HARD` | `sku`, `qty` | Stop and wait for a picker to load the items. |
| `load` | `HARD` | `sku`, `qty` | Load at this node. |
| `unload` | `HARD` | `sku`, `qty` | Unload at the dock. |

## Instant actions

| Action | Sent when |
| --- | --- |
| `startPause`, `stopPause` | `POST /v1/robots/{serial}/pause` and `/resume`. |
| `cancelOrder` | A task is cancelled, or `POST /v1/robots/{serial}/cancel-order`. |
| `startCharging`, `stopCharging` | A robot is on a charger and has to charge, or is charged. |
| `confirmPick` (custom) | `POST /v1/tasks/{id}/confirm`, which the dashboard uses too. |
| `stateRequest` | Not sent. The simulated robot answers it. |

Robots report the outcome of each action in `actionStates`; after a `FAILED` `startCharging`
the manager waits 30 seconds before it asks that robot again.

## What the manager reads from `state`

| Field | Used for |
| --- | --- |
| `lastNodeId`, `lastNodeSequenceId` | Where the robot is, and which stops of the order it has reached. |
| `driving` | Reported to API clients. |
| `batteryState.batteryCharge`, `.charging` | Charging decisions and the battery rule of the allocator. |
| `operatingMode` | Only `AUTOMATIC` robots get work. |
| `errors` | A `FATAL` error takes the robot out of allocation; errors are shown through the API. An error of type `obstacle` with a `nodeId` reference closes that node for `traffic.obstacle_ttl_s` seconds, for every robot. |
| `nodeStates`, `edgeStates`, `actionStates` | A robot is done with its order when none of them is left open. |
| `headerId`, `timestamp` | Older or duplicate states are ignored. |

## Coverage

| VDA 5050 element | Status |
| --- | --- |
| Topics `order`, `instantActions`, `state`, `connection` | Implemented over WebSocket. |
| Topics `visualization`, `factsheet` | Not implemented. |
| MQTT transport, QoS and last will | Not implemented; the WebSocket close plays the role of the last will. |
| Order, order update, base and horizon | Implemented. |
| Node and edge actions | `pick`, `load`, `unload` on nodes. Edge actions are parsed and ignored. |
| Instant actions | `startPause`, `stopPause`, `cancelOrder`, `startCharging`, `stopCharging`, plus `confirmPick`. |
| `agvPosition`, `safetyState`, `paused`, `newBaseRequest`, `zoneSetId` | Parsed and ignored. |
| Node positions | Sent in metres, with `mapId` set to the warehouse name and an `allowedDeviationXY` of 0.3. |
| Trajectories (NURBS), edge `maxSpeed`, `maxHeight`, loads | Not used. `maxSpeed` is modelled and never set. |

The models ignore unknown fields, so a robot may send more than the manager reads.
