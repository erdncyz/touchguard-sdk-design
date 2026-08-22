"""Test fixtures.

Two deliberate choices:

* **SQLite in memory, not Postgres**, for everything except `test_postgres.py`. The models are
  written to render on both dialects precisely so the fast suite needs no service running, and the
  one test that must prove the Postgres-specific renderings (jsonb, the DESC indexes, the Alembic
  migration itself) does so separately.
* **The real app, over the real ASGI stack.** No calling handlers as functions: the middleware, the
  dependency graph and the exception handlers are part of the behavior under test — an HTTPS check
  or an error shape that only works when the middleware runs is not working.

Requests are signed by the same code the SDKs sign with, through the `api` fixture, so a change to
the signing string breaks the tests rather than silently passing on both sides.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app.config import Settings, get_settings
from app.main import create_app
from app.models import Base
from app.security import (
    HEADER_INSTALLATION,
    HEADER_NONCE,
    HEADER_PROVISIONING,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    sign,
)

SHARED_KEY = "test-shared-ingest-key"
#: Distinct from the ingest key, which `Settings` enforces — the privilege separation is the point.
PROVISIONING_KEY = "test-provisioning-key"


def make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "database_url": "sqlite+pysqlite:///:memory:",
        "environment": "test",
        "require_https": False,
        "dev_shared_ingest_key": SHARED_KEY,
        # Pinned, not left to the default, because `Settings` also reads the ambient environment: run
        # inside the compose container — which sets TG_SELF_ENROLLMENT_ENABLED=true — an unpinned
        # default would make "closed unless enabled" pass on the host and fail in CI, or worse, the
        # other way round.
        "self_enrollment_enabled": False,
        "provisioning_api_keys": PROVISIONING_KEY,
        # High enough that no ordinary test trips it; the rate-limit tests lower it explicitly.
        "rate_limit_per_ip_per_minute": 100_000,
        "rate_limit_per_installation_per_minute": 100_000,
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def app_factory():
    """Build an app around a fresh in-memory database. Yields a callable so a test can build more
    than one (HTTPS on and off, no provisioning key) inside a single test function."""
    created: list[TestClient] = []

    def factory(settings: Settings | None = None) -> TestClient:
        settings = settings or make_settings()
        application = create_app(settings)
        application.dependency_overrides[get_settings] = lambda: settings
        client = TestClient(application, base_url="http://testserver")
        client.__enter__()  # runs the lifespan, which calls init_engine with these settings
        Base.metadata.create_all(db_module.get_engine())
        created.append(client)
        return client

    yield factory

    for client in created:
        client.__exit__(None, None, None)
    db_module._engine = None
    db_module._SessionLocal = None


@pytest.fixture
def client(app_factory, settings: Settings) -> TestClient:
    return app_factory(settings)


def endpoints(app) -> dict[str, set[str]]:
    """Every reachable path mapped to its upper-case HTTP methods.

    Read off `app.openapi()` rather than by walking `app.routes`, which looks like the direct way and
    is not: current Starlette keeps an included router as a single opaque entry there instead of
    flattening its routes in, so a loop over `app.routes` finds none of `/v1/...` and a route-table
    assertion passes by matching nothing. `openapi()` is built for exactly this and is public API. It
    works even where `openapi_url` is disabled, so the production configuration is inspectable too.
    """
    return {
        path: {method.upper() for method in operations}
        for path, operations in app.openapi()["paths"].items()
    }


# ------------------------------------------------------------------------------------------------
# Signed requests
# ------------------------------------------------------------------------------------------------


@dataclass
class Api:
    """Thin client that signs the way the SDKs do."""

    client: TestClient
    secret: str = SHARED_KEY
    provisioning_key: str = PROVISIONING_KEY
    #: Every nonce this instance has minted, so a test can deliberately reuse one.
    nonces: list[str] = field(default_factory=list)

    def post(
        self,
        payload: dict | str | bytes,
        *,
        installation_id: str | None = None,
        timestamp: int | None = None,
        nonce: str | None = None,
        signature: str | None = None,
        idempotency_key: str | None = None,
        secret: str | None = None,
        headers: dict[str, str] | None = None,
    ):
        if isinstance(payload, dict):
            body = json.dumps(payload).encode()
        elif isinstance(payload, str):
            body = payload.encode()
        else:
            body = payload

        if installation_id is None:
            parsed = payload if isinstance(payload, dict) else {}
            installation_id = str(parsed.get("installationId", uuid.uuid4()))
        if timestamp is None:
            timestamp = int(datetime.now(UTC).timestamp() * 1000)
        if nonce is None:
            nonce = uuid.uuid4().hex
        self.nonces.append(nonce)
        if signature is None:
            signature = sign(secret or self.secret, timestamp, nonce, body)

        request_headers = {
            HEADER_INSTALLATION: installation_id,
            HEADER_TIMESTAMP: str(timestamp),
            HEADER_NONCE: nonce,
            HEADER_SIGNATURE: signature,
            "Content-Type": "application/json",
        }
        if idempotency_key is not None:
            request_headers["Idempotency-Key"] = idempotency_key
        if headers:
            request_headers.update(headers)

        return self.client.post("/v1/results", content=body, headers=request_headers)

    # The read endpoints take no credential, so these are plain pass-throughs — kept as methods so
    # a test reads the same way whether it writes telemetry or reads it back.

    def get(self, path: str, **kwargs):
        return self.client.get(path, **kwargs)

    def delete(self, path: str, **kwargs):
        return self.client.delete(path, **kwargs)

    # --- Provisioning: a different credential, so a different pair of helpers ------------------

    def issue_key(self, installation_id: str | uuid.UUID, *, key: str | None | bool = None):
        """`key=False` sends no credential at all; `None` sends the configured provisioning key."""
        return self.client.post(
            f"/v1/installations/{installation_id}/key",
            headers=self._provisioning_headers(key),
        )

    def revoke_key(self, installation_id: str | uuid.UUID, *, key: str | None | bool = None):
        return self.client.delete(
            f"/v1/installations/{installation_id}/key",
            headers=self._provisioning_headers(key),
        )

    def enroll(self, installation_id: str | uuid.UUID):
        """Self-enrollment. No credential argument, because the endpoint takes no credential."""
        return self.client.post(f"/v1/installations/{installation_id}/enroll")

    def _provisioning_headers(self, key: str | None | bool) -> dict[str, str]:
        if key is False:
            return {}
        return {HEADER_PROVISIONING: key if isinstance(key, str) else self.provisioning_key}


@pytest.fixture
def api(client: TestClient) -> Api:
    return Api(client=client)


# ------------------------------------------------------------------------------------------------
# Payload builders
# ------------------------------------------------------------------------------------------------


def payload(
    *,
    installation_id: str | uuid.UUID | None = None,
    session_id: str | uuid.UUID | None = None,
    user_id: str | None = "user_123",
    classification: str = "HUMAN",
    automation_score: float = 0.12,
    confidence: float = 0.81,
    gesture_count: int = 14,
    privacy_mode: str = "STRICT",
    platform: str = "android",
    **extra: Any,
) -> dict:
    """A minimal valid envelope. STRICT by default, matching the SDK's production default (§76)."""
    body: dict[str, Any] = {
        "schemaVersion": 1,
        "installationId": str(installation_id or uuid.uuid4()),
        "sessionId": str(session_id or uuid.uuid4()),
        "userId": user_id,
        "device": {
            "platform": platform,
            "manufacturer": "Google",
            "model": "Pixel 7",
            "osVersion": "14",
            "appVersion": "1.4.0",
            "screenWidth": 1080,
            "screenHeight": 2400,
            "screenDensity": 2.625,
            "locale": "tr-TR",
            "timezone": "Europe/Istanbul",
            "deviceClass": "phone",
            "isEmulator": False,
            "sdkVersion": "1.0.0",
        },
        "classification": classification,
        "clientTimestamp": int(datetime.now(UTC).timestamp() * 1000),
        "privacyMode": privacy_mode,
        "analysis": {
            "automationScore": automation_score,
            "confidence": confidence,
            "gestureCount": gesture_count,
            "totalGesturesObserved": gesture_count + 5,
            "classificationReason": "SCORE_HUMAN" if classification == "HUMAN" else "INDETERMINATE",
        },
    }
    body.update(extra)
    return body


