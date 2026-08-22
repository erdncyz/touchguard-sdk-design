"""Read endpoints.

These exist to answer the product question — *which user, on which installation, in which session,
behaved like a human or like automation?* — and to feed the integrator's own risk engine. They are
not a risk engine themselves: nothing here decides anything, because only the integrator knows what
a `0.73` should cost.

**They are unauthenticated.** Anyone who can reach this address can read every user's behavioral
history and issue the one write below (`DELETE /v1/users/{id}`, cascading erasure). That is a
deliberate deployment choice — the console at `/ui` is meant to open from a URL and nothing else,
the same posture as self-enrollment — and it means reachability *is* the access control: bind this
to a network you trust, or put a proxy in front of it.

Everything is ordered and filtered by `received_at`, the server clock. `client_timestamp` is
returned for inspection (as `clockSkewSeconds`) but never used to sort or window, because it is a
number the client chose.
"""

from __future__ import annotations

import base64
import binascii
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session as DbSession

from ..config import Settings, get_settings
from ..db import get_db
from ..models import AnalysisResult, Classification, Installation, Session, User
from ..schemas import (
    ClassificationCounts,
    DeletionReceipt,
    InstallationDeletionReceipt,
    InstallationDetail,
    InstallationOut,
    InstallationPage,
    InstallationSummary,
    ResultOut,
    ScoreBucket,
    SessionDetail,
    SessionOut,
    StatsSummary,
    UserDetail,
    UserOut,
    UserPage,
)

router = APIRouter(tags=["read"])

MAX_LIMIT = 200


# --------------------------------------------------------------------------------------------
# Serialization helpers
# --------------------------------------------------------------------------------------------


def _f(value: Decimal | float | None) -> float | None:
    return float(value) if value is not None else None


def _session_out(
    session: Session,
    external_user_id: str | None,
    gestures: int = 0,
    counts: ClassificationCounts | None = None,
) -> SessionOut:
    return SessionOut(
        id=session.id,
        installationId=session.installation_id,
        userId=external_user_id,
        startedAtClient=session.started_at_client,
        firstReceivedAt=session.first_received_at,
        lastReceivedAt=session.last_received_at,
        latestClassification=session.latest_classification.value,
        latestAutomationScore=float(session.latest_automation_score),
        latestConfidence=float(session.latest_confidence),
        resultCount=session.result_count,
        context=session.context,
        gestureCount=gestures,
        counts=counts or ClassificationCounts(),
    )


def _sessions_out(db: DbSession, sessions: list[Session], external_user_id: str | None) -> list[SessionOut]:
    """Serialize a list of sessions, with their gesture totals and verdict tallies.

    Two grouped queries for the whole list rather than two per session: these are drawn as table
    rows, and a per-row query is how a twenty-row page becomes forty round trips.
    """
    if not sessions:
        return []

    ids = [s.id for s in sessions]
    gestures = dict(
        db.execute(
            select(AnalysisResult.session_id, func.max(AnalysisResult.gesture_count))
            .where(AnalysisResult.session_id.in_(ids))
            .group_by(AnalysisResult.session_id)
        ).all()
    )
    counts: dict[uuid.UUID, list[tuple[Classification, int]]] = {}
    for session_id, cls, total in db.execute(
        select(AnalysisResult.session_id, AnalysisResult.classification, func.count())
        .where(AnalysisResult.session_id.in_(ids))
        .group_by(AnalysisResult.session_id, AnalysisResult.classification)
    ):
        counts.setdefault(session_id, []).append((cls, total))

    return [
        _session_out(s, external_user_id, gestures.get(s.id) or 0, _counts(counts.get(s.id, [])))
        for s in sessions
    ]


