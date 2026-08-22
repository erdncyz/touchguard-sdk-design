"""Runtime configuration.

Every threshold in this file is a setting rather than a literal in the code path, for the same
reason the SDK's detection thresholds are (§47): an operator has to be able to retune a replay
window or a rate limit without a code change and a redeploy of business logic.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TG_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Database ---------------------------------------------------------------------------
    database_url: str = "postgresql+psycopg://touchguard:touchguard@db:5432/touchguard"
    sql_echo: bool = False

    # --- Transport --------------------------------------------------------------------------
    # HTTPS is required by default. Behind a TLS-terminating proxy, set trust_forwarded_proto so
    # X-Forwarded-Proto is honoured; without it the app only ever sees http from the proxy and
    # would reject everything.
    require_https: bool = True
    trust_forwarded_proto: bool = True

    #: Hard cap on the request body. A telemetry envelope is ~1 KB; 16 KB is generous and still
    #: refuses to buffer anything worth attacking with.
    max_body_bytes: int = 16 * 1024

    # --- Replay protection ------------------------------------------------------------------
    #: How far a client's X-TG-Timestamp may be from server time, in either direction.
    replay_window_seconds: int = 300
    #: How long a nonce stays remembered. Must exceed the replay window, or a nonce could be
    #: forgotten while its timestamp is still acceptable — which is exactly a replay.
    nonce_ttl_seconds: int = 900

    # --- Rate limiting ----------------------------------------------------------------------
    rate_limit_per_installation_per_minute: int = 60
    rate_limit_per_ip_per_minute: int = 600
    rate_limit_burst: int = 15

    # --- Credentials ------------------------------------------------------------------------
    #: The read endpoints and the console at `/ui` have no credential: they are open to whatever can
    #: reach this address, by choice, so that opening the URL is the whole interaction. There is
    #: nothing to configure here for reads — reachability is the access control.

    #: Provisioning credentials for `POST /v1/installations/{id}/key`, comma-separated. Distinct
    #: from any ingest key, because the two privileges are different sizes: ingest writes one
    #: installation's telemetry, provisioning mints ingest keys for arbitrary installations. Holding
    #: one must not grant the other. Unset means the provisioning endpoints answer 503 — an existing
    #: deployment does not silently acquire a key-minting endpoint by upgrading.
    #:
    #: This is a server-to-server credential for the integrator's own authenticated backend. It must
    #: never be compiled into a mobile app; an app that holds it can mint keys for installations that
    #: are not its own.
    provisioning_api_keys: str = ""

    #: Open `POST /v1/installations/{id}/enroll`, on which an app claims its *own* first ingest key
    #: with no credential at all, so the base URL is the only thing it has to be configured with.
    #:
    #: Off by default, and the trade-off is real: an unauthenticated endpoint cannot tell a genuine
    #: install from anyone else who can reach it, so an ingest signature no longer proves the report
    #: came from a client this deployment handed a key to. What survives is per-installation
    #: revocation, replay protection, body integrity and the rate limits. Turn it on when there is no
    #: backend of your own to vouch for installs (`provisioning_api_keys` is the alternative), and
    #: keep in mind it is one endpoint on one address — not the same exposure as a shared key
    #: compiled into every copy of the app.
    self_enrollment_enabled: bool = False

    #: A single shared ingest key, for local development and the test suite only. In production
    #: each installation has its own key in `installation_keys`, provisioned by the host app's
    #: own authenticated backend. A shared key means one extracted key forges the whole fleet.
    dev_shared_ingest_key: str = ""

    # --- Policy -----------------------------------------------------------------------------
    #: Off by default: retroactively attributing pre-login behavior to a named user is a privacy
    #: judgement for the integrator, not a database convenience.
    retroactive_user_linking: bool = False
    retention_days: int = 90
    #: Run the retention purge from the app process. Off by default because a cron job or an
    #: external scheduler is the better home for it; on for single-container deployments.
    retention_purge_enabled: bool = False
    retention_purge_interval_seconds: int = 3600

    environment: str = Field(default="production")

    @field_validator("nonce_ttl_seconds")
    @classmethod
    def _ttl_outlives_window(cls, v: int, info) -> int:
        window = info.data.get("replay_window_seconds", 300)
        if v <= window:
            raise ValueError(
                "nonce_ttl_seconds must exceed replay_window_seconds, otherwise a nonce can be "
                "forgotten while its timestamp is still inside the window — a replay hole"
            )
        return v

    @property
    def provisioning_keys(self) -> frozenset[str]:
        return frozenset(k.strip() for k in self.provisioning_api_keys.split(",") if k.strip())

    @model_validator(mode="after")
    def _credentials_are_distinct(self) -> Settings:
        """Refuse a configuration where one credential is also another.

        The whole point of separate credentials is that holding one does not confer the other.
        Reusing the same string for both is the configuration that looks correct, passes every test,
        and silently grants the union of both privileges.
        """
        provisioning = self.provisioning_keys
        if self.dev_shared_ingest_key and self.dev_shared_ingest_key in provisioning:
            raise ValueError(
                "TG_PROVISIONING_API_KEYS must not reuse TG_DEV_SHARED_INGEST_KEY: an ingest key "
                "ships inside the app, and an app must not be able to mint keys"
            )
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
