"""Application factory."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from cartwright import __version__
from cartwright.api import auth, maps, robots, tasks, wms, ws
from cartwright.api.errors import install_error_handlers
from cartwright.api.service import Service, ServiceDep
from cartwright.fleet import FleetManager
from cartwright.logging import get_logger, log_context
from cartwright.metrics import CONTENT_TYPE
from cartwright.store import SqliteStore
from cartwright.wms import WebhookDispatcher

log = get_logger("api")

REQUEST_ID_HEADER = "X-Request-ID"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
UI_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self' ws: wss:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


class UiFiles(StaticFiles):
    """The dashboard's static files, sent with headers that keep the page to its own scripts."""

    async def get_response(self, path: str, scope: Any) -> Response:
        response = await super().get_response(path, scope)
        response.headers.update(UI_SECURITY_HEADERS)
        return response


def create_app(
    manager: FleetManager,
    *,
    store: SqliteStore | None = None,
    dev: bool = False,
    tick_loop: bool = True,
    clock: Callable[[], float] = time.time,
    robot_token: str | None = None,
    webhooks: WebhookDispatcher | None = None,
) -> FastAPI:
    """Build the API around ``manager``.

    With ``tick_loop`` the app ticks the manager at ``fleet.tick_s`` while it runs, and sends
    the ``webhooks`` queue. Tests and simulations turn that off and call :meth:`Service.step`
    and :meth:`WebhookDispatcher.run_once` themselves.
    """
    service = Service(
        manager, store=store, clock=clock, dev=dev, robot_token=robot_token, webhooks=webhooks
    )
    service.expects_ticks = tick_loop
    if store is not None:
        service.keys = auth.KeyBook(store)
    if dev:
        log.warning("authentication is disabled: every request is treated as an admin")
    elif store is None:
        log.warning("there is no store to check API keys against: every request will be refused")
    if not dev and not robot_token:
        log.warning("no robot token is set: robots cannot open links")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runners = []
        if tick_loop:
            runners.append(asyncio.create_task(service.run()))
            if webhooks is not None:
                runners.append(asyncio.create_task(webhooks.run()))
        try:
            yield
        finally:
            for runner in runners:
                runner.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await runner
            if webhooks is not None:
                await webhooks.sender.aclose()

    app = FastAPI(title="Cartwright", version=__version__, lifespan=lifespan)
    app.state.service = service
    install_error_handlers(app)

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex[:12]
        with log_context(request_id=request_id):
            response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        route = request.scope.get("route")
        service.metrics.http_requests.inc(
            method=request.method,
            route=getattr(route, "path", "unmatched"),
            status=str(response.status_code),
        )
        return response

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/readyz", tags=["health"])
    async def readyz(service: ServiceDep) -> JSONResponse:
        problems = service.problems()
        body: dict[str, Any] = {
            "status": "not_ready" if problems else "ready",
            "ticks": service.manager.ticks,
            "robots": len(service.manager.registry),
        }
        if problems:
            body["problems"] = problems
        return JSONResponse(body, status_code=503 if problems else 200)

    @app.get("/metrics", include_in_schema=False)
    async def metrics(service: ServiceDep) -> Response:
        return Response(service.metrics.registry.render(), media_type=CONTENT_TYPE)

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/ui/")

    app.include_router(auth.router)
    app.include_router(maps.router)
    app.include_router(robots.router)
    app.include_router(tasks.router)
    app.include_router(wms.router)
    app.include_router(ws.router)
    app.mount("/ui", UiFiles(directory=WEB_DIR, html=True), name="ui")
    return app