def _gestures_by_installation(db: DbSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Gestures per installation: the per-session maxima, added up.

    A report re-states the whole in-memory gesture window, so `SUM(gesture_count)` over results
    would count one tap once per report — a number that grows while nobody touches anything. The
    max within a session is the honest figure, and those *are* additive across sessions because the
    window is cleared when a session rotates.
    """
    if not ids:
        return {}

    per_session = (
        select(
            AnalysisResult.installation_id.label("installation_id"),
            func.max(AnalysisResult.gesture_count).label("gestures"),
        )
        .where(AnalysisResult.installation_id.in_(ids))
        .group_by(AnalysisResult.installation_id, AnalysisResult.session_id)
        .subquery()
    )
    return dict(
        db.execute(
            select(per_session.c.installation_id, func.sum(per_session.c.gestures)).group_by(
                per_session.c.installation_id
            )
        ).all()
    )


def _result_out(row: AnalysisResult, external_user_id: str | None) -> ResultOut:
    return ResultOut(
        id=row.id,
        sessionId=row.session_id,
        installationId=row.installation_id,
        userId=external_user_id,
        classification=row.classification.value,
        classificationReason=row.classification_reason,
        automationScore=float(row.automation_score),
        confidence=float(row.confidence),
        gestureCount=row.gesture_count,
        action=row.action,
        context=row.context,
        privacyMode=row.privacy_mode.value,
        specVersion=row.spec_version,
        modelVersion=row.model_version,
        sdkVersion=row.sdk_version,
        signals=row.signals,
        gestureTypeCounts=row.gesture_type_counts,
        contextFlags=row.context_flags,
        clientTimestamp=row.client_timestamp,
        receivedAt=row.received_at,
        clockSkewSeconds=(row.client_timestamp - row.received_at).total_seconds(),
    )


def _installation_out(row: Installation, external_user_id: str | None) -> InstallationOut:
    return InstallationOut(
        id=row.id,
        userId=external_user_id,
        platform=row.platform,
        manufacturer=row.device_manufacturer,
        model=row.device_model,
        osVersion=row.os_version,
        appVersion=row.app_version,
        screenWidth=row.screen_width,
        screenHeight=row.screen_height,
        screenDensity=_f(row.screen_density),
        deviceClass=row.device_class,
        locale=row.locale,
        timezone=row.timezone,
        isEmulator=row.is_emulator,
        sdkVersion=row.sdk_version,
        firstSeenAt=row.first_seen_at,
        lastSeenAt=row.last_seen_at,
    )


def _counts(rows: list[tuple[Classification, int]]) -> ClassificationCounts:
    counts = ClassificationCounts()
    for classification, total in rows:
        setattr(counts, classification.value, total)
    return counts


def _encode_cursor(last_seen: datetime, user_id: int) -> str:
    return base64.urlsafe_b64encode(f"{last_seen.isoformat()}|{user_id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        stamp, ident = raw.rsplit("|", 1)
        return datetime.fromisoformat(stamp), int(ident)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="malformed cursor") from exc


def _encode_installation_cursor(last_seen: datetime, installation_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{last_seen.isoformat()}|{installation_id}".encode()).decode()


def _decode_installation_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        stamp, ident = raw.rsplit("|", 1)
        return datetime.fromisoformat(stamp), uuid.UUID(ident)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="malformed cursor") from exc


def _resolve_user(db: DbSession, external_user_id: str) -> User:
    user = db.scalar(select(User).where(User.external_user_id == external_user_id))
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="unknown user")
    return user


# --------------------------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------------------------


@router.get("/users", response_model=UserPage, summary="List users with classification counts")
def list_users(
    db: DbSession = Depends(get_db),
    classification: Classification | None = Query(
        default=None, description="only users with at least one result of this classification"
    ),
    since: datetime | None = Query(default=None, description="server-side received_at lower bound"),
    limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
    cursor: str | None = Query(default=None),
) -> UserPage:
    stmt = select(User).order_by(User.last_seen_at.desc(), User.id.desc())

    if classification is not None or since is not None:
        matching = select(AnalysisResult.user_id).where(AnalysisResult.user_id.is_not(None))
        if classification is not None:
            matching = matching.where(AnalysisResult.classification == classification)
        if since is not None:
            matching = matching.where(AnalysisResult.received_at >= since)
        stmt = stmt.where(User.id.in_(matching.distinct()))

    if cursor is not None:
        # Keyset, not offset: a page cannot skip or repeat a row because new results are being
        # ingested underneath the caller.
        last_seen, last_id = _decode_cursor(cursor)
        stmt = stmt.where(
            (User.last_seen_at < last_seen)
            | ((User.last_seen_at == last_seen) & (User.id < last_id))
        )

    users = list(db.scalars(stmt.limit(limit + 1)))
    has_more = len(users) > limit
    users = users[:limit]
    if not users:
        return UserPage(items=[], nextCursor=None)

    ids = [u.id for u in users]
    counts_by_user: dict[int, list[tuple[Classification, int]]] = {}
    for user_id, cls, total in db.execute(
        select(AnalysisResult.user_id, AnalysisResult.classification, func.count())
        .where(AnalysisResult.user_id.in_(ids))
        .group_by(AnalysisResult.user_id, AnalysisResult.classification)
    ):
        counts_by_user.setdefault(user_id, []).append((cls, total))

    installs = dict(
        db.execute(
            select(Installation.user_id, func.count())
            .where(Installation.user_id.in_(ids))
            .group_by(Installation.user_id)
        ).all()
    )

    items = [
        UserOut(
            externalUserId=u.external_user_id,
            firstSeenAt=u.first_seen_at,
            lastSeenAt=u.last_seen_at,
            installationCount=installs.get(u.id, 0),
            counts=_counts(counts_by_user.get(u.id, [])),
        )
        for u in users
    ]
    next_cursor = _encode_cursor(users[-1].last_seen_at, users[-1].id) if has_more else None
    return UserPage(items=items, nextCursor=next_cursor)


@router.get("/users/{external_user_id}", response_model=UserDetail, summary="One user in detail")
def get_user(
    external_user_id: str,
    db: DbSession = Depends(get_db),
    sessionLimit: int = Query(default=20, ge=1, le=MAX_LIMIT),
) -> UserDetail:
    user = _resolve_user(db, external_user_id)

    installations = list(
        db.scalars(
            select(Installation)
            .where(Installation.user_id == user.id)
            .order_by(Installation.last_seen_at.desc())
        )
    )
    sessions = list(
        db.scalars(
            select(Session)
            .where(Session.user_id == user.id)
            .order_by(Session.last_received_at.desc())
            .limit(sessionLimit)
        )
    )
    counts = db.execute(
        select(AnalysisResult.classification, func.count())
        .where(AnalysisResult.user_id == user.id)
        .group_by(AnalysisResult.classification)
    ).all()

    return UserDetail(
        user=UserOut(
            externalUserId=user.external_user_id,
            firstSeenAt=user.first_seen_at,
            lastSeenAt=user.last_seen_at,
            installationCount=len(installations),
            counts=_counts(counts),
        ),
        installations=[_installation_out(i, user.external_user_id) for i in installations],
        recentSessions=_sessions_out(db, sessions, user.external_user_id),
    )


@router.delete(
    "/users/{external_user_id}",
    response_model=DeletionReceipt,
    summary="Erase a user and everything attributed to them",
)
def delete_user(external_user_id: str, db: DbSession = Depends(get_db)) -> DeletionReceipt:
    """Cascading erasure, for a GDPR/KVKK deletion request.

    Results and sessions attributed to the user are deleted outright. Installations are *detached*
    rather than deleted: the installation id is a random UUID that belongs to an app install, not to
    the person, and a later anonymous session from the same install is not the deleted user's data.
    """
    user = _resolve_user(db, external_user_id)

    deleted_results = db.execute(
        delete(AnalysisResult).where(AnalysisResult.user_id == user.id)
    ).rowcount
    deleted_sessions = db.execute(delete(Session).where(Session.user_id == user.id)).rowcount
    detached = db.execute(
        update(Installation).where(Installation.user_id == user.id).values(user_id=None)
    ).rowcount
    db.delete(user)
    db.flush()

    return DeletionReceipt(
        externalUserId=external_user_id,
        deletedResults=deleted_results or 0,
        deletedSessions=deleted_sessions or 0,
        detachedInstallations=detached or 0,
    )


# --------------------------------------------------------------------------------------------
# Installations and sessions
# --------------------------------------------------------------------------------------------


@router.get(
    "/installations",
    response_model=InstallationPage,
    summary="List installations, including ones with no user attached",
)
def list_installations(
    db: DbSession = Depends(get_db),
    identity: Literal["any", "anonymous", "identified"] = Query(
        default="any",
        description=(
            "'anonymous' keeps only installations with no user attached — the logged-out traffic "
            "that cannot appear in /v1/users at all"
        ),
    ),
    classification: Classification | None = Query(
        default=None, description="only installations with at least one result of this class"
    ),
    since: datetime | None = Query(default=None, description="server-side received_at lower bound"),
    limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
    cursor: str | None = Query(default=None),
) -> InstallationPage:
    """The fleet by device, not by person.

    `/v1/users` can only show behavior that was attributed to a user id, so a logged-out session is
    invisible there — not missing, unattributable. This is the list that shows it: an installation
    keeps reporting after `clearUser()`, with `userId` null, and stays the same row when the same
    person logs back in.
    """
    stmt = select(Installation).order_by(Installation.last_seen_at.desc(), Installation.id.desc())

    if identity == "anonymous":
        stmt = stmt.where(Installation.user_id.is_(None))
    elif identity == "identified":
        stmt = stmt.where(Installation.user_id.is_not(None))

    if classification is not None or since is not None:
        matching = select(AnalysisResult.installation_id)
        if classification is not None:
            matching = matching.where(AnalysisResult.classification == classification)
        if since is not None:
            matching = matching.where(AnalysisResult.received_at >= since)
        stmt = stmt.where(Installation.id.in_(matching.distinct()))

    if cursor is not None:
        last_seen, last_id = _decode_installation_cursor(cursor)
        stmt = stmt.where(
            (Installation.last_seen_at < last_seen)
            | ((Installation.last_seen_at == last_seen) & (Installation.id < last_id))
        )

    installations = list(db.scalars(stmt.limit(limit + 1)))
    has_more = len(installations) > limit
    installations = installations[:limit]
    if not installations:
        return InstallationPage(items=[], nextCursor=None)

    ids = [i.id for i in installations]
    counts_by_install: dict[uuid.UUID, list[tuple[Classification, int]]] = {}
    for installation_id, cls, total in db.execute(
        select(AnalysisResult.installation_id, AnalysisResult.classification, func.count())
        .where(AnalysisResult.installation_id.in_(ids))
        .group_by(AnalysisResult.installation_id, AnalysisResult.classification)
    ):
        counts_by_install.setdefault(installation_id, []).append((cls, total))

    sessions = dict(
        db.execute(
            select(Session.installation_id, func.count())
            .where(Session.installation_id.in_(ids))
            .group_by(Session.installation_id)
        ).all()
    )
    gestures = _gestures_by_installation(db, ids)

    # One query for the whole page's user ids, rather than one per row.
    externals = dict(
        db.execute(
            select(User.id, User.external_user_id).where(
                User.id.in_({i.user_id for i in installations if i.user_id is not None})
            )
        ).all()
    )

    items = []
    for installation in installations:
        counts = _counts(counts_by_install.get(installation.id, []))
        items.append(
            InstallationSummary(
                **_installation_out(installation, externals.get(installation.user_id)).model_dump(),
                counts=counts,
                resultCount=counts.HUMAN + counts.AUTOMATION + counts.UNKNOWN,
                sessionCount=sessions.get(installation.id, 0),
                gestureCount=gestures.get(installation.id) or 0,
            )
        )
    next_cursor = (
        _encode_installation_cursor(installations[-1].last_seen_at, installations[-1].id)
        if has_more
        else None
    )
    return InstallationPage(items=items, nextCursor=next_cursor)


@router.get(
    "/installations/{installation_id}",
    response_model=InstallationDetail,
    summary="One installation: device whitelist, sessions, score history",
)
def get_installation(
    installation_id: uuid.UUID,
    db: DbSession = Depends(get_db),
    sessionLimit: int = Query(default=20, ge=1, le=MAX_LIMIT),
    resultLimit: int = Query(default=50, ge=1, le=MAX_LIMIT),
) -> InstallationDetail:
    installation = db.get(Installation, installation_id)
    if installation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="unknown installation")

    external = (
        db.scalar(select(User.external_user_id).where(User.id == installation.user_id))
        if installation.user_id
        else None
    )
    sessions = list(
        db.scalars(
            select(Session)
            .where(Session.installation_id == installation_id)
            .order_by(Session.last_received_at.desc())
            .limit(sessionLimit)
        )
    )
    results = list(
        db.scalars(
            select(AnalysisResult)
            .where(AnalysisResult.installation_id == installation_id)
            .order_by(AnalysisResult.received_at.desc(), AnalysisResult.id.desc())
            .limit(resultLimit)
        )
    )
    counts = db.execute(
        select(AnalysisResult.classification, func.count())
        .where(AnalysisResult.installation_id == installation_id)
        .group_by(AnalysisResult.classification)
    ).all()

    return InstallationDetail(
        installation=_installation_out(installation, external),
        counts=_counts(counts),
        sessions=_sessions_out(db, sessions, external),
        recentResults=[_result_out(r, external) for r in results],
    )


@router.delete(
    "/installations/{installation_id}",
    response_model=InstallationDeletionReceipt,
    summary="Erase one device's history",
)
def delete_installation(
    installation_id: uuid.UUID, db: DbSession = Depends(get_db)
) -> InstallationDeletionReceipt:
    """Erase one install: its results, its sessions, and the device row itself.

    The companion to `DELETE /v1/users/{id}`, and needed because that one cannot reach everything.
    A logged-out install has no user id to delete by — it is behavior attributable to nobody — so
    without this endpoint the only way to clear a test device or a stale demo row is a database
    session. Erasing by device is also the narrower operation of the two: it touches one install and
    nothing else, where erasing a user reaches across every device they signed into.

    Two things are deliberately *not* deleted:

    - **The ingest key.** It lives in `installation_keys`, which has no foreign key here, so this
      erasure cannot re-open enrollment for an install that already has a key or has been revoked
      (`POST /v1/installations/{id}/enroll` still answers `409`). Data deletion must not be a way
      around revocation. The visible consequence: an app that is still installed reports again within
      seconds and reappears as a device with no history.
    - **The user row**, when one is attached. Erasing a device is not a subject-access request, and
      the person may have other devices; `DELETE /v1/users/{id}` is the operation that means "erase
      this person".
    """
    installation = db.get(Installation, installation_id)
    if installation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="unknown installation")

    deleted_results = db.execute(
        delete(AnalysisResult).where(AnalysisResult.installation_id == installation_id)
    ).rowcount
    deleted_sessions = db.execute(
        delete(Session).where(Session.installation_id == installation_id)
    ).rowcount
    db.delete(installation)
    db.flush()

    return InstallationDeletionReceipt(
        installationId=installation_id,
        deletedResults=deleted_results or 0,
        deletedSessions=deleted_sessions or 0,
        ingestKeyRetained=True,
    )


@router.get("/sessions/{session_id}", response_model=SessionDetail, summary="One session in detail")
def get_session(
    session_id: uuid.UUID,
    db: DbSession = Depends(get_db),
    resultLimit: int = Query(default=200, ge=1, le=1000),
) -> SessionDetail:
    session = db.get(Session, session_id)
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="unknown session")

    external = (
        db.scalar(select(User.external_user_id).where(User.id == session.user_id))
        if session.user_id
        else None
    )
    results = list(
        db.scalars(
            select(AnalysisResult)
            .where(AnalysisResult.session_id == session_id)
            .order_by(AnalysisResult.received_at.asc(), AnalysisResult.id.asc())
            .limit(resultLimit)
        )
    )
    return SessionDetail(
        session=_sessions_out(db, [session], external)[0],
        results=[_result_out(r, external) for r in results],
    )


# --------------------------------------------------------------------------------------------
# Aggregates
# --------------------------------------------------------------------------------------------


@router.get("/stats/summary", response_model=StatsSummary, summary="Fleet-level distribution")
def stats_summary(
    db: DbSession = Depends(get_db),
    since: datetime | None = Query(default=None),
    settings: Settings = Depends(get_settings),
) -> StatsSummary:
    """Distributions, not verdicts.

    The histogram is the useful part: a fleet of real users produces a broad, low hump, and a fleet
    salted with automation produces a second cluster up against 1.0. That shape is much harder for a
    patched client to forge convincingly than any single report is (see `docs/backend.md`).
    """
    del settings  # documented dependency; no setting affects this response

    where = [AnalysisResult.received_at >= since] if since else []

    counts = db.execute(
        select(AnalysisResult.classification, func.count())
        .where(*where)
        .group_by(AnalysisResult.classification)
    ).all()
    by_class = _counts(counts)
    total = by_class.HUMAN + by_class.AUTOMATION + by_class.UNKNOWN

    unique_installations = (
        db.scalar(select(func.count(func.distinct(AnalysisResult.installation_id))).where(*where))
        or 0
    )
    unique_users = (
        db.scalar(
            select(func.count(func.distinct(AnalysisResult.user_id))).where(
                *where, AnalysisResult.user_id.is_not(None)
            )
        )
        or 0
    )

    # Gestures across the fleet: per-session maxima added up, for the reason in
    # `_gestures_by_installation`. This is the "how many taps has anyone made" number, and it is the
    # only tap figure the stored data can honestly produce.
    per_session_gestures = (
        select(func.max(AnalysisResult.gesture_count).label("gestures"))
        .where(*where)
        .group_by(AnalysisResult.session_id)
        .subquery()
    )
    total_gestures = (
        db.scalar(select(func.coalesce(func.sum(per_session_gestures.c.gestures), 0))) or 0
    )

    # Ten 0.1-wide buckets. Grouped by score in SQL — the scores are quantized to three decimals,
    # so the number of distinct values is bounded and the individual rows never come back.
    histogram = [0] * 10
    for score, count in db.execute(
        select(AnalysisResult.automation_score, func.count())
        .where(*where)
        .group_by(AnalysisResult.automation_score)
    ):
        histogram[min(9, int(float(score) * 10))] += count

    # Reported so an operator can see how much of the fleet is using an accessibility service —
    # it is context for interpreting the rest of the numbers, never a risk input (§49).
    accessibility_sessions = (
        db.scalar(
            select(func.count(func.distinct(AnalysisResult.session_id))).where(
                *where,
                AnalysisResult.context_flags["accessibilityActive"].as_boolean().is_(True),
            )
        )
        or 0
    )
    emulator_installations = (
        db.scalar(
            select(func.count()).select_from(Installation).where(Installation.is_emulator.is_(True))
        )
        or 0
    )

    return StatsSummary(
        since=since.astimezone(UTC) if since else None,
        totalResults=total,
        counts=by_class,
        automationRate=(by_class.AUTOMATION / total) if total else 0.0,
        uniqueInstallations=unique_installations,
        uniqueUsers=unique_users,
        totalGestures=total_gestures,
        scoreHistogram=[
            ScoreBucket(**{"from": i / 10, "to": (i + 1) / 10, "count": histogram[i]})
            for i in range(10)
        ],
        accessibilitySessions=accessibility_sessions,
        emulatorInstallations=emulator_installations,
    )
