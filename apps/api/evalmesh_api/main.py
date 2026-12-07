"""FastAPI application factory."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from evalmesh_api.config import Settings, get_settings
from evalmesh_api.db import Database
from evalmesh_api.errors import install_error_handlers
from evalmesh_api.routers import health, projects, stacks, validations, wizard
from evalmesh_api.routers import registry as registry_routes
from evalmesh_core import __version__
from evalmesh_core.registry.loader import Registry, load_builtin_registry

log = logging.getLogger("evalmesh.api")


def create_app(settings: Settings | None = None, registry: Registry | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = FastAPI(title="Iakare Forge API", version=__version__, openapi_url="/api/v1/openapi.json", docs_url="/api/docs", redoc_url=None)
    app.state.settings = settings
    app.state.db = Database(settings.database_url)
    app.state.registry = registry or load_builtin_registry()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "If-Match", "X-Request-ID"],
        expose_headers=["ETag", "X-Request-ID", "Content-Disposition"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        incoming = request.headers.get("x-request-id", "")
        cid = incoming if 0 < len(incoming) <= 64 and incoming.replace("-", "").isalnum() else str(uuid.uuid4())
        request.state.correlation_id = cid
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > settings.max_request_bytes:
            return JSONResponse(
                {"type": "about:blank", "title": "Payload too large", "status": 413, "correlationId": cid},
                status_code=413,
                media_type="application/problem+json",
            )
        start = time.perf_counter()
        response = await call_next(request)
        elapsed = (time.perf_counter() - start) * 1000
        response.headers["X-Request-ID"] = cid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/v1"):
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            response.headers["Cache-Control"] = "no-store"
        # Log metadata only: never bodies, headers or query values.
        log.info(
            "request method=%s path=%s status=%s duration_ms=%.1f cid=%s",
            request.method,
            request.url.path,
            response.status_code,
            elapsed,
            cid,
        )
        return response

    install_error_handlers(app)
    for r in (health.router, registry_routes.router, projects.router, stacks.router, validations.router, wizard.router):
        app.include_router(r)
    return app


def app_factory() -> FastAPI:
    return create_app()
