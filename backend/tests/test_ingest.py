"""Ingest: the happy path, and every way a report is refused."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import func, select

from app.models import AnalysisResult, Installation, Session, User

from .conftest import balanced_payload, make_settings, payload


def test_accepts_a_strict_report_and_creates_the_whole_chain(api, db_session):
    body = payload()
    response = api.post(body)

    assert response.status_code == 202
    assert response.json()["status"] == "accepted"
    # No verdict echoed back. Telling the client "you were classified AUTOMATION" hands an attacker
    # a free oracle to tune against (§52).
    assert "classification" not in response.json()
    assert "automationScore" not in response.json()

    user = db_session.scalar(select(User).where(User.external_user_id == "user_123"))
    assert user is not None
    installation = db_session.get(Installation, uuid.UUID(body["installationId"]))
    assert installation is not None
    assert installation.user_id == user.id
    assert installation.device_model == "Pixel 7"

    session = db_session.get(Session, uuid.UUID(body["sessionId"]))
    assert session.result_count == 1
    assert session.latest_classification.value == "HUMAN"

    result = db_session.scalars(select(AnalysisResult)).one()
    assert float(result.automation_score) == 0.12
    assert result.privacy_mode.value == "STRICT"
    # STRICT carries no behavioral detail, so these columns stay empty rather than being defaulted.
    assert result.signals is None
    assert result.gesture_type_counts is None
    assert result.context_flags is None


def test_stores_the_server_clock_alongside_the_clients(api, db_session):
    # A client claiming it is 1970 must not be able to backdate a row; received_at is the server's.
    api.post(payload(clientTimestamp=0))
    result = db_session.scalars(select(AnalysisResult)).one()
    assert result.client_timestamp.year == 1970
    assert result.received_at.year >= 2024


def test_balanced_mode_stores_the_aggregate_signals(api, db_session):
    api.post(balanced_payload())
    result = db_session.scalars(select(AnalysisResult)).one()
    assert result.signals["timing"]["value"] == 0.14
    assert result.signals["environment"] == {"availability": "UNAVAILABLE"}
    assert result.gesture_type_counts == {"TAP": 9, "SWIPE": 5}
    assert result.context_flags["accessibilityActive"] is False


def test_strict_mode_carrying_signals_is_rejected(api):
    # A patched client can claim STRICT and send detail anyway; the server is the only place that
    # contradiction can be caught, and rejecting means the data never lands.
    body = balanced_payload()
    body["privacyMode"] = "STRICT"

    response = api.post(body)

    assert response.status_code == 400
    assert response.json()["error"] == "schema validation failed"
    assert "STRICT must not carry" in json.dumps(response.json()["violations"])


def test_unknown_field_is_rejected_rather_than_ignored(api):
    # additionalProperties: false, enforced. A payload with an `x` array is the exact thing the
    # privacy guarantee forbids, and a permissive parser would make that guarantee advisory.
    body = payload()
    body["x"] = [12.0, 13.5, 14.1]

    response = api.post(body)

    assert response.status_code == 400
    assert any("x" in v["loc"] for v in response.json()["violations"])


def test_raw_touch_arrays_inside_analysis_are_rejected(api):
    body = payload()
    body["analysis"]["pressureSamples"] = [0.5, 0.5, 0.5]
    assert api.post(body).status_code == 400


def test_score_out_of_range_is_rejected(api):
    assert api.post(payload(automation_score=1.7)).status_code == 400
    assert api.post(payload(confidence=-0.1)).status_code == 400


def test_unknown_gesture_type_is_rejected(api):
    body = balanced_payload()
    body["gestureTypeCounts"] = {"TELEPATHY": 3}
    assert api.post(body).status_code == 400


def test_available_signal_without_a_value_is_rejected(api):
    body = balanced_payload()
    body["signals"]["timing"] = {"value": None, "availability": "AVAILABLE"}
    assert api.post(body).status_code == 400


def test_unavailable_signal_carrying_a_value_is_rejected(api):
    # Worse than the reverse: it is a number the engine never computed.
    body = balanced_payload()
    body["signals"]["timing"] = {"value": 0.9, "availability": "UNAVAILABLE"}
    assert api.post(body).status_code == 400


def test_blank_user_id_is_rejected(api):
    # A blank string is not an anonymous session; it is an integration bug that would otherwise
    # create a user row keyed on "".
    assert api.post(payload(user_id="")).status_code == 400


def test_missing_analysis_is_rejected(api):
    body = payload()
    del body["analysis"]
    assert api.post(body).status_code == 400


def test_malformed_json_is_rejected(api):
    assert api.post(b'{"schemaVersion": 1, ', installation_id=str(uuid.uuid4())).status_code == 400


def test_header_installation_must_match_the_body(api):
    body = payload()
    response = api.post(body, installation_id=str(uuid.uuid4()))
    assert response.status_code == 400
    assert "does not match" in response.json()["error"]


def test_body_over_the_cap_is_refused(app_factory):
    from .conftest import Api

    body = json.dumps(payload())
    # Cap set from the actual envelope, so the test cannot drift as fields are added.
    client = app_factory(make_settings(max_body_bytes=len(body) + 16))
    api = Api(client=client)

    assert api.post(body, installation_id=json.loads(body)["installationId"]).status_code == 202

    # Padded past the cap: refused before Pydantic, before the HMAC, before the database. Trailing
    # whitespace is still valid JSON, so the size check is the only thing being tested.
    padded = body + " " * 64
    assert api.post(padded, installation_id=json.loads(body)["installationId"]).status_code == 413


def test_empty_body_is_rejected(api):
    assert api.post(b"", installation_id=str(uuid.uuid4())).status_code == 400


def test_missing_signature_header_is_a_400_not_a_422(api):
    body = json.dumps(payload()).encode()
    response = api.client.post(
        "/v1/results",
        content=body,
        headers={"X-TG-Installation": str(uuid.uuid4()), "X-TG-Timestamp": "1", "X-TG-Nonce": "n"},
    )
    # One error shape for the SDK to parse, whatever the mistake was.
    assert response.status_code == 400
    assert response.json()["error"] == "request validation failed"


# ------------------------------------------------------------------------------------------------
# Idempotency
# ------------------------------------------------------------------------------------------------


def test_reposting_with_the_same_idempotency_key_writes_one_row(api, db_session):
    body = payload()
    first = api.post(body, idempotency_key="key-1")
    second = api.post(body, idempotency_key="key-1")

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["receivedAt"] == second.json()["receivedAt"]
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 1
    assert db_session.scalars(select(Session)).one().result_count == 1


def test_same_idempotency_key_with_a_different_body_is_a_conflict(api, db_session):
    api.post(payload(automation_score=0.1), idempotency_key="key-1")
    response = api.post(payload(automation_score=0.9), idempotency_key="key-1")

    assert response.status_code == 409
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 1


def test_without_an_idempotency_key_repeats_are_separate_reports(api, db_session):
    # Two genuine reports from the same session are normal — throttled analysis produces them.
    body = payload()
    api.post(body)
    api.post(body)
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 2
    assert db_session.scalars(select(Session)).one().result_count == 2


# ------------------------------------------------------------------------------------------------
# Transport
# ------------------------------------------------------------------------------------------------


def test_plaintext_is_refused_when_https_is_required(app_factory):
    from .conftest import Api

    client = app_factory(make_settings(require_https=True, trust_forwarded_proto=False))
    response = Api(client=client).post(payload())
    assert response.status_code == 403
    assert response.json()["error"] == "HTTPS is required"


def test_forwarded_proto_is_honoured_only_when_trusted(app_factory):
    from .conftest import Api

    trusting = app_factory(make_settings(require_https=True, trust_forwarded_proto=True))
    assert (
        Api(client=trusting).post(payload(), headers={"X-Forwarded-Proto": "https"}).status_code
        == 202
    )

    # Untrusting: the header is spoofable by a direct client, which is why trusting it has to be a
    # deployment decision rather than the default.
    strict = app_factory(make_settings(require_https=True, trust_forwarded_proto=False))
    assert (
        Api(client=strict).post(payload(), headers={"X-Forwarded-Proto": "https"}).status_code
        == 403
    )


def test_health_probes_bypass_the_https_requirement(app_factory):
    client = app_factory(make_settings(require_https=True))
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json() == {"status": "ready"}


def test_responses_are_not_cacheable(api):
    response = api.post(payload())
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
