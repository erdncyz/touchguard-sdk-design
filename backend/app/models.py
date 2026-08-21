"""SQLAlchemy 2.0 ORM models.

The table shapes are the ones in `docs/backend.md`. Two things about them are load-bearing rather
than incidental:

* There is **no column for any identifier on the forbidden list** in `docs/privacy.md` — no IMEI,
  no MAC, no advertising id, no serial, no `identifierForVendor`, no location, no phone number.
  Nothing here can store one, so adding one later has to be a conscious `ALTER TABLE` that a
  reviewer sees.
* `received_at` (server clock) and `client_timestamp` (as reported) are separate columns and are
  never reconciled. Client clocks are wrong by accident and on purpose.

Types are written so the same models run on PostgreSQL (production) and SQLite (the fast test
suite): `Uuid` renders as `uuid`/`char(32)`, the JSON columns as `jsonb`/`json`, and the enums as
`varchar` + check constraint rather than a native PG type.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

#: Postgres gets jsonb (indexable, deduplicated keys); SQLite gets plain json.
JSONType = JSON().with_variant(postgresql.JSONB(), "postgresql")
#: SQLite only autoincrements INTEGER PRIMARY KEY, never BIGINT.
PkInt = BigInteger().with_variant(Integer(), "sqlite")
#: Scores are [0,1] with three decimals — the SDK's own reporting precision, no more.
Score = Numeric(4, 3)


class Base(DeclarativeBase):
    pass


class Classification(enum.StrEnum):
    HUMAN = "HUMAN"
    AUTOMATION = "AUTOMATION"
    UNKNOWN = "UNKNOWN"


class PrivacyMode(enum.StrEnum):
    STRICT = "STRICT"
    BALANCED = "BALANCED"


ClassificationEnum = Enum(
    Classification,
    name="classification",
    native_enum=False,
    length=16,
    validate_strings=True,
    values_callable=lambda e: [m.value for m in e],
)
PrivacyModeEnum = Enum(
    PrivacyMode,
    name="privacy_mode",
    native_enum=False,
    length=16,
    validate_strings=True,
    values_callable=lambda e: [m.value for m in e],
)


class User(Base):
    """A host-supplied opaque user id.

    Created on the first ingest that carries a non-null `userId`; anonymous traffic creates no row.
    The SDK contract (§3) is that this is opaque — not an email, phone number or name — and the
    backend keeps that contract by never parsing it, never indexing it for search, and never
    deriving anything from its shape.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(PkInt, primary_key=True, autoincrement=True)
    external_user_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    installations: Mapped[list[Installation]] = relationship(back_populates="user")


class Installation(Base):
    """One install of the host app.

    The primary key *is* the SDK's `installationId`: a random v4 UUID minted on first run and kept
    in app-scoped storage. It identifies an install, not a device and not a person — reinstalling
    produces a different one, by design.
    """

    __tablename__ = "installations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        PkInt, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # The device whitelist from result.schema.json, and nothing else.
    platform: Mapped[str | None] = mapped_column(String(16))
    device_manufacturer: Mapped[str | None] = mapped_column(String(64))
    device_model: Mapped[str | None] = mapped_column(String(64))
    os_version: Mapped[str | None] = mapped_column(String(32))
    app_version: Mapped[str | None] = mapped_column(String(32))
    screen_width: Mapped[int | None] = mapped_column(Integer)
    screen_height: Mapped[int | None] = mapped_column(Integer)
    screen_density: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    device_class: Mapped[str | None] = mapped_column(String(16))
    locale: Mapped[str | None] = mapped_column(String(32))
    timezone: Mapped[str | None] = mapped_column(String(64))
    #: Context, never risk. A simulator is where developers work, not evidence of automation (§50).
    is_emulator: Mapped[bool | None] = mapped_column(Boolean)
    sdk_version: Mapped[str | None] = mapped_column(String(32))

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    user: Mapped[User | None] = relationship(back_populates="installations")


