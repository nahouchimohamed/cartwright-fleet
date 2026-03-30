"""WebSocket endpoints.

``/ws/robots/{serial}`` is the link a robot keeps to the manager. Both directions carry the
envelope ``{"topic": ..., "payload": ...}``: robots send ``state`` and ``connection``, the
manager sends ``order`` and ``instantActions``. A robot may send ``{"topic": "ping"}`` and gets
``pong`` back. ``/ws/events`` pushes every fleet event and a snapshot after each tick.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from cartwright.api.auth import authenticate
from cartwright.api.errors import ApiError
from cartwright.api.links import close_quietly, send_json
from cartwright.api.service import Service
from cartwright.logging import get_logger

log = get_logger("api")

router = APIRouter(tags=["websocket"])

ROBOT_TOPICS = frozenset({"state", "connection"})
POLICY_VIOLATION = 1008


def _error(message: str) -> dict[str, Any]:
    return {"topic": "error", "payload": {"message": message}}


def answer_robot(service: Service, serial: str, data: Any) -> dict[str, Any] | None:
    """Handle one message from a robot. Returns the reply to send back, if any."""
    if not isinstance(data, dict):
        return _error("a message must be a JSON object")
    topic = data.get("topic")
    if topic == "ping":
        return {"topic": "pong", "payload": {}}
    payload = data.get("payload")
    if topic not in ROBOT_TOPICS or not isinstance(payload, dict):
        return _error("send a state or connection message as {topic, payload}")
    service.manager.on_message(serial, topic, payload, service.clock())
    return None


@router.websocket("/ws/robots/{serial}")
async def robot_link(ws: WebSocket, serial: str) -> None:
    service: Service = ws.app.state.service
    if not service.accepts_robot(ws.query_params.get("token")):
        log.warning("robot link refused for %s: invalid token", serial)
        await ws.close(code=POLICY_VIOLATION, reason="invalid robot token")
        return
    await ws.accept()
    previous = service.links.attach(serial, ws)
    if previous is not None:
        await close_quietly(previous, 1000, "replaced by a newer connection")
    service.manager.link_state(serial, online=True, now_s=service.clock())
    log.info("robot %s connected", serial)
    try:
        while True:
            try:
                data = await ws.receive_json()
            except (ValueError, KeyError):
                await send_json(ws, _error("a message must be JSON text"))
                continue
            reply = answer_robot(service, serial, data)
            if reply is not None:
                await send_json(ws, reply)
    except WebSocketDisconnect:
        pass
    finally:
        if service.links.detach(serial, ws):
            service.manager.link_state(serial, online=False, now_s=service.clock())
            log.info("robot %s disconnected", serial)


@router.websocket("/ws/events")
async def event_feed(ws: WebSocket) -> None:
    service: Service = ws.app.state.service
    presented = ws.headers.get("x-api-key") or ws.query_params.get("api_key")
    try:
        key = authenticate(service, presented)
        if not key.allows("read"):
            raise ApiError(403, "forbidden", "this key cannot read")
    except ApiError:
        await ws.close(code=POLICY_VIOLATION, reason="a valid API key is needed")
        return
    await ws.accept()
    await service.feed.join(ws, service.snapshot())
    try:
        while True:
            try:
                data = await ws.receive_json()
            except (ValueError, KeyError):
                continue
            if isinstance(data, dict) and "ping" in (data.get("type"), data.get("topic")):
                await send_json(ws, {"type": "pong", "topic": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        service.feed.leave(ws)
