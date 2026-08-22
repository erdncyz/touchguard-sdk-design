"""The ASGI application.

An app *factory* rather than a module-level singleton, because the test suite builds several apps
with different settings in one process (HTTPS on and off, rate limits at 1/minute, no provisioning
key configured) and a singleton would make those tests share state.

Three pieces of per-app state live on `app.state`:

* `limiters` — the token buckets. In-process by design; see `ratelimit.py` for what that does and
  does not buy.
* `clock` — a monotonic clock, injectable so the rate-limit tests can advance time instead of
  sleeping through a minute.
* `settings` — the resolved configuration, so a test can assert on it without re-reading the env.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import __version__
from .config import Settings, get_settings
from .db import get_sessionmaker, init_engine
from .ratelimit import RateLimiter
from .retention import purge
from .routers import enroll, health, ingest, provision, read, ui

log = logging.getLogger("touchguard")

API_PREFIX = "/v1"

DESCRIPTION = """
Ingest and query endpoint for TouchGuard, an on-device human-vs-automation classifier.

**This service is not a risk engine.** It stores what the SDKs report and answers questions about
it; deciding what a score of `0.8` should cost belongs to the integrator, who knows what is being
protected. A classification from a client that can be patched is *one signal*, never the sole
authority for a security decision.

Aggregates only: no coordinates, no pressure samples, no gesture paths, in any privacy mode.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    app = FastAPI(
        title="TouchGuard Backend",
        version=__version__,
        description=DESCRIPTION,
        lifespan=_lifespan,
        # No /redoc; one docs surface is enough, and it is disabled outright in production because
        # a public schema of the ingest contract is free reconnaissance.
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    app.state.settings = settings
    #: Monotonic, and injectable: the rate-limit tests advance it instead of sleeping a minute.
    clock: Callable[[], float] = time.monotonic
    app.state.clock = clock
    app.state.limiters = {
        "ip": RateLimiter(
            per_minute=settings.rate_limit_per_ip_per_minute, burst=settings.rate_limit_burst
        ),
        "installation": RateLimiter(
            per_minute=settings.rate_limit_per_installation_per_minute,
            burst=settings.rate_limit_burst,
        ),
    }

    app.middleware("http")(_require_https)
    _install_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(ingest.router, prefix=API_PREFIX)
    # Before `read`, which owns `GET /installations/{id}`: the paths do not collide, but keeping the
    # narrower `/key` routes registered first means a future change to either cannot shadow the other.
    app.include_router(provision.router, prefix=API_PREFIX)
    # Registered whatever the setting says, so a disabled deployment answers 503 rather than 404:
    # "turned off here" and "this build does not have it" are different problems to debug.
    app.include_router(enroll.router, prefix=API_PREFIX)
    app.include_router(read.router, prefix=API_PREFIX)
    # Static files only, and no prefix: the console is a client of `/v1`, not part of the API. It
    # carries no privilege of its own and mounting it grants nothing the read endpoints did not
    # already — those are open, which is what makes the URL sufficient (see `routers/read.py`).
    app.include_router(ui.router)
    return app


# ------------------------------------------------------------------------------------------------
# Lifespan
# ------------------------------------------------------------------------------------------------


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    init_engine(settings)

    if not settings.is_production:
        log.warning(
            "running with environment=%s — production safeguards relaxed", settings.environment
        )
        # The one thing a developer needs next and cannot read off the port binding: which host name
        # reaches this server from where. An Android emulator cannot use localhost — inside the
        # emulator that name is the emulated device — so it goes through the NAT alias 10.0.2.2, and a
        # real phone needs the machine's LAN address, which only answers with
        # docker-compose.device.yml. The port below is compose's published one; the app itself only
        # knows the port uvicorn was given, so a non-default publish makes this a template, not a fact.
        log.warning(
            "client base URL for a transport — this machine and the iOS simulator: "
            "http://localhost:8000 · Android emulator: http://10.0.2.2:8000 · real device on the "
            "same Wi-Fi: http://<host-lan-ip>:8000, where `ipconfig getifaddr en0` prints the IP "
            "(needs docker-compose.device.yml)"
        )
    if settings.is_production and settings.dev_shared_ingest_key:
        # Refused at request time too, but failing at boot is better than failing per request:
        # a misconfiguration that looks like it works is worse than one that will not start.
        raise RuntimeError("TG_DEV_SHARED_INGEST_KEY must not be set in production")
    # Said once, at boot, because it is the one thing about this deployment that is not visible from
    # a request: the read endpoints and `/ui` answer anyone who can reach the port.
    log.warning(
        "read endpoints and the console at /ui are unauthenticated — whoever can reach this "
        "address can read all behavioral history and erase users; bind it to a trusted network"
    )
    if not settings.provisioning_keys:
        # A warning rather than a failure: `python -m app.cli issue-key` is still a complete way to
        # provision, and a deployment that has already distributed its keys needs no endpoint. It is
        # only in production with no shared key that the combination leaves nothing able to mint one.
        log.warning(
            "no TG_PROVISIONING_API_KEYS configured — key provisioning endpoints will answer 503; "
            "installations can only be provisioned with `python -m app.cli issue-key`"
        )

    if settings.self_enrollment_enabled:
        # Logged at every boot, including production, because it is the one setting that changes who
        # an ingest signature proves anything about — and it is invisible from the outside until
        # someone notices installations nobody shipped.
        log.warning(
            "TG_SELF_ENROLLMENT_ENABLED is on — POST /v1/installations/{id}/enroll mints a key for "
            "any caller that can reach it, once per installation id, capped by the per-IP rate "
            "limit. Reports are still signed and revocable per installation, but a signature no "
            "longer proves the sender was issued its key by you"
        )

    tasks = [asyncio.create_task(_evict_rate_limit_buckets(app))]
    if settings.retention_purge_enabled:
        tasks.append(asyncio.create_task(_retention_loop(app)))
    else:
        log.info("in-process retention purge disabled; run `python -m app.cli purge` on a schedule")

    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _evict_rate_limit_buckets(app: FastAPI) -> None:
    """Drop refilled buckets periodically, so the dictionaries track live traffic rather than
    every id ever seen."""
    while True:
        await asyncio.sleep(300)
        now = app.state.clock()
        for limiter in app.state.limiters.values():
            limiter.evict_full(now)


async def _retention_loop(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    while True:
        await asyncio.sleep(settings.retention_purge_interval_seconds)
        try:
            await asyncio.to_thread(_purge_once, settings)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a failed purge must not take the API down
            log.exception("retention purge failed; will retry next interval")


def _purge_once(settings: Settings) -> None:
    with get_sessionmaker()() as db:
        purge(db, now=datetime.now(UTC), retention_days=settings.retention_days)
        db.commit()


# ------------------------------------------------------------------------------------------------
# Middleware
# ------------------------------------------------------------------------------------------------


async def _require_https(request: Request, call_next):
    """Refuse plaintext (§94).

    Telemetry over http is readable and, worse, rewritable in flight. Behind a TLS-terminating
    proxy the app only ever sees `http`, so `X-Forwarded-Proto` is consulted when
    `trust_forwarded_proto` is set — that header is trivially spoofable by a direct client, which is
    exactly why trusting it is a deployment decision and not the default in the code.

    Health probes are exempt: an orchestrator's kubelet talks to the pod directly, over http.
    """
    settings: Settings = request.app.state.settings
    if settings.require_https and request.url.path not in ("/healthz", "/readyz"):
        scheme = request.url.scheme
        if settings.trust_forwarded_proto:
            forwarded = request.headers.get("x-forwarded-proto")
            if forwarded:
                scheme = forwarded.split(",")[0].strip().lower()
        if scheme != "https":
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"error": "HTTPS is required"},
            )

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Cache-Control", "no-store")
    return response


# ------------------------------------------------------------------------------------------------
# Error shape
# ------------------------------------------------------------------------------------------------


def _install_exception_handlers(app: FastAPI) -> None:
    """One error shape for every failure: `{"error": ...}`.

    FastAPI's default is `{"detail": ...}` for HTTPException and a 422 for validation, which would
    give an SDK three shapes to parse. The ingest router already raises 400s carrying
    `{"error": ..., "violations": [...]}`, and these handlers keep everything else consistent with
    that.
    """

    @app.exception_handler(HTTPException)
    async def _http_error(_: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail
        content = detail if isinstance(detail, dict) else {"error": detail}
        return JSONResponse(status_code=exc.status_code, content=content, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # 400, not 422: from the SDK's point of view a missing signature header and a malformed
        # body are the same class of mistake, and it should not need two code paths.
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "error": "request validation failed",
                "violations": [
                    {"loc": [str(part) for part in e["loc"]], "msg": e["msg"], "type": e["type"]}
                    for e in exc.errors()
                ],
            },
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Logged with a traceback, returned without one. A stack trace in a response body tells a
        # caller which library version is deployed and which query failed.
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        del exc
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"error": "internal error"},
        )


app = create_app()
