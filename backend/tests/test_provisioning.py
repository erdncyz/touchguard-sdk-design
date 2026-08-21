"""Key provisioning: the credential separation, the lifecycle, and what ingest does about it.

The interesting assertions here are not "the endpoint returns 201". They are:

* a minted key actually signs a report, and the *shared* key stops being needed;
* rotation and revocation are visible to ingest immediately, in the right direction;
* the three credentials do not substitute for one another in either direction;
* the endpoint is closed, not open, when it is not configured.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.security import HEADER_OPERATOR, HEADER_PROVISIONING

from .conftest import OPERATOR_KEY, PROVISIONING_KEY, SHARED_KEY, Api, make_settings, payload


# ------------------------------------------------------------------------------------------------
# Authorization
# ------------------------------------------------------------------------------------------------


def test_missing_credential_is_401(api: Api) -> None:
    response = api.issue_key(uuid.uuid4(), key=False)
    assert response.status_code == 401
    assert "missing provisioning key" in response.json()["error"]


def test_wrong_credential_is_401(api: Api) -> None:
    assert api.issue_key(uuid.uuid4(), key="not-the-key").status_code == 401


def test_closed_when_unconfigured(app_factory) -> None:
    """Fails shut. An upgrade must not hand a deployment a key-minting endpoint it never asked for."""
    client = app_factory(make_settings(provisioning_api_keys=""))
    response = client.post(
        f"/v1/installations/{uuid.uuid4()}/key", headers={HEADER_PROVISIONING: PROVISIONING_KEY}
    )
    assert response.status_code == 503
    assert "no provisioning credential configured" in response.json()["error"]


def test_operator_key_cannot_provision(api: Api) -> None:
    """A browser holding the console's key must not be able to mint ingest keys."""
    assert api.issue_key(uuid.uuid4(), key=OPERATOR_KEY).status_code == 401


def test_provisioning_key_cannot_read(client: TestClient) -> None:
    """And the converse: minting keys confers no access to anyone's history."""
    response = client.get("/v1/stats/summary", headers={HEADER_OPERATOR: PROVISIONING_KEY})
    assert response.status_code == 401


def test_ingest_key_cannot_provision(api: Api) -> None:
    assert api.issue_key(uuid.uuid4(), key=SHARED_KEY).status_code == 401


@pytest.mark.parametrize(
    "overrides",
    [
        {"provisioning_api_keys": OPERATOR_KEY},
        {"provisioning_api_keys": SHARED_KEY},
        # Also caught when the collision is one of several comma-separated values, not just the whole
        # string — a list is where this mistake actually hides.
        {"provisioning_api_keys": f"fresh-value,{OPERATOR_KEY}"},
    ],
)
def test_settings_refuse_a_reused_credential(overrides: dict) -> None:
    """Boot-time, not request-time: a config that grants two privileges with one string never starts."""
    with pytest.raises(ValueError, match="must not reuse"):
        make_settings(**overrides)


def test_settings_accept_distinct_credentials() -> None:
    settings = Settings(
        operator_api_keys="a,b",
        provisioning_api_keys="c,d",
        dev_shared_ingest_key="e",
        environment="test",
    )
    assert settings.provisioning_keys == {"c", "d"}


# ------------------------------------------------------------------------------------------------
# Lifecycle
# ------------------------------------------------------------------------------------------------


def test_issue_returns_a_usable_key(api: Api) -> None:
    installation = uuid.uuid4()

    response = api.issue_key(installation)
    assert response.status_code == 201
    body = response.json()
    assert body["installationId"] == str(installation)
    assert body["rotated"] is False
    assert len(body["secret"]) == 64  # token_hex(32)

    # The real assertion: it signs a report. Not the shared key — this installation now has its own,
    # and `resolve_secret` prefers the row over the shared fallback.
    accepted = api.post(payload(installation_id=installation), secret=body["secret"])
    assert accepted.status_code == 202


def test_issue_needs_no_pre_existing_installation_row(api: Api, db_session) -> None:
    """The installations row is created by the first report, which cannot be signed until this ran."""
    from app.models import Installation

    installation = uuid.uuid4()
    assert db_session.get(Installation, installation) is None
    assert api.issue_key(installation).status_code == 201


