"""Ingest key provisioning — `POST` / `DELETE /v1/installations/{id}/key`.

## Why this exists as an endpoint

`docs/backend.md` has always described the production key flow as "the host app's own authenticated
backend hands the key to the SDK at runtime", and `app/cli.py` provided `issue-key` as the only way
to write one. That works for a handful of installations and for manual recovery; it does not work for
a fleet, because a per-installation key has to be minted the first time each install asks for one,
and nobody runs a CLI a million times. Without this endpoint an integrator's only options were the
shared development key — which the backend refuses in production, and rightly — or writing their own
key distribution against this database. So the missing piece was the endpoint, not the intent.

`cli.py` used to argue that an HTTP endpoint "hands keys out to whoever reaches it". That objection
is about an *unauthenticated* endpoint, and it is answered here rather than dismissed:

* it sits behind ``require_provisioner`` — a credential distinct from both ingest and operator, so
  neither an extracted client key nor the console's key can mint anything;
* the credential is closed unless configured, so upgrading a deployment does not open this;
* it is server-to-server. **The mobile app never calls this endpoint and never holds this
  credential** (§95). The app asks *its own* backend, over its own authenticated session, and that
  backend — which alone knows whether the caller is a genuine logged-in install — calls this.
* it is rate limited per IP, so a leaked credential is a bounded problem rather than an unbounded
  one, and every call is logged.

What this endpoint still cannot do is prove that the caller's installation id belongs to a real
install rather than one an attacker invented. Nothing at this layer can: the integrator's backend is
the only party that knows who is authenticated, which is exactly why it, and not the SDK, is the
caller. A minted key forges one installation's telemetry and can be revoked alone (§52).

## The flow

    app  ──(its own authenticated session)──►  integrator's backend
                                                  │  decides the caller is a genuine install
                                                  ▼
                                        POST /v1/installations/{id}/key
                                        X-TG-Provisioning-Key: ...
                                                  │  {"secret": "..."} — shown once
                                                  ▼
    app  ◄────────────  key, stored in the Keychain / EncryptedSharedPreferences
      │
      └─► signs POST /v1/results with it
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session as DbSession

from ..config import Settings, get_settings
from ..db import get_db
from ..models import InstallationKey
from ..schemas import IngestKeyIssued, IngestKeyRevoked
from ..security import client_ip, generate_secret, require_provisioner

log = logging.getLogger("touchguard.provision")

router = APIRouter(
    tags=["provisioning"],
    dependencies=[Depends(require_provisioner)],
    responses={
        401: {"description": "missing or invalid provisioning key"},
        429: {"description": "rate limited"},
        503: {"description": "no provisioning credential configured"},
    },
)


def _rate_limit(request: Request, response: Response, settings: Settings) -> None:
    """Per-IP, sharing the ingest limiter.

    Deliberately the same bucket: the integrator's backend calls from its own address, so it does not
    compete with any device's ingest budget, and a leaked credential being driven from one host is
    capped by the same number that caps a flood.
    """
    decision = request.app.state.limiters["ip"].check(
        client_ip(request, settings.trust_forwarded_proto), request.app.state.clock()
    )
    if decision.allowed:
        return
    raise HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        detail="rate limit exceeded (ip)",
        headers={"Retry-After": str(decision.retry_after)},
    )


@router.post(
    "/installations/{installation_id}/key",
    response_model=IngestKeyIssued,
    status_code=status.HTTP_201_CREATED,
    summary="Mint or rotate one installation's ingest key",
)
def issue_installation_key(
    installation_id: uuid.UUID,
    request: Request,
    response: Response,
    db: DbSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> IngestKeyIssued:
    """Mint a fresh ingest key for one installation, or rotate the existing one.

    **Always mints a new secret.** There is no "read the current key" operation, here or anywhere:
    the way to recover from a lost key is to replace it, so a key can never be fetched twice by
    whoever reaches this endpoint next. The consequence, which the caller has to design around, is
    that rotation is immediate and has no grace period — the previous secret stops verifying the
    moment this returns, so call it when an installation has no key or has been told its key is bad
    (a 401 from ingest), not on every app launch.

    Note there is no requirement that the installation already exist in `installations`. It will not:
    that row is created by the first accepted report, which cannot be signed until this has run.
    """
    _rate_limit(request, response, settings)

    now = datetime.now(UTC)
    secret = generate_secret()

    row = db.get(InstallationKey, installation_id)
    rotated = row is not None
    if row is None:
        db.add(InstallationKey(installation_id=installation_id, secret=secret, created_at=now))
    else:
        # Overwrite in place and clear any revocation: one live key per installation, so a revoked
        # installation coming back through a legitimate re-provision is not stuck.
        row.secret = secret
        row.revoked_at = None

    # The secret is never logged, and neither is the credential that asked for it. That an id was
    # provisioned is operationally necessary; the value would make the log line a copy of the
    # credential store with weaker access control.
    log.info("provisioned ingest key installation=%s rotated=%s", installation_id, rotated)

    return IngestKeyIssued(
        installationId=installation_id, secret=secret, issuedAt=now, rotated=rotated
    )


@router.delete(
    "/installations/{installation_id}/key",
    response_model=IngestKeyRevoked,
    summary="Revoke one installation's ingest key",
)
def revoke_installation_key(
    installation_id: uuid.UUID,
    request: Request,
    response: Response,
    db: DbSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> IngestKeyRevoked:
    """Refuse this installation's key from now on.

    The row is kept and stamped rather than deleted, so `created_at`/`revoked_at` remain answerable
    after the fact. Ingest then fails closed: ``resolve_secret`` skips a revoked row, and outside
    development there is no shared key to fall back to, so reports are rejected as unsigned.
    """
    _rate_limit(request, response, settings)

    row = db.get(InstallationKey, installation_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no key for this installation")

    # Idempotent: revoking twice keeps the first timestamp, which is when the key actually stopped
    # working. Overwriting it would move the audit trail forward on a repeated request.
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
    log.info("revoked ingest key installation=%s", installation_id)
    return IngestKeyRevoked(installationId=installation_id, revokedAt=row.revoked_at)
