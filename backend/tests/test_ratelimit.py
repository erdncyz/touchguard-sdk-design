"""Rate limiting, in both dimensions.

Time is injected rather than slept through: `app.state.clock` is replaced with a counter the test
advances. A test that sleeps a real minute to watch a bucket refill is a test nobody runs.
"""

from __future__ import annotations

import uuid

from app.ratelimit import RateLimiter

from .conftest import Api, make_settings, payload


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_per_installation_limit_refuses_and_then_refills(app_factory):
    clock = FakeClock()
    client = app_factory(
        make_settings(rate_limit_per_installation_per_minute=60, rate_limit_burst=2)
    )
    client.app.state.clock = clock
    api = Api(client=client)
    installation_id = uuid.uuid4()

    def post():
        return api.post(payload(installation_id=installation_id)).status_code

    # 60/minute + 2 burst = 62 tokens in a bucket that refills at 1/second while frozen.
    accepted = sum(1 for _ in range(62) if post() == 202)
    assert accepted == 62

    refused = api.post(payload(installation_id=installation_id))
    assert refused.status_code == 429
    assert refused.json()["error"] == "rate limit exceeded (installation)"
    # Retry-After is an actual number of seconds, not a placeholder: a client that obeys it should
    # succeed, and one that ignores it gets the same answer again.
    assert int(refused.headers["Retry-After"]) >= 1

    clock.advance(int(refused.headers["Retry-After"]))
    assert post() == 202


def test_the_per_ip_limit_is_separate_from_the_per_installation_one(app_factory):
    # A host minting fresh installation UUIDs slips past a per-installation limit entirely, which is
    # why both dimensions exist.
    clock = FakeClock()
    client = app_factory(make_settings(rate_limit_per_ip_per_minute=5, rate_limit_burst=0))
    client.app.state.clock = clock
    api = Api(client=client)

    codes = [api.post(payload(installation_id=uuid.uuid4())).status_code for _ in range(6)]
    assert codes[:5] == [202] * 5
    assert codes[5] == 429


def test_the_ip_limit_is_applied_before_any_crypto(app_factory):
    # Unsigned garbage must be refused by the cheap check, so a flood costs the server no HMACs and
    # no database round trips.
    clock = FakeClock()
    client = app_factory(make_settings(rate_limit_per_ip_per_minute=3, rate_limit_burst=0))
    client.app.state.clock = clock
    api = Api(client=client)

    for _ in range(3):
        assert api.post(payload(), signature="0" * 64).status_code == 401
    assert api.post(payload()).status_code == 429


def test_a_limit_of_zero_disables_the_dimension(app_factory):
    client = app_factory(make_settings(rate_limit_per_ip_per_minute=0, rate_limit_burst=0))
    api = Api(client=client)
    assert all(api.post(payload(installation_id=uuid.uuid4())).status_code == 202 for _ in range(5))


def test_buckets_that_have_refilled_are_evicted():
    # Without eviction the dictionary grows with every distinct installation id ever seen — a slow
    # leak an attacker drives by minting UUIDs.
    limiter = RateLimiter(per_minute=60, burst=0)
    for index in range(100):
        limiter.check(f"key-{index}", now=0.0)
    assert len(limiter._buckets) == 100

    assert limiter.evict_full(now=120.0) == 100
    assert limiter._buckets == {}
