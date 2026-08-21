"""Ingest authentication, replay rejection, and operator authorization.

The starting assumption is the one from the requirements (§52, §95): the client is hostile, or at
least fully readable. Anything shipped inside the app is extractable, so nothing here trusts the
app's identity claim on its own — and none of it can prove a *patched* client's report is honest.
What it can do is bound the damage:

* a signature keyed per installation, so one leaked key forges one installation and can be revoked
  alone;
* a timestamp window plus a single-use nonce, so a captured request cannot be resent;
* a separate operator credential for reads, so an extracted ingest key cannot read anyone's
  history;
* a third, separate provisioning credential for minting ingest keys, held only by the integrator's
  own backend, so neither an extracted ingest key nor the console's operator key can issue itself a
  key for someone else's installation.

Detecting a *forged but well-formed* `HUMAN` report is out of reach for any per-request check. That
is handled statistically over time by the read endpoints — see `docs/backend.md`.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from .config import Settings, get_settings
from .models import InstallationKey, RequestNonce

HEADER_INSTALLATION = "X-TG-Installation"
HEADER_TIMESTAMP = "X-TG-Timestamp"
HEADER_NONCE = "X-TG-Nonce"
HEADER_SIGNATURE = "X-TG-Signature"
HEADER_OPERATOR = "X-TG-Operator-Key"
HEADER_PROVISIONING = "X-TG-Provisioning-Key"


def signing_string(timestamp_millis: int, nonce: str, body: bytes) -> str:
    """`timestamp.nonce.sha256(body)`.

    The body is bound in by hash rather than concatenated raw, so the signature covers the payload
    without the verifier having to re-serialize it — byte-for-byte equality is what is checked, not
    a re-encoding that might differ in key order or whitespace.
    """
    return f"{timestamp_millis}.{nonce}.{hashlib.sha256(body).hexdigest()}"


def sign(secret: str, timestamp_millis: int, nonce: str, body: bytes) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        signing_string(timestamp_millis, nonce, body).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def generate_secret() -> str:
    return secrets.token_hex(32)


@dataclass(frozen=True)
class AuthenticatedIngest:
    installation_id: uuid.UUID
    nonce: str
    client_timestamp_millis: int
    body: bytes
    body_sha256: str


class IngestAuthenticator:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def resolve_secret(self, db: DbSession, installation_id: uuid.UUID) -> str | None:
        row = db.get(InstallationKey, installation_id)
        if row is not None and row.revoked_at is None:
            return row.secret
        # No per-installation key. A shared development key is honoured only if one is configured;
        # it exists so the sample apps and the test suite can talk to a local backend, and it is
        # refused outright in production because one key for the fleet is not a key.
        shared = self._settings.dev_shared_ingest_key
        if shared:
            if self._settings.is_production:
                raise HTTPException(
                    status.HTTP_401_UNAUTHORIZED,
                    detail="shared ingest key is refused in production",
                )
            return shared
        return None

    def authenticate(
        self,
        db: DbSession,
        *,
        body: bytes,
        installation_header: str,
        timestamp_header: str,
        nonce_header: str,
        signature_header: str,
        now: datetime | None = None,
    ) -> AuthenticatedIngest:
        now = now or datetime.now(UTC)

        try:
            installation_id = uuid.UUID(installation_header)
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, detail=f"{HEADER_INSTALLATION} is not a UUID"
            ) from exc

        try:
            timestamp_millis = int(timestamp_header)
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, detail=f"{HEADER_TIMESTAMP} is not an integer"
            ) from exc

        if not (1 <= len(nonce_header) <= 128):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, detail=f"{HEADER_NONCE} must be 1..128 characters"
            )

        skew = abs((now - datetime.fromtimestamp(timestamp_millis / 1000, tz=UTC)).total_seconds())
        if skew > self._settings.replay_window_seconds:
            # Checked before the signature: a stale request is refused without spending a HMAC, and
            # the answer is the same either way.
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="timestamp outside the replay window",
            )

        secret = self.resolve_secret(db, installation_id)
        if secret is None:
            # Same status and shape as a bad signature: whether an installation is provisioned is
            # not something an unauthenticated caller gets to enumerate.
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid signature")

        expected = sign(secret, timestamp_millis, nonce_header, body)
        if not hmac.compare_digest(expected, signature_header.strip().lower()):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid signature")

        # Only now is the nonce spent. Recording it before verifying would let anyone burn an
        # honest client's nonces with unsigned traffic.
        self.consume_nonce(db, installation_id, nonce_header, now)

        return AuthenticatedIngest(
            installation_id=installation_id,
            nonce=nonce_header,
            client_timestamp_millis=timestamp_millis,
            body=body,
            body_sha256=hashlib.sha256(body).hexdigest(),
        )

    def consume_nonce(
        self, db: DbSession, installation_id: uuid.UUID, nonce: str, now: datetime
    ) -> None:
        self.evict_expired_nonces(db, now)
        record = RequestNonce(
            nonce=nonce,
            installation_id=installation_id,
            seen_at=now,
            expires_at=now + timedelta(seconds=self._settings.nonce_ttl_seconds),
        )
        db.add(record)
        try:
            # Flushed immediately so the uniqueness constraint — not a prior SELECT — is what
            # decides. Two concurrent replays of the same capture cannot both pass.
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, detail="nonce already used") from exc

    def evict_expired_nonces(self, db: DbSession, now: datetime) -> int:
        result = db.execute(delete(RequestNonce).where(RequestNonce.expires_at < now))
        return result.rowcount or 0


def require_operator(
    operator_key: str | None = Header(default=None, alias=HEADER_OPERATOR),
    settings: Settings = Depends(get_settings),
) -> None:
    """Authorize a read endpoint.

    A distinct credential from ingest, and compared in constant time. If no operator key is
    configured the read endpoints are closed rather than open — failing shut is the only safe
    default for an endpoint that returns behavioral history.
    """
    allowed = settings.operator_keys
    if not allowed:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="no operator credential configured; read endpoints are closed",
        )
    if operator_key is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="missing operator key")
    if not any(hmac.compare_digest(operator_key, candidate) for candidate in allowed):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid operator key")


def require_provisioner(
    provisioning_key: str | None = Header(default=None, alias=HEADER_PROVISIONING),
    settings: Settings = Depends(get_settings),
) -> None:
    """Authorize a key-provisioning endpoint.

    A third credential, not the operator one. Minting an ingest key and reading behavioral history
    are different privileges, and the caller is a different program: the integrator's own backend
    calls this, while the operator key is held by a human in a browser. Sharing one credential
    between them would mean the console's key can also mint ingest keys for any installation.

    Closed unless configured, for the same reason as the read endpoints, plus one specific to this
    endpoint: an existing deployment must not gain a key-minting surface merely by upgrading.
    """
    allowed = settings.provisioning_keys
    if not allowed:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "no provisioning credential configured; set TG_PROVISIONING_API_KEYS to enable "
                "key provisioning, or use `python -m app.cli issue-key`"
            ),
        )
    if provisioning_key is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="missing provisioning key")
    if not any(hmac.compare_digest(provisioning_key, candidate) for candidate in allowed):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid provisioning key")


def client_ip(request: Request, trust_forwarded: bool) -> str:
    if trust_forwarded:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            # Left-most entry is the original client; the rest are proxies.
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
