"""Self-enrollment — `POST /v1/installations/{id}/enroll`, with no credential at all.

## Why this exists, and what it costs

`provision.py` is the right shape when the integrator has a backend: that backend knows who is
authenticated, so it can vouch for an installation before a key is minted. Not every integration has
one, and requiring it means an app cannot report at all until a second service has been written and
deployed. This endpoint is the answer to "the base URL should be enough": the app asks the collector
directly, once, for its own key.

**Be clear about what that gives up.** Nothing here can tell a genuine install from an attacker with
`curl`, so an ingest signature stops proving "this came from an app we handed a key to" and proves
only "this came from something that reached this endpoint". Signing still buys the rest of what it is
for — the body cannot be tampered with in flight, requests cannot be replayed, each installation is a
separately revocable identity, and a flood is rate limited — but the population of clients is open.
Use ``provision.py`` instead wherever there is a backend to do the vouching; that is why this is off
unless `TG_SELF_ENROLLMENT_ENABLED=true`.

## Enrollment happens once per installation

An id that already has a row is refused — including a revoked one. Two reasons, and both matter more
than the convenience of retrying:

* it keeps revocation meaningful. If a revoked installation could re-enroll, ``DELETE .../key`` would
  buy the operator seconds, and the one lever for cutting off a misbehaving client would not work.
* it bounds the damage. An attacker can invent unused ids and enroll those — rate limited, and each
  forges only its own telemetry — but cannot rotate a key out from under a real installation, which
  would both silence that install and let the attacker speak as it.

The SDK keeps its installation id in the same keychain item class as the key it enrolled, so the two
are lost together: an install that has lost its key has also lost the id it enrolled under and comes
back as a new one. There is therefore no legitimate case where an app holds an id whose key it cannot
use — except a deliberate rotation, which is the case this refuses on purpose.

## The flow

    app ──► POST /v1/installations/{id}/enroll        (no credential, once per installation)
              │  {"secret": "..."} — shown once, never readable again
              ▼
    app ──► POST /v1/results, signed with it
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from ..config import Settings, get_settings
from ..db import get_db
from ..models import InstallationKey
from ..schemas import IngestKeyEnrolled
from ..security import client_ip, generate_secret

log = logging.getLogger("touchguard.enroll")

router = APIRouter(
    tags=["provisioning"],
    responses={
        409: {"description": "this installation has already enrolled"},
        429: {"description": "rate limited"},
        503: {"description": "self-enrollment is disabled"},
    },
)

_ALREADY_ENROLLED = (
    "this installation has already enrolled; a key is issued once and is never readable again"
)


@router.post(
    "/installations/{installation_id}/enroll",
    response_model=IngestKeyEnrolled,
    status_code=status.HTTP_201_CREATED,
    summary="Claim this installation's own ingest key, once, with no credential",
)
def enroll_installation(
    installation_id: uuid.UUID,
    request: Request,
    response: Response,
    db: DbSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> IngestKeyEnrolled:
    if not settings.self_enrollment_enabled:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "self-enrollment is disabled; provision keys through "
                "POST /v1/installations/{id}/key or `python -m app.cli issue-key`"
            ),
        )

    # Per IP, sharing the ingest limiter — the same bucket `provision.py` uses. This is the one
    # endpoint an anonymous caller can reach that writes credential material, so the cap is what
    # keeps "enroll a million invented ids" from being free.
    decision = request.app.state.limiters["ip"].check(
        client_ip(request, settings.trust_forwarded_proto), request.app.state.clock()
    )
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="rate limit exceeded (ip)",
            headers={"Retry-After": str(decision.retry_after)},
        )

    if db.get(InstallationKey, installation_id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=_ALREADY_ENROLLED)

    now = datetime.now(UTC)
    secret = generate_secret()
    db.add(InstallationKey(installation_id=installation_id, secret=secret, created_at=now))
    try:
        # Flush inside the handler so the primary key decides the race. Two enrollments of one id
        # arriving together both read no row; without this the loser would surface as a 500 from the
        # commit in `get_db`, after the winner's secret had already been sent.
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail=_ALREADY_ENROLLED) from None

    # The secret is never logged. The id and the address are, because an anonymous write is exactly
    # what an operator needs to be able to audit and to spot being driven from one host.
    log.info(
        "self-enrolled ingest key installation=%s ip=%s",
        installation_id,
        client_ip(request, settings.trust_forwarded_proto),
    )
    return IngestKeyEnrolled(installationId=installation_id, secret=secret, issuedAt=now)
