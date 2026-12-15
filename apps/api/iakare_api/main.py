"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from iakare_api import dbadmin, preflight
from iakare_api.app_keys import RateLimiter
from iakare_api.auth import LocalPolicy, OidcVerifier, discover
from iakare_api.config import Settings, get_settings
from iakare_api.db import Database
from iakare_api.errors import install_error_handlers
from iakare_api.routers import app_keys as app_key_routes
from iakare_api.routers import (
    browser_auth,
    budgets,
    deployments,
    evaluations,
    health,
    members,
    projects,
    review,
    stacks,
    validations,
    wizard,
)
from iakare_api.routers import registry as registry_routes
from iakare_api.routers import runtime as runtime_routes
from iakare_api.runtime import telemetry
from iakare_api.runtime.deps import build_runtime
from iakare_api.runtime.scoring import OnlineScorer
from iakare_api.runtime.worker import WorkerPool, parse_lanes
from iakare_core import __version__
from iakare_core.registry.loader import Registry, load_builtin_registry

log = logging.getLogger("iakare.api")


def _warn_if_rls_bypassed(db: Database) -> None:
    """ADR-0032: on PostgreSQL, say at startup when the API's role defeats row-level security (best effort)."""
    if db.engine.dialect.name != "postgresql":
        return
    try:
        with db.engine.connect() as conn:
            report = dbadmin.check(conn)
    except Exception:  # noqa: BLE001 - a check must not stop the API; the doctor command reports the details
        log.warning("row-level security check failed at startup (run python -m iakare_api.dbadmin doctor)")
        return
    for problem in report.problems:
        log.warning("row-level security: %s", problem)


def create_app(settings: Settings | None = None, registry: Registry | None = None, verifier: OidcVerifier | None = None) -> FastAPI:
    """`verifier`: in `oidc` mode, built from the issuer's discovery document at startup unless given (tests)."""
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # ADR-0053: a production installation does not start on a setting that would expose it; findings name settings only.
    findings = preflight.check(settings)
    for finding in findings:
        log.log(logging.ERROR if finding.level == "error" else logging.WARNING, "preflight %s: %s", finding.setting, finding.message)
    if preflight.errors(findings):
        raise RuntimeError("preflight failed: " + "; ".join(f"{f.setting} {f.message}" for f in preflight.errors(findings)))
    if settings.auth_mode == "oidc":
        # ADR-0032: SQLite has no row-level security, and a shared installation needs both barriers.
        if not settings.database_url.startswith("postgresql"):
            raise RuntimeError("IAKARE_AUTH_MODE=oidc needs PostgreSQL (row-level security); SQLite is for local mode")
        if not settings.oidc_issuer or not settings.oidc_audience:
            raise RuntimeError("IAKARE_AUTH_MODE=oidc needs IAKARE_OIDC_ISSUER and IAKARE_OIDC_AUDIENCE")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool: WorkerPool | None = None
        if settings.auth_mode == "oidc" and app.state.verifier is None:
            # Fail closed: without the issuer's keys no token can be checked, so the API does not start.
            app.state.verifier = await asyncio.to_thread(discover, str(settings.oidc_issuer), str(settings.oidc_audience))
            log.info("oidc issuer %s: algorithms %s", settings.oidc_issuer, ",".join(app.state.verifier.algorithms))
        _warn_if_rls_bypassed(app.state.db)
        scorer = OnlineScorer(app.state.db, app.state.runtime)
        scorer.start()  # scores still queued by a previous process are marked interrupted
        app.state.runtime.online = scorer
        if settings.worker_enabled:
            pool = WorkerPool(app.state.db, app.state.runtime, app.state.registry, parse_lanes(settings.worker_lanes))
            pool.start()
            app.state.worker = pool
        try:
            yield
        finally:
            if pool is not None:
                await pool.stop()
            await scorer.stop()
            app.state.runtime.online = None
            await app.state.runtime.close()

    app = FastAPI(
        title="Iakare Forge API",
        version=__version__,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = Database(settings.database_url, settings.sqlite_busy_timeout_s)
    app.state.registry = registry or load_builtin_registry()
    app.state.runtime = build_runtime(settings)
    app.state.verifier = verifier
    app.state.local_policy = LocalPolicy.from_setting(settings.local_trusted_proxies)
    app.state.key_limiter = RateLimiter()  # requests per minute per application key (ADR-0051)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "If-Match",
            "X-Request-ID",
            "X-Iakare-Principal",
            "X-Iakare-Tenant",
            "X-Iakare-Client",  # the studio's session requests (ADR-0054)
        ],
        expose_headers=["ETag", "X-Request-ID", "Content-Disposition"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        incoming = request.headers.get("x-request-id", "")
        cid = incoming if 0 < len(incoming) <= 64 and incoming.replace("-", "").isalnum() else str(uuid.uuid4())
        request.state.correlation_id = cid
        telemetry.correlation_id.set(cid)  # linked to the run's trace (ADR-0019)
        length = request.headers.get("content-length")
        # Uploads have their own (larger) limit, enforced again while streaming the body.
        limit = (
            settings.max_upload_bytes
            if request.url.path.endswith(("/knowledge/documents", "/wizard/files"))
            else settings.max_request_bytes
        )
        if length and length.isdigit() and int(length) > limit:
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
        if request.url.path.startswith(("/api/v1", "/runtime/v1")):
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
    for r in (
        health.router,
        registry_routes.router,
        projects.router,
        stacks.router,
        validations.router,
        wizard.router,
        runtime_routes.api,
        runtime_routes.runtime,
        evaluations.router,
        deployments.router,
        review.router,
        budgets.router,
        app_key_routes.router,
        browser_auth.router,
        members.router,
    ):
        app.include_router(r)
    return app


def app_factory() -> FastAPI:
    return create_app()
