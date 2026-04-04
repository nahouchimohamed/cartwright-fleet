"""Webhook delivery to the WMS: what is waiting, and the messages that gave up."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from cartwright.api.auth import ADMIN
from cartwright.api.errors import ApiError
from cartwright.api.service import Service, ServiceDep
from cartwright.wms import Delivery, WebhookDispatcher

router = APIRouter(prefix="/v1/wms", tags=["wms"])


class DeliveryOut(BaseModel):
    id: int
    delivery_id: str
    task_id: str
    event: str
    attempts: int
    last_error: str | None
    created_at: float
    dead_at: float | None


class OutboxOut(BaseModel):
    pending: int
    """Messages that have not gone through yet, including those waiting for a retry."""
    dead: int
    """Messages that used up their retries."""
    dead_letters: list[DeliveryOut]


def delivery_view(delivery: Delivery) -> DeliveryOut:
    return DeliveryOut(
        id=delivery.id,
        delivery_id=delivery.delivery_id,
        task_id=delivery.task_id,
        event=delivery.event,
        attempts=delivery.attempts,
        last_error=delivery.last_error,
        created_at=delivery.created_at,
        dead_at=delivery.dead_at,
    )


def _webhooks(service: Service) -> WebhookDispatcher:
    if service.webhooks is None:
        raise ApiError(404, "wms_not_configured", "no WMS webhook is configured")
    return service.webhooks


@router.get("/outbox", response_model=OutboxOut, dependencies=[ADMIN])
async def outbox(service: ServiceDep) -> OutboxOut:
    queue = _webhooks(service).queue
    counts = queue.counts()
    return OutboxOut(
        pending=counts["pending"],
        dead=counts["dead"],
        dead_letters=[delivery_view(d) for d in queue.dead()],
    )


@router.post("/outbox/{delivery_id}/retry", response_model=DeliveryOut, dependencies=[ADMIN])
async def retry(delivery_id: int, service: ServiceDep) -> DeliveryOut:
    """Give a dead letter another round of attempts, for example after the WMS was fixed."""
    revived = _webhooks(service).queue.retry(delivery_id)
    if revived is None:
        raise ApiError(404, "dead_letter_not_found", f"there is no dead letter {delivery_id}")
    return delivery_view(revived)
