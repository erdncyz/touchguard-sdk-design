"""Pydantic v2 models for the wire format.

The ingest models mirror `shared/schemas/telemetry.schema.json` field for field, including its
`additionalProperties: false` — every model here is `extra="forbid"`. That strictness *is* the
privacy guarantee in executable form: if the schema says raw coordinates are not part of the
envelope, then a payload carrying an `x` array has to be rejected rather than quietly stored in a
column nobody reads. A permissive parser would make the guarantee advisory.

Nothing in this file can express a raw touch: no coordinate, no pressure sample, no timestamp
series, no path. `test_privacy.py` asserts that against the model fields rather than trusting this
paragraph.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

Score = Annotated[float, Field(ge=0.0, le=1.0)]


def _assume_utc(value: datetime) -> datetime:
    """Attach UTC to a naive timestamp.

    Every timestamp stored is UTC by construction, but SQLite has no timezone-aware column type, so
    a value read back from it is naive while the same value from Postgres is aware. Without this the
    serialized form would differ by dialect — `...661804` against `...661804Z` — and a client would
    have to cope with both.
    """
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


#: Timestamps on the way out. Always UTC, always marked as such.
Utc = Annotated[datetime, AfterValidator(_assume_utc)]

GESTURE_TYPES = frozenset(
    {"TAP", "DOUBLE_TAP", "LONG_PRESS", "SWIPE", "DRAG", "SCROLL", "MULTI_TOUCH", "UNKNOWN"}
)
CLASSIFICATION_REASONS = frozenset(
    {
        "INSUFFICIENT_DATA",
        "NO_SIGNALS",
        "LOW_CONFIDENCE",
        "INDETERMINATE",
        "SCORE_HUMAN",
        "SCORE_AUTOMATION",
    }
)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --------------------------------------------------------------------------------------------
# Ingest
# --------------------------------------------------------------------------------------------


class DeviceInfoIn(Strict):
    """The §12 whitelist. Every field is optional except `platform`, because a feature the OS did
    not report must be expressible as absent — and absence must never look like guilt (§31)."""

    platform: Literal["android", "ios"]
    manufacturer: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=64)
    osVersion: str | None = Field(default=None, max_length=32)
    appVersion: str | None = Field(default=None, max_length=32)
    appBuild: str | None = Field(default=None, max_length=32)
    sdkVersion: str | None = Field(default=None, max_length=32)
    screenWidth: int | None = Field(default=None, ge=0, le=100_000)
    screenHeight: int | None = Field(default=None, ge=0, le=100_000)
    screenDensity: float | None = Field(default=None, ge=0, le=100)
    refreshRate: float | None = Field(default=None, ge=0, le=1000)
    locale: str | None = Field(default=None, max_length=32)
    timezone: str | None = Field(default=None, max_length=64)
    deviceClass: str | None = Field(default=None, max_length=16)
    isEmulator: bool | None = None


class SignalIn(Strict):
    value: Score | None = None
    availability: Literal["AVAILABLE", "UNAVAILABLE", "UNKNOWN"]

    @model_validator(mode="after")
    def _value_matches_availability(self) -> SignalIn:
        # An AVAILABLE signal with no value is incoherent, and an UNAVAILABLE one carrying a value
        # is worse: it is a number the engine never computed.
        if self.availability == "AVAILABLE" and self.value is None:
            raise ValueError("an AVAILABLE signal must carry a value")
        if self.availability != "AVAILABLE" and self.value is not None:
            raise ValueError(f"a {self.availability} signal must not carry a value")
        return self


class SignalsIn(Strict):
    timing: SignalIn | None = None
    repetition: SignalIn | None = None
    trajectory: SignalIn | None = None
    coordinate: SignalIn | None = None
    environment: SignalIn | None = None


class AnalysisIn(Strict):
    automationScore: Score
    confidence: Score
    gestureCount: int = Field(ge=0, le=1_000_000)
    totalGesturesObserved: int | None = Field(default=None, ge=0)
    classificationReason: str | None = None

    @field_validator("classificationReason")
    @classmethod
    def _known_reason(cls, v: str | None) -> str | None:
        if v is not None and v not in CLASSIFICATION_REASONS:
            raise ValueError(f"unknown classificationReason: {v}")
        return v


class ContextFlagsIn(Strict):
    isEmulator: bool | None = None
    #: Transmitted so an integrator can apply its own policy — never so the score can be raised.
    #: An accessibility user is a real person using the OS as intended (§49).
    accessibilityActive: bool | None = None
    pressureCapable: bool | None = None
    areaCapable: bool | None = None


class TelemetryIn(Strict):
    """Body of `POST /v1/results`."""

    schemaVersion: Literal[1]
    installationId: uuid.UUID
    sessionId: uuid.UUID
    device: DeviceInfoIn
    classification: Literal["HUMAN", "AUTOMATION", "UNKNOWN"]
    clientTimestamp: int = Field(ge=0)
    privacyMode: Literal["STRICT", "BALANCED"]

    userId: str | None = Field(default=None, max_length=128)
    sessionStartedAt: int | None = Field(default=None, ge=0)
    context: str | None = Field(default=None, max_length=32)
    action: str | None = Field(default=None, max_length=64)
    sdkVersion: str | None = Field(default=None, max_length=32)
    modelVersion: str | None = Field(default=None, max_length=32)
    specVersion: int | None = Field(default=None, ge=0)
    analysis: AnalysisIn
    signals: SignalsIn | None = None
    gestureTypeCounts: dict[str, int] | None = None
    contextFlags: ContextFlagsIn | None = None

    @field_validator("userId")
    @classmethod
    def _non_blank_user(cls, v: str | None) -> str | None:
        # A blank string is not an anonymous session; it is a bug in the integration that would
        # otherwise create a user row keyed on "".
        if v is not None and not v.strip():
            raise ValueError("userId must be null for anonymous traffic, not blank")
        return v

    @field_validator("gestureTypeCounts")
    @classmethod
    def _known_gesture_types(cls, v: dict[str, int] | None) -> dict[str, int] | None:
        if v is None:
            return None
        for name, count in v.items():
            if name not in GESTURE_TYPES:
                raise ValueError(f"unknown gesture type: {name}")
            if count < 0:
                raise ValueError(f"negative count for {name}")
        return v

    @model_validator(mode="after")
    def _strict_mode_carries_no_behavioral_detail(self) -> TelemetryIn:
        # Claiming STRICT while sending per-signal detail is a contradiction, and the server is the
        # only place it can be caught — a patched client will claim whatever it likes. Rejecting is
        # the safe direction: the data never lands.
        if self.privacyMode == "STRICT":
            offenders = [
                name
                for name in ("signals", "gestureTypeCounts", "contextFlags")
                if getattr(self, name) is not None
            ]
            if offenders:
                raise ValueError("privacyMode STRICT must not carry " + ", ".join(offenders))
        return self


class IngestAccepted(BaseModel):
    """The ingest response.

    Deliberately says nothing about risk. Echoing "you were classified as automation" back to the
    client hands an attacker a free oracle to tune against (§52); the verdict travels to the
    integrator's risk engine, not back down the pipe.
    """

    status: Literal["accepted"] = "accepted"
    receivedAt: Utc


# --------------------------------------------------------------------------------------------
# Provisioning models
# --------------------------------------------------------------------------------------------


class IngestKeyIssued(BaseModel):
    """One of the two responses that ever contain a secret (the other is ``IngestKeyEnrolled``).

    `secret` is shown once per issue. The row stores it — HMAC verification needs the key itself, so
    it cannot be a one-way hash — but no read endpoint returns it, and the integrator's backend is
    expected to forward it to the one installation it was minted for and keep no copy.
    """

    installationId: uuid.UUID
    secret: str
    issuedAt: Utc
    #: True when this replaced an existing key, which stopped working the moment this was issued.
    rotated: bool


class IngestKeyEnrolled(BaseModel):
    """What a self-enrolling installation gets back — deliberately not ``IngestKeyIssued``.

    No `rotated` field, because self-enrollment never rotates: it refuses an installation that
    already has a key rather than replacing it (see `routers/enroll.py`). A field that could only
    ever be `false` would invite a caller to handle a case that cannot happen.
    """

    installationId: uuid.UUID
    secret: str
    issuedAt: Utc


class IngestKeyRevoked(BaseModel):
    installationId: uuid.UUID
    revokedAt: Utc


# --------------------------------------------------------------------------------------------
# Read models
# --------------------------------------------------------------------------------------------


class ClassificationCounts(BaseModel):
    HUMAN: int = 0
    AUTOMATION: int = 0
    UNKNOWN: int = 0


class SessionOut(BaseModel):
    id: uuid.UUID
    installationId: uuid.UUID
    userId: str | None
    startedAtClient: Utc | None
    firstReceivedAt: Utc
    lastReceivedAt: Utc
    latestClassification: str
    latestAutomationScore: float
    latestConfidence: float
    resultCount: int
    context: str | None
    #: How many gestures this session was ever seen holding — the largest `gestureCount` of any of
    #: its analyses, not a sum: every report re-states the whole in-memory window, so adding them up
    #: would count the same taps once per report. It therefore stops rising at the SDK's
    #: `maxGestureHistory` (100 by default), which is a memory bound, not a measurement of the
    #: person. `resultCount` above is analyses, which is a different number and easy to confuse.
    gestureCount: int = 0
    #: The session's own verdict tally, so a row can say "5 human, 0 automation" without fetching
    #: every analysis in it.
    counts: ClassificationCounts = ClassificationCounts()


class ResultOut(BaseModel):
    id: int
    sessionId: uuid.UUID
    installationId: uuid.UUID
    userId: str | None
    classification: str
    classificationReason: str | None
    automationScore: float
    confidence: float
    gestureCount: int
    action: str | None
    context: str | None
    privacyMode: str
    specVersion: int | None
    modelVersion: str | None
    sdkVersion: str | None
    signals: dict | None
    gestureTypeCounts: dict | None
    contextFlags: dict | None
    clientTimestamp: Utc
    receivedAt: Utc
    #: `clientTimestamp - receivedAt`, in seconds. Surfaced rather than left to the caller to
    #: compute because a large skew is itself an interesting signal.
    clockSkewSeconds: float


class InstallationOut(BaseModel):
    id: uuid.UUID
    userId: str | None
    platform: str | None
    manufacturer: str | None
    model: str | None
    osVersion: str | None
    appVersion: str | None
    screenWidth: int | None
    screenHeight: int | None
    screenDensity: float | None
    deviceClass: str | None
    locale: str | None
    timezone: str | None
    isEmulator: bool | None
    sdkVersion: str | None
    firstSeenAt: Utc
    lastSeenAt: Utc


class InstallationSummary(InstallationOut):
    """One row of the installation list: the device, plus how it has behaved.

    Flat rather than nested (`InstallationOut` fields alongside the counts) because this is a table
    row, and `userId` being `null` here is the whole point of the list: it is how logged-out traffic
    becomes visible at all. A user list cannot show it — there is no user to list it under.
    """

    counts: ClassificationCounts
    resultCount: int
    sessionCount: int
    #: Gestures across every session of this install — the per-session maxima added up, for the
    #: reason given on ``SessionOut.gestureCount``.
    gestureCount: int = 0


class InstallationDetail(BaseModel):
    installation: InstallationOut
    counts: ClassificationCounts
    sessions: list[SessionOut]
    recentResults: list[ResultOut]


class UserOut(BaseModel):
    externalUserId: str
    firstSeenAt: Utc
    lastSeenAt: Utc
    installationCount: int
    counts: ClassificationCounts


class UserDetail(BaseModel):
    user: UserOut
    installations: list[InstallationOut]
    recentSessions: list[SessionOut]


class SessionDetail(BaseModel):
    session: SessionOut
    results: list[ResultOut]


class Page(BaseModel):
    """Cursor pagination. Keyset rather than offset, so a page cannot skip or repeat rows while
    new ones are being ingested underneath the caller."""

    items: list
    nextCursor: str | None = None


class UserPage(Page):
    items: list[UserOut]


class InstallationPage(Page):
    items: list[InstallationSummary]


class ScoreBucket(BaseModel):
    #: Lower bound of a 0.1-wide bucket.
    from_: float = Field(alias="from")
    to: float
    count: int

    model_config = ConfigDict(populate_by_name=True)


class StatsSummary(BaseModel):
    since: Utc | None
    totalResults: int
    counts: ClassificationCounts
    #: AUTOMATION / total. Reported alongside the counts rather than instead of them, because a
    #: rate with no denominator is how "0.5% automation" and "1 of 2 results" get confused.
    automationRate: float
    uniqueInstallations: int
    uniqueUsers: int
    #: Gestures across the whole fleet, per-session maxima added up (see ``SessionOut``).
    totalGestures: int = 0
    scoreHistogram: list[ScoreBucket]
    accessibilitySessions: int
    emulatorInstallations: int


class DeletionReceipt(BaseModel):
    externalUserId: str
    deletedResults: int
    deletedSessions: int
    detachedInstallations: int


class InstallationDeletionReceipt(BaseModel):
    """What erasing one device actually removed.

    Deliberately not ``DeletionReceipt``: erasing a *user* is a subject-access request and detaches
    installations, while erasing a *device* removes one install's history and leaves other people's
    data alone. Two shapes rather than one with unused fields, so a reader of either receipt cannot
    mistake which operation produced it.
    """

    installationId: uuid.UUID
    deletedResults: int
    deletedSessions: int
    #: The ingest key is **not** deleted with the history. It lives in its own table with no foreign
    #: key here, so erasing a device cannot re-open enrollment for it — a revoked install stays
    #: revoked, and an install that already enrolled still gets `409` on a second attempt. The
    #: consequence to state plainly: a live app that is still installed will report again within
    #: seconds and reappear as a device with no history.
    ingestKeyRetained: bool