class InstallationKey(Base):
    """The per-installation HMAC key used to authenticate ingest.

    Not shipped in the SDK artifact and not derivable from it (§95): the host app's own
    authenticated backend generates the key, hands it to the app at runtime, and writes this row.
    A compromised key therefore forges one installation's telemetry rather than the fleet's, and
    can be revoked alone.
    """

    __tablename__ = "installation_keys"

    installation_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    #: The shared secret, hex. Verification needs the secret itself, so this cannot be a one-way
    #: hash the way a password would be; treat the table as credential material (restricted role,
    #: encryption at rest) and rotate by overwriting.
    secret: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Session(Base):
    """One SDK session: a foreground run, bounded by inactivity, login change or explicit reset."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    installation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("installations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int | None] = mapped_column(
        PkInt, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    started_at_client: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Denormalized so listing sessions does not need a correlated subquery per row.
    latest_classification: Mapped[Classification] = mapped_column(
        ClassificationEnum, nullable=False
    )
    latest_automation_score: Mapped[Decimal] = mapped_column(Score, nullable=False)
    latest_confidence: Mapped[Decimal] = mapped_column(Score, nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    context: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        Index("ix_sessions_installation_recent", "installation_id", text("last_received_at DESC")),
    )


class AnalysisResult(Base):
    """One classification, as reported. Aggregates only — see the schema comment in `schemas.py`."""

    __tablename__ = "analysis_results"

    id: Mapped[int] = mapped_column(PkInt, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    #: Denormalized so per-installation history does not have to join through sessions.
    installation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("installations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int | None] = mapped_column(
        PkInt, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    classification: Mapped[Classification] = mapped_column(ClassificationEnum, nullable=False)
    classification_reason: Mapped[str | None] = mapped_column(String(32))
    automation_score: Mapped[Decimal] = mapped_column(Score, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Score, nullable=False)
    gesture_count: Mapped[int] = mapped_column(Integer, nullable=False)
    total_gestures_observed: Mapped[int | None] = mapped_column(Integer)

    #: BALANCED mode only. Five irreversible risk values plus availability; nothing in here can
    #: reconstruct a gesture.
    signals: Mapped[dict | None] = mapped_column(JSONType)
    gesture_type_counts: Mapped[dict | None] = mapped_column(JSONType)
    context_flags: Mapped[dict | None] = mapped_column(JSONType)

    privacy_mode: Mapped[PrivacyMode] = mapped_column(PrivacyModeEnum, nullable=False)
    spec_version: Mapped[int | None] = mapped_column(Integer)
    model_version: Mapped[str | None] = mapped_column(String(32))
    sdk_version: Mapped[str | None] = mapped_column(String(32))
    action: Mapped[str | None] = mapped_column(String(64))
    context: Mapped[str | None] = mapped_column(String(32))

    #: As reported by the client. Untrusted, never used for analytics, retained only so that a
    #: large skew against received_at is itself visible.
    client_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: Server clock. The authority for every query.
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    #: SHA-256 of the accepted body. Present so that a repeat of an idempotency key carrying a
    #: *different* body can be answered with 409 instead of being silently swallowed.
    body_sha256: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint("automation_score >= 0 AND automation_score <= 1", name="ck_score_unit"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_confidence_unit"),
        CheckConstraint("gesture_count >= 0", name="ck_gesture_count_nonneg"),
        Index("ix_results_installation_recent", "installation_id", text("received_at DESC")),
        Index("ix_results_user_recent", "user_id", text("received_at DESC")),
        Index("ix_results_classification_recent", "classification", text("received_at DESC")),
        Index("ix_results_session", "session_id"),
    )


class RequestNonce(Base):
    """Seen nonces, for replay rejection.

    Rows outlive the replay window (`nonce_ttl_seconds` > `replay_window_seconds`) and are then
    evicted, so the table stays proportional to traffic in one window rather than to all history.
    """

    __tablename__ = "request_nonces"

    nonce: Mapped[str] = mapped_column(String(128), primary_key=True)
    installation_id: Mapped[uuid.UUID] = mapped_column(Uuid(), nullable=False)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )


__all__ = [
    "AnalysisResult",
    "Base",
    "Classification",
    "Installation",
    "InstallationKey",
    "PrivacyMode",
    "RequestNonce",
    "Session",
    "User",
]
