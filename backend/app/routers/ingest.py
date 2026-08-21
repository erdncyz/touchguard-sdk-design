"""`POST /v1/results` — the only write endpoint.

Order of operations is deliberate, cheapest and least trusting first:

1. body size cap — refuse to buffer something absurd;
2. per-IP rate limit — before any crypto, so a flood costs nothing;
3. signature, timestamp window, nonce — authentication;
4. per-installation rate limit — now that the installation claim is authenticated;
5. schema validation;
6. idempotency;
7. the write.

Doing (4) before (3) would let anyone exhaust an honest installation's budget by spraying its id;
doing (5) before (3) would spend Pydantic on unauthenticated input.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError
from sqlalchemy.orm import Session as DbSession

from ..config import Settings, get_settings
from ..db import get_db
from ..ingest import DuplicateIdempotencyKey, ingest_result
from ..schemas import IngestAccepted, TelemetryIn
from ..security import (
    HEADER_INSTALLATION,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    IngestAuthenticator,
    client_ip,
)

log = logging.getLogger("touchguard.ingest")
router = APIRouter(tags=["ingest"])

#: Starlette renamed its 413 constant; the number is the stable name.
HTTP_413_TOO_LARGE = 413


@router.post(
    "/results",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=IngestAccepted,
    responses={
        400: {"description": "schema violation or malformed headers"},
        401: {"description": "bad signature or stale timestamp"},
        409: {"description": "replayed nonce, or an idempotency key reused with a different body"},
        413: {"description": "body over the configured cap"},
        429: {"description": "rate limited"},
    },
    summary="Ingest one aggregate classification result",
)
async def post_results(
    request: Request,
    response: Response,
    installation: str = Header(..., alias=HEADER_INSTALLATION),
    timestamp: str = Header(..., alias=HEADER_TIMESTAMP),
    nonce: str = Header(..., alias=HEADER_NONCE),
    signature: str = Header(..., alias=HEADER_SIGNATURE),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: DbSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> IngestAccepted:
    body = await _read_body(request, settings)

    limiters = request.app.state.limiters
    now_monotonic = request.app.state.clock()
    _enforce(
        limiters["ip"].check(client_ip(request, settings.trust_forwarded_proto), now_monotonic),
        response,
        scope="ip",
    )

    # Everything below is blocking (SQLAlchemy, HMAC) and so runs off the event loop.
    return await run_in_threadpool(
        _handle,
        db=db,
        settings=settings,
        body=body,
        installation=installation,
        timestamp=timestamp,
        nonce=nonce,
        signature=signature,
        idempotency_key=idempotency_key,
        limiters=limiters,
        now_monotonic=now_monotonic,
        response=response,
    )


def _handle(
    *,
    db: DbSession,
    settings: Settings,
    body: bytes,
    installation: str,
    timestamp: str,
    nonce: str,
    signature: str,
    idempotency_key: str | None,
    limiters: dict,
    now_monotonic: float,
    response: Response,
) -> IngestAccepted:
    received_at = datetime.now(UTC)
    authenticator = IngestAuthenticator(settings)
    authenticated = authenticator.authenticate(
        db,
        body=body,
        installation_header=installation,
        timestamp_header=timestamp,
        nonce_header=nonce,
        signature_header=signature,
        now=received_at,
    )

    _enforce(
        limiters["installation"].check(str(authenticated.installation_id), now_monotonic),
        response,
        scope="installation",
    )

    try:
        payload = TelemetryIn.model_validate_json(body)
    except ValidationError as exc:
        # 400 rather than FastAPI's default 422: to a mobile SDK this is "the server rejected the
        # shape", and the errors are echoed so an integrator can see which field without the body
        # ever being logged.
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "schema validation failed",
                # `include_input=False` is the important one: without it a rejected payload is
                # echoed back into a response body and a log line. `include_context=False` drops the
                # raw exception objects, which are not serializable anyway.
                "violations": exc.errors(
                    include_url=False, include_input=False, include_context=False
                ),
            },
        ) from exc

    if payload.installationId != authenticated.installation_id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=f"{HEADER_INSTALLATION} does not match the body's installationId",
        )

    try:
        row, created = ingest_result(
            db,
            payload,
            received_at=received_at,
            body_sha256=authenticated.body_sha256,
            idempotency_key=idempotency_key,
            settings=settings,
        )
    except DuplicateIdempotencyKey as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="Idempotency-Key was already used with a different body",
        ) from exc

    # Never the body, and never the userId: a log line is a copy of the data with weaker access
    # control than the table it came from.
    log.info(
        "ingest installation=%s session=%s classification=%s created=%s",
        payload.installationId,
        payload.sessionId,
        payload.classification,
        created,
    )
    return IngestAccepted(receivedAt=row.received_at)


async def _read_body(request: Request, settings: Settings) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > settings.max_body_bytes:
                raise HTTPException(HTTP_413_TOO_LARGE, detail="body too large")
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, detail="malformed Content-Length"
            ) from exc

    body = await request.body()
    # Checked again after reading: Content-Length is a claim, and a chunked request has none.
    if len(body) > settings.max_body_bytes:
        raise HTTPException(HTTP_413_TOO_LARGE, detail="body too large")
    if not body:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="empty body")
    return body


def _enforce(decision, response: Response, *, scope: str) -> None:
    if decision.allowed:
        return
    raise HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"rate limit exceeded ({scope})",
        headers={"Retry-After": str(decision.retry_after)},
    )
