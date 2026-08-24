"""The ingest service: turn one accepted envelope into rows.

Everything here is written to be safely retried. Mobile clients report over networks that drop
responses after the write has already landed, so "the same report twice" is the normal case, not the
exceptional one: `Idempotency-Key` collapses it, and the upserts are last-write-wins rather than
insert-only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session as DbSession

from .config import Settings
from .models import AnalysisResult, Classification, Installation, PrivacyMode, Session, User
from .schemas import TelemetryIn

# How far back the client clock is believed when it says a report is out of order. Long enough to
# cover any plausible overlap between two reports in flight, short enough that a device whose clock
# is simply wrong cannot pin its attribution for more than one quiet interval.
IDENTITY_REORDER_WINDOW = timedelta(minutes=5)

def _epoch_millis_to_dt(millis: int) -> datetime:
    return datetime.fromtimestamp(millis / 1000.0, tz=UTC)

def _as_utc(value: datetime) -> datetime:
    """SQLite hands back what it was given, so a stored timestamp may come out naive."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

def _score(value: float) -> Decimal:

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
    # Read before the write below overwrites it: how recently this device was heard from decides
    # whether an out-of-order report is worth suspecting. See `_identity_is_out_of_order`.
    last_heard_from = installation.last_seen_at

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
    out_of_order = _identity_is_out_of_order(
        db, installation, payload, last_heard_from=last_heard_from, now=now
    )
    if out_of_order:
        # Keep the attribution the newer report established. The row itself is still stored with the
        # user it was reported with; only "who is on this device *now*" is left alone.
        pass
    elif user is None:
        # A report with no userId is a logged-out one: `clearUser()` keeps the installation
        # reporting, so the row survives, but nobody is signed in on it any more. Leaving the old
        # pointer here would keep the device listed under a person who has left it, and would hide
        # it from `/v1/installations?identity=anonymous` — the one list that is supposed to show it.
        # Sessions and results keep their own attribution, so no history is lost by clearing this.
        installation.user_id = None
    elif installation.user_id != user.id:

        installation.user_id = user.id
        db.flush()
        if previously_anonymous and settings.retroactive_user_linking:
            _relabel_anonymous_history(db, installation.id, user.id)

    db.flush()
    return installation

def _identity_is_out_of_order(
    db: DbSession,
    installation: Installation,
    payload: TelemetryIn,
    *,
    last_heard_from: datetime | None,
    now: datetime,
) -> bool:
    """True when this report describes an identity the installation has already moved past.

    Attribution is last-write-wins, and "last" has meant last to *arrive*. Two reports can be in
    flight at the same time — the gesture that tapped "log out", and the logout itself — and nothing
    orders them: they are separate requests, authenticated and written by separate threads. Losing
    that race leaves the console showing a device as signed in by someone who has just signed out,
    and it stays wrong until some later report happens to correct it, which for a person who has
    stopped touching the screen is never.

    So the order is taken from the client clock, which is the only clock that observed both reports
    being made. It is not trusted for anything else — every row still carries the server's
    `received_at` — and it cannot deadlock attribution: a device whose clock has jumped backwards
    takes over again as soon as the newest report on record is older than
    [IDENTITY_REORDER_WINDOW]. Equal timestamps fall through to last-write-wins, which is all that
    can be said about two reports made in the same millisecond.
    """
    if last_heard_from is None:
        return False
    if now - _as_utc(last_heard_from) > IDENTITY_REORDER_WINDOW:
        return False

    newest = db.scalar(
        select(func.max(AnalysisResult.client_timestamp)).where(
            AnalysisResult.installation_id == installation.id
        )
    )
    if newest is None:
        return False
    return _epoch_millis_to_dt(payload.clientTimestamp) < _as_utc(newest)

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
