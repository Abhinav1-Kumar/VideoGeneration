"""Builds the FastAPI app: auth + core REST API + background worker + web plugins.

Plugins are loaded by dotted path from `settings.web_plugins` ("module:attribute"), so the host never
imports a plugin statically. A plugin is any object with `name` and `setup(host: WebHost)`.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Protocol

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from vidgen.app import Core, InvalidState, NotFound, PermissionDenied, ValidationFailed, build_core
from vidgen.config import Settings

from . import api, auth

log = logging.getLogger(__name__)

BackgroundTask = Callable[[asyncio.Event], Awaitable[None]]


class WebPlugin(Protocol):
    name: str

    def setup(self, host: WebHost) -> None: ...


class WebHost:
    """What a plugin gets: the app to mount routes on, the core, auth, and background tasks."""

    current_user = staticmethod(auth.current_user)

    def __init__(self, app: FastAPI, core: Core):
        self.app = app
        self.core = core
        self.background: list[BackgroundTask] = []
        self.plugins: dict[str, WebPlugin] = {}

    def add_background_task(self, task: BackgroundTask) -> None:
        self.background.append(task)


def load_plugin(path: str) -> WebPlugin:
    module_name, _, attr = path.partition(":")
    return getattr(importlib.import_module(module_name), attr or "plugin")


def create_app(settings: Settings | None = None, core: Core | None = None, *, run_background: bool = True) -> FastAPI:
    settings = settings or (core.settings if core else Settings())
    core = core or build_core(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = asyncio.Event()
        tasks = []
        if run_background:
            tasks.append(asyncio.create_task(core.run_forever(stop)))
            tasks += [asyncio.create_task(t(stop)) for t in host.background]
        yield
        stop.set()
        for t in tasks:
            try:
                await asyncio.wait_for(t, timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                t.cancel()

    app = FastAPI(title="vidgen", lifespan=lifespan)
    app.state.core = core
    app.add_middleware(SessionMiddleware, secret_key=settings.session_secret, same_site="lax",
                       https_only=False, max_age=14 * 24 * 3600)

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        """INFO: method, path, status, time. DEBUG: the JSON request body (size-capped)."""
        started = time.monotonic()
        body = ""
        if log.isEnabledFor(logging.DEBUG) and request.method in ("POST", "PUT", "PATCH"):
            raw = await request.body()
            body = _body_text(raw, request.headers.get("content-type", ""))
        response = await call_next(request)
        user = request.session.get(auth.SESSION_KEY) if "session" in request.scope else None
        log.info("HTTP %s %s → %d (%d ms) user=%s", request.method, request.url.path, response.status_code,
                 int((time.monotonic() - started) * 1000), user)
        if body:
            log.debug("HTTP %s %s body\n%s", request.method, request.url.path, body)
        return response

    for exc_type, status in ((NotFound, 404), (PermissionDenied, 403), (InvalidState, 409), (ValidationFailed, 422)):
        app.add_exception_handler(exc_type, _handler(status))

    @app.exception_handler(RequestValidationError)
    async def log_invalid_request(request: Request, exc: RequestValidationError):
        log.warning("HTTP %s %s rejected (422): %s", request.method, request.url.path, exc.errors())
        return await request_validation_exception_handler(request, exc)

    app.include_router(auth.router())
    app.include_router(api.router())

    host = WebHost(app, core)
    app.state.host = host
    for path in settings.web_plugins:
        plugin = load_plugin(path)
        plugin.setup(host)
        host.plugins[plugin.name] = plugin
        log.info("loaded web plugin %s", plugin.name)
    return app


def _body_text(raw: bytes, content_type: str, limit: int = 20_000) -> str:
    if not raw:
        return ""
    if "json" not in content_type:
        return f"<{content_type or 'unknown'} body, {len(raw):,} bytes>"
    try:
        text = json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
    except ValueError:
        text = raw.decode("utf-8", "replace")
    return text if len(text) <= limit else f"{text[:limit]}… ({len(text):,} chars)"


def _handler(status: int):
    async def handle(request: Request, exc: Exception) -> JSONResponse:
        log.warning("HTTP %s %s → %d %s: %s", request.method, request.url.path, status, type(exc).__name__, exc)
        return JSONResponse({"detail": str(exc), "error": type(exc).__name__}, status_code=status)
    return handle
