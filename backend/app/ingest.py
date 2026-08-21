"""The ingest service: turn one accepted envelope into rows.

Everything here is written to be safely retried. Mobile clients report over networks that drop
responses after the write has already landed, so "the same report twice" is the normal case, not the
exceptional one: `Idempotency-Key` collapses it, and the upserts are last-write-wins rather than
insert-only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session as DbSession

from .config import Settings
from .models import AnalysisResult, Classification, Installation, PrivacyMode, Session, User
from .schemas import TelemetryIn


def _epoch_millis_to_dt(millis: int) -> datetime:
    return datetime.fromtimestamp(millis / 1000.0, tz=UTC)


def _score(value: float) -> Decimal:
    # Quantized to the three decimals the column holds, so what comes back out of a query equals
    # what a later re-POST would compare against.
    return Decimal(str(round(value, 3)))


class DuplicateIdempotencyKey(Exception):
    """Same key, different body — the caller reused a key it should not have."""


def ingest_result(
    db: DbSession,
    payload: TelemetryIn,
    *,
    received_at: datetime,
    body_sha256: str,
    idempotency_key: str | None,
    settings: Settings,
) -> tuple[AnalysisResult, bool]:
    """Store one report. Returns `(row, created)`; `created` is False for an idempotent replay."""

    if idempotency_key:
        existing = db.scalar(
            select(AnalysisResult).where(AnalysisResult.idempotency_key == idempotency_key)
        )
        if existing is not None:
            if existing.body_sha256 != body_sha256:
                raise DuplicateIdempotencyKey(idempotency_key)
            # A retry of a request that already landed. Same answer, no second row.
            return existing, False

    user = _upsert_user(db, payload.userId, received_at)
    installation = _upsert_installation(db, payload, user, received_at, settings)
    session = _upsert_session(db, payload, installation, user, received_at)

    analysis = payload.analysis
    row = AnalysisResult(
        session_id=session.id,
        installation_id=installation.id,
        user_id=user.id if user else None,
        classification=Classification(payload.classification),
        classification_reason=analysis.classificationReason,
        automation_score=_score(analysis.automationScore),
        confidence=_score(analysis.confidence),
        gesture_count=analysis.gestureCount,
        total_gestures_observed=analysis.totalGesturesObserved,
        signals=payload.signals.model_dump(exclude_none=True) if payload.signals else None,
        gesture_type_counts=payload.gestureTypeCounts,
        context_flags=(
            payload.contextFlags.model_dump(exclude_none=True) if payload.contextFlags else None
        ),
        privacy_mode=PrivacyMode(payload.privacyMode),
        spec_version=payload.specVersion,
        model_version=payload.modelVersion,
        sdk_version=payload.sdkVersion or payload.device.sdkVersion,
        action=payload.action,
        context=payload.context,
        client_timestamp=_epoch_millis_to_dt(payload.clientTimestamp),
        received_at=received_at,
        idempotency_key=idempotency_key,
        body_sha256=body_sha256,
    )
    db.add(row)

    # The session's denormalized "latest" is overwritten unconditionally: received_at is the server
    # clock, so the request being handled is by definition the most recent one.
    session.latest_classification = row.classification
    session.latest_automation_score = row.automation_score
    session.latest_confidence = row.confidence
    session.result_count += 1
    session.last_received_at = received_at
    if payload.context is not None:
        session.context = payload.context

    db.flush()
    return row, True


def _upsert_user(db: DbSession, external_user_id: str | None, now: datetime) -> User | None:
    if external_user_id is None:
        # Anonymous traffic creates no user row. The installation still gets one, so the behavior
        # is recorded — it is simply not attributed to anybody.
        return None
    user = db.scalar(select(User).where(User.external_user_id == external_user_id))
    if user is None:
        user = User(external_user_id=external_user_id, first_seen_at=now, last_seen_at=now)
        db.add(user)
        db.flush()
    else:
        user.last_seen_at = now
    return user


def _upsert_installation(
    db: DbSession,
    payload: TelemetryIn,
    user: User | None,
    now: datetime,
    settings: Settings,
) -> Installation:
    device = payload.device
    installation = db.get(Installation, payload.installationId)
    if installation is None:
        installation = Installation(id=payload.installationId, first_seen_at=now)
        db.add(installation)

    # Device fields are last-write-wins: an OS upgrade or an app update should update the row, not
    # fork it. None is treated as "not reported this time" and leaves the previous value alone,
    # because a feature that went unavailable is not a feature that changed.
    for column, value in (
        ("platform", device.platform),
        ("device_manufacturer", device.manufacturer),
        ("device_model", device.model),
        ("os_version", device.osVersion),
        ("app_version", device.appVersion),
        ("screen_width", device.screenWidth),
        ("screen_height", device.screenHeight),
        ("device_class", device.deviceClass),
        ("locale", device.locale),
        ("timezone", device.timezone),
        ("is_emulator", device.isEmulator),
        ("sdk_version", payload.sdkVersion or device.sdkVersion),
    ):
        if value is not None:
            setattr(installation, column, value)
    if device.screenDensity is not None:
        installation.screen_density = Decimal(str(round(device.screenDensity, 3)))
    installation.last_seen_at = now

    previously_anonymous = installation.user_id is None
    if user is not None and installation.user_id != user.id:
        # A device can change hands, and a shared kiosk changes hands constantly. The installation
        # points at whoever is logged in now; historical rows keep the user they were reported with.
        installation.user_id = user.id
        db.flush()
        if previously_anonymous and settings.retroactive_user_linking:
            _relabel_anonymous_history(db, installation.id, user.id)

    db.flush()
    return installation


def _relabel_anonymous_history(db: DbSession, installation_id: uuid.UUID, user_id: int) -> None:
    """Attribute an installation's pre-login rows to the user who just logged in.

    Off unless `TG_RETROACTIVE_USER_LINKING=true`, and exposed as a switch rather than done
    silently: deciding that yesterday's anonymous behavior belongs to a named person is a privacy
    judgement the integrator has to make, not a database convenience.
    """
    db.execute(
        update(Session)
        .where(Session.installation_id == installation_id, Session.user_id.is_(None))
        .values(user_id=user_id)
    )
    db.execute(
        update(AnalysisResult)
        .where(
            AnalysisResult.installation_id == installation_id,
            AnalysisResult.user_id.is_(None),
        )
        .values(user_id=user_id)
    )


def _upsert_session(
    db: DbSession,
    payload: TelemetryIn,
    installation: Installation,
    user: User | None,
    now: datetime,
) -> Session:
    session = db.get(Session, payload.sessionId)
    if session is None:
        return _create_session(db, payload, installation, user, now)

    if session.installation_id != installation.id:
        # A session id that already belongs to another installation is either a client bug or an
        # attempt to graft one install's history onto another. Neither is something to merge.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="sessionId already belongs to a different installation",
        )
    if user is not None:
        session.user_id = user.id
    return session


def _create_session(
    db: DbSession,
    payload: TelemetryIn,
    installation: Installation,
    user: User | None,
    now: datetime,
) -> Session:
    session = Session(
        id=payload.sessionId,
        installation_id=installation.id,
        user_id=user.id if user else None,
        started_at_client=(
            _epoch_millis_to_dt(payload.sessionStartedAt) if payload.sessionStartedAt else None
        ),
        first_received_at=now,
        last_received_at=now,
        latest_classification=Classification(payload.classification),
        latest_automation_score=_score(payload.analysis.automationScore),
        latest_confidence=_score(payload.analysis.confidence),
        result_count=0,
        context=payload.context,
    )
    db.add(session)
    db.flush()
    return session