def test_every_issue_mints_a_different_secret(api: Api) -> None:
    installation = uuid.uuid4()
    first = api.issue_key(installation).json()
    second = api.issue_key(installation).json()

    assert second["rotated"] is True
    assert second["secret"] != first["secret"]


def test_rotation_invalidates_the_previous_secret(api: Api) -> None:
    installation = uuid.uuid4()
    old = api.issue_key(installation).json()["secret"]
    api.issue_key(installation)

    # No grace period, by design: the installation is told its new key by the same backend that
    # rotated it, so two live keys would only widen the window a leaked one is useful in.
    rejected = api.post(payload(installation_id=installation), secret=old)
    assert rejected.status_code == 401
    assert rejected.json()["error"] == "invalid signature"


def test_revoke_stops_ingest(app_factory) -> None:
    """With no shared key configured there is no fallback, so a revoked installation is rejected."""
    client = app_factory(make_settings(dev_shared_ingest_key=""))
    api = Api(client=client)
    installation = uuid.uuid4()
    secret = api.issue_key(installation).json()["secret"]
    assert api.post(payload(installation_id=installation), secret=secret).status_code == 202

    revoked = api.revoke_key(installation)
    assert revoked.status_code == 200
    assert revoked.json()["revokedAt"] is not None

    assert api.post(payload(installation_id=installation), secret=secret).status_code == 401


def test_revoke_is_idempotent_and_keeps_the_first_timestamp(api: Api) -> None:
    installation = uuid.uuid4()
    api.issue_key(installation)

    first = api.revoke_key(installation).json()["revokedAt"]
    second = api.revoke_key(installation).json()["revokedAt"]
    # When the key stopped working is a fact about the past; a repeated request must not move it.
    assert first == second


def test_reissue_after_revoke_works(api: Api) -> None:
    """A legitimate re-provision must not be permanently blocked by an earlier revocation."""
    installation = uuid.uuid4()
    api.issue_key(installation)
    api.revoke_key(installation)

    fresh = api.issue_key(installation).json()["secret"]
    assert api.post(payload(installation_id=installation), secret=fresh).status_code == 202


def test_revoke_unknown_installation_is_404(api: Api) -> None:
    assert api.revoke_key(uuid.uuid4()).status_code == 404


def test_malformed_installation_id_is_400(api: Api) -> None:
    response = api.issue_key("not-a-uuid")
    assert response.status_code == 400
    assert response.json()["error"] == "request validation failed"


# ------------------------------------------------------------------------------------------------
# Abuse
# ------------------------------------------------------------------------------------------------


def test_rate_limited_per_ip(app_factory) -> None:
    """A leaked provisioning credential is a bounded problem, not an unbounded one."""
    client = app_factory(make_settings(rate_limit_per_ip_per_minute=1, rate_limit_burst=1))
    api = Api(client=client)

    # Capacity is per_minute + burst, so two pass and the third is refused. A fresh id each time:
    # the limit being enforced here is the caller's address, not the installation being provisioned.
    assert api.issue_key(uuid.uuid4()).status_code == 201
    assert api.issue_key(uuid.uuid4()).status_code == 201
    limited = api.issue_key(uuid.uuid4())
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


def test_no_endpoint_returns_an_existing_secret(client: TestClient) -> None:
    """There is deliberately no read-back. Recovery is rotation, so a key cannot be fetched twice.

    Asserted against the live route table rather than by trying URLs, so a future endpoint that
    exposes `installation_keys` fails this test by existing.
    """
    getters = {
        route.path
        for route in client.app.routes
        if "GET" in getattr(route, "methods", set()) and "/key" in route.path
    }
    assert getters == set()


def test_secret_is_not_in_the_installation_read_model(api: Api) -> None:
    installation = uuid.uuid4()
    secret = api.issue_key(installation).json()["secret"]
    api.post(payload(installation_id=installation), secret=secret)

    detail = api.get(f"/v1/installations/{installation}")
    assert detail.status_code == 200
    assert secret not in detail.text
