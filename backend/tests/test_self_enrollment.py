"""Self-enrollment: an app claims its own key with nothing but the base URL.

The assertions worth having are not "it returns 201". They are:

* the enrolled key actually signs a report, so the base URL really is sufficient;
* it is closed unless switched on, and 503 rather than 404 when off;
* enrollment happens **once** — a second attempt is refused, and refusal never leaks the live key;
* revocation is not undone by re-enrolling, which is the whole reason once-only is the rule;
* the key is per installation: one install's key does not sign another's report.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from .conftest import Api, endpoints, make_settings, payload


def enrolling_client(app_factory, **overrides) -> Api:
    return Api(client=app_factory(make_settings(self_enrollment_enabled=True, **overrides)))




# ------------------------------------------------------------------------------------------------
# The switch
# ------------------------------------------------------------------------------------------------


def test_closed_unless_enabled(api: Api) -> None:
    """The default settings do not enable it, so the default deployment does not have it open."""
    response = api.enroll(uuid.uuid4())
    assert response.status_code == 503
    assert "self-enrollment is disabled" in response.json()["error"]


def test_disabled_is_503_not_404(app_factory) -> None:
    """The route exists either way: "turned off" and "not in this build" are different bugs."""
    client = app_factory(make_settings())
    assert "/v1/installations/{installation_id}/enroll" in endpoints(client.app)


def test_enroll_is_write_only(app_factory) -> None:
    """No GET on the enroll path, for the same reason there is no read-back of a provisioned key."""
    client = app_factory(make_settings(self_enrollment_enabled=True))
    enroll_paths = {
        path: methods for path, methods in endpoints(client.app).items() if path.endswith("/enroll")
    }
    assert enroll_paths == {"/v1/installations/{installation_id}/enroll": {"POST"}}


# ------------------------------------------------------------------------------------------------
# The point of the whole thing
# ------------------------------------------------------------------------------------------------


def test_enrolled_key_signs_a_report(app_factory) -> None:
    """The base URL alone is enough: enroll, then sign with what came back, with no other credential."""
    api = enrolling_client(app_factory, dev_shared_ingest_key="")
    installation = uuid.uuid4()

    issued = api.enroll(installation)
    assert issued.status_code == 201
    secret = issued.json()["secret"]
    assert issued.json()["installationId"] == str(installation)

    accepted = api.post(payload(installation_id=installation), secret=secret)
    assert accepted.status_code == 202


def test_key_is_bound_to_the_installation_that_enrolled(app_factory) -> None:
    api = enrolling_client(app_factory, dev_shared_ingest_key="")
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    my_secret = api.enroll(mine).json()["secret"]
    api.enroll(theirs)

    # Signing someone else's installation with my key is exactly the forgery per-installation keys
    # exist to stop, and it stays stopped when the keys were self-enrolled.
    assert api.post(payload(installation_id=theirs), secret=my_secret).status_code == 401


def test_secrets_differ_per_installation(app_factory) -> None:
    api = enrolling_client(app_factory)
    first = api.enroll(uuid.uuid4()).json()["secret"]
    second = api.enroll(uuid.uuid4()).json()["secret"]
    assert first != second
    assert len(first) >= 32  # a real secret, not a placeholder


# ------------------------------------------------------------------------------------------------
# Once, and only once
# ------------------------------------------------------------------------------------------------


def test_second_enrollment_is_refused(app_factory) -> None:
    api = enrolling_client(app_factory)
    installation = uuid.uuid4()
    first = api.enroll(installation).json()["secret"]

    second = api.enroll(installation)
    assert second.status_code == 409
    # The refusal must not be a read-back by another name.
    assert first not in second.text


def test_refusing_does_not_disturb_the_live_key(app_factory) -> None:
    """A failed second attempt leaves the first key working — no rotation as a side effect."""
    api = enrolling_client(app_factory, dev_shared_ingest_key="")
    installation = uuid.uuid4()
    secret = api.enroll(installation).json()["secret"]

    assert api.enroll(installation).status_code == 409
    assert api.post(payload(installation_id=installation), secret=secret).status_code == 202


def test_cannot_re_enroll_a_revoked_installation(app_factory) -> None:
    """Otherwise revocation would buy an operator seconds instead of stopping a client."""
    api = enrolling_client(app_factory, dev_shared_ingest_key="")
    installation = uuid.uuid4()
    secret = api.enroll(installation).json()["secret"]
    assert api.revoke_key(installation).status_code == 200

    assert api.enroll(installation).status_code == 409
    # And it is still refused at ingest, i.e. the 409 did not quietly re-issue anything.
    assert api.post(payload(installation_id=installation), secret=secret).status_code == 401


def test_cannot_take_over_a_provisioned_installation(app_factory) -> None:
    """An installation whose key came from the credentialed endpoint cannot be hijacked by enrolling."""
    api = enrolling_client(app_factory, dev_shared_ingest_key="")
    installation = uuid.uuid4()
    provisioned = api.issue_key(installation).json()["secret"]

    assert api.enroll(installation).status_code == 409
    assert api.post(payload(installation_id=installation), secret=provisioned).status_code == 202


def test_rotation_still_belongs_to_the_provisioner(app_factory) -> None:
    """Recovery from a bad key stays a credentialed operation — self-enrollment cannot rotate."""
    api = enrolling_client(app_factory, dev_shared_ingest_key="")
    installation = uuid.uuid4()
    api.enroll(installation)

    rotated = api.issue_key(installation)
    assert rotated.status_code == 201
    assert rotated.json()["rotated"] is True
    assert api.post(payload(installation_id=installation), secret=rotated.json()["secret"]).status_code == 202


# ------------------------------------------------------------------------------------------------
# Bounds
# ------------------------------------------------------------------------------------------------


def test_rate_limited_per_ip(app_factory) -> None:
    """The only cap on an anonymous endpoint that writes credential material."""
    api = enrolling_client(app_factory, rate_limit_per_ip_per_minute=1, rate_limit_burst=1)

    # Capacity is per_minute + burst; a fresh id each time, so what refuses the third is the address.
    assert api.enroll(uuid.uuid4()).status_code == 201
    assert api.enroll(uuid.uuid4()).status_code == 201
    limited = api.enroll(uuid.uuid4())
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


def test_secret_is_not_logged(app_factory, caplog) -> None:
    api = enrolling_client(app_factory)
    with caplog.at_level("INFO"):
        secret = api.enroll(uuid.uuid4()).json()["secret"]
    assert secret not in caplog.text


def test_a_non_uuid_installation_is_rejected(app_factory) -> None:
    """400, not 422: this app's validation handler answers in its own error shape."""
    api = enrolling_client(app_factory)
    assert api.enroll("not-a-uuid").status_code == 400


def test_enrollment_does_not_create_an_installation_row(app_factory) -> None:
    """A key is not a sighting. The `installations` row is still created by the first report, so an
    enrolled-but-silent id does not show up in the console as a device that reported."""
    api = enrolling_client(app_factory, dev_shared_ingest_key="")
    installation = uuid.uuid4()
    api.enroll(installation)
    assert api.get(f"/v1/installations/{installation}").status_code == 404


def test_enabling_it_needs_no_other_credential(app_factory) -> None:
    """No shared key, no provisioning key — the combination a URL-only integration actually runs."""
    client: TestClient = app_factory(
        make_settings(
            self_enrollment_enabled=True, dev_shared_ingest_key="", provisioning_api_keys=""
        )
    )
    api = Api(client=client)
    installation = uuid.uuid4()
    secret = api.enroll(installation).json()["secret"]
    assert api.post(payload(installation_id=installation), secret=secret).status_code == 202