def balanced_payload(**kwargs: Any) -> dict:
    """A BALANCED envelope: aggregate signal values, and nothing that can rebuild a gesture."""
    body = payload(privacy_mode="BALANCED", **kwargs)
    body.setdefault(
        "signals",
        {
            "timing": {"value": 0.14, "availability": "AVAILABLE"},
            "repetition": {"value": 0.2, "availability": "AVAILABLE"},
            "trajectory": {"value": 0.31, "availability": "AVAILABLE"},
            "coordinate": {"value": 0.1, "availability": "AVAILABLE"},
            "environment": {"value": None, "availability": "UNAVAILABLE"},
        },
    )
    body.setdefault("gestureTypeCounts", {"TAP": 9, "SWIPE": 5})
    body.setdefault(
        "contextFlags",
        {
            "isEmulator": False,
            "accessibilityActive": False,
            "pressureCapable": True,
            "areaCapable": True,
        },
    )
    return body


def open_session():
    """A session on whichever database the most recently built app is using.

    A function rather than a fixture for the tests that build their own app *inside* the test body:
    the engine only exists once `app_factory(...)` has run, so binding a session before that would
    bind it to the default (Postgres) URL and quietly test nothing.
    """
    return db_module.get_sessionmaker()()


@pytest.fixture
def db_session(client: TestClient) -> Iterator:
    """A session on the same in-memory database `client`'s app is using.

    Depends on `client` so the engine is guaranteed to exist and to be the app's, whatever order
    pytest resolves the fixtures in.
    """
    del client
    session = open_session()
    try:
        yield session
    finally:
        session.close()
