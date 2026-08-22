"""Authentication, replay rejection, and what a captured request can and cannot do (§94, §95)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.cli import issue_key, revoke_key
from app.models import AnalysisResult, RequestNonce
from app.security import sign

from .conftest import SHARED_KEY, Api, make_settings, open_session, payload

def _millis(when: datetime) -> int:
    return int(when.timestamp() * 1000)

def test_a_wrong_signature_is_refused(api):
    response = api.post(payload(), signature="0" * 64)
    assert response.status_code == 401
    assert response.json()["error"] == "invalid signature"

def test_a_signature_over_a_different_body_is_refused(api, db_session):

    honest = payload(automation_score=0.9, classification="AUTOMATION")
    body = json.dumps(honest).encode()
    timestamp = _millis(datetime.now(UTC))
    nonce = uuid.uuid4().hex
    signature = sign(SHARED_KEY, timestamp, nonce, body)

    tampered = json.dumps(payload(installation_id=honest["installationId"], automation_score=0.0))
    response = api.post(
        tampered,
        installation_id=honest["installationId"],
        timestamp=timestamp,
        nonce=nonce,
        signature=signature,
    )

    assert response.status_code == 401
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 0

def test_a_stale_timestamp_is_refused(api):
    old = _millis(datetime.now(UTC) - timedelta(hours=1))
    assert api.post(payload(), timestamp=old).status_code == 401

def test_a_future_timestamp_is_refused(api):

    ahead = _millis(datetime.now(UTC) + timedelta(hours=1))
    assert api.post(payload(), timestamp=ahead).status_code == 401

def test_replaying_a_captured_request_verbatim_is_refused(api, db_session):
    body = json.dumps(payload()).encode()
    timestamp = _millis(datetime.now(UTC))
    nonce = uuid.uuid4().hex
    signature = sign(SHARED_KEY, timestamp, nonce, body)
    installation_id = json.loads(body)["installationId"]

    kwargs = dict(
        installation_id=installation_id, timestamp=timestamp, nonce=nonce, signature=signature
    )
    assert api.post(body, **kwargs).status_code == 202

    replay = api.post(body, **kwargs)
    assert replay.status_code == 409
    assert replay.json()["error"] == "nonce already used"
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 1

def test_a_nonce_is_not_spent_by_unsigned_traffic(api):

    body = payload()
    nonce = uuid.uuid4().hex
    assert api.post(body, nonce=nonce, signature="0" * 64).status_code == 401
    assert api.post(body, nonce=nonce).status_code == 202

def test_expired_nonces_are_evicted(api, db_session):
    api.post(payload())
    row = db_session.scalars(select(RequestNonce)).one()

    assert row.expires_at > row.seen_at + timedelta(seconds=300)

    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()

    api.post(payload())
    remaining = db_session.scalars(select(RequestNonce)).all()
    assert len(remaining) == 1

def test_malformed_auth_headers_are_400_not_401(api):
    body = payload()
    assert api.post(body, installation_id="not-a-uuid").status_code == 400
    assert (
        api.client.post(
            "/v1/results",
            content=json.dumps(body).encode(),
            headers={
                "X-TG-Installation": body["installationId"],
                "X-TG-Timestamp": "yesterday",
                "X-TG-Nonce": "n",
                "X-TG-Signature": "0" * 64,
            },
        ).status_code
        == 400
    )

def test_a_per_installation_key_authenticates_only_that_installation(app_factory):

    client = app_factory(make_settings(dev_shared_ingest_key=""))
    mine = uuid.uuid4()
    theirs = uuid.uuid4()
    with open_session() as db:
        secret = issue_key(db, mine)

    api = Api(client=client, secret=secret)
    assert api.post(payload(installation_id=mine)).status_code == 202

    assert api.post(payload(installation_id=theirs)).status_code == 401

def test_an_unprovisioned_installation_cannot_be_distinguished_from_a_bad_signature(app_factory):
    client = app_factory(make_settings(dev_shared_ingest_key=""))
    api = Api(client=client, secret="whatever")
    response = api.post(payload())

    assert response.status_code == 401
    assert response.json()["error"] == "invalid signature"

def test_revoking_a_key_stops_it_immediately(app_factory):
    client = app_factory(make_settings(dev_shared_ingest_key=""))
    installation_id = uuid.uuid4()
    with open_session() as db:
        secret = issue_key(db, installation_id)
    api = Api(client=client, secret=secret)

    assert api.post(payload(installation_id=installation_id)).status_code == 202
    with open_session() as db:
        assert revoke_key(db, installation_id) is True
    assert api.post(payload(installation_id=installation_id)).status_code == 401

def test_rotating_a_key_invalidates_the_old_one(app_factory):
    client = app_factory(make_settings(dev_shared_ingest_key=""))
    installation_id = uuid.uuid4()
    with open_session() as db:
        old = issue_key(db, installation_id)
        new = issue_key(db, installation_id)
    assert old != new

    assert (
        Api(client=client, secret=old).post(payload(installation_id=installation_id)).status_code
        == 401
    )
    assert (
        Api(client=client, secret=new).post(payload(installation_id=installation_id)).status_code
        == 202
    )

def test_the_shared_development_key_works_outside_production(app_factory):
    client = app_factory(make_settings(environment="staging", dev_shared_ingest_key=SHARED_KEY))
    assert Api(client=client).post(payload()).status_code == 202

def test_a_production_app_refuses_to_start_with_a_shared_key(app_factory):

    import pytest

    with pytest.raises(RuntimeError, match="must not be set in production"):
        app_factory(make_settings(environment="production", dev_shared_ingest_key=SHARED_KEY))

def test_a_shared_key_set_after_boot_is_still_refused_at_request_time(app_factory):

    client = app_factory(make_settings(environment="production", dev_shared_ingest_key=""))
    client.app.state.settings.dev_shared_ingest_key = SHARED_KEY
    assert Api(client=client).post(payload()).status_code == 401
