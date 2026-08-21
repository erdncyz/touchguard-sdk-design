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
    #: Operator credentials for the read endpoints, comma-separated. Deliberately distinct from
    #: any ingest key: an extracted client key must not be able to read anyone's history.
    operator_api_keys: str = ""

    #: Provisioning credentials for `POST /v1/installations/{id}/key`, comma-separated. A third
    #: credential, distinct from both of the above, because the three privileges are different sizes:
    #: ingest writes one installation's telemetry, operator reads everyone's history, provisioning
    #: mints ingest keys for arbitrary installations. Granting any one of them must not grant
    #: another. Unset means the provisioning endpoints answer 503 — an existing deployment does not
    #: silently acquire a key-minting endpoint by upgrading.
    #:
    #: This is a server-to-server credential for the integrator's own authenticated backend. It must
    #: never be compiled into a mobile app; an app that holds it can mint keys for installations that
    #: are not its own.
    provisioning_api_keys: str = ""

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

    #: Serve the read-only operator console at `/ui` in production too. Off by default, the same
    #: posture as `/docs`: outside production it is served regardless, because that is where it is
    #: useful; in production, exposing a browser page for behavioral history is a deployment
    #: decision (who can reach the port, is it behind SSO) and must be made on purpose.
    operator_ui_in_production: bool = False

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
    def operator_keys(self) -> frozenset[str]:
        return frozenset(k.strip() for k in self.operator_api_keys.split(",") if k.strip())

    @property
    def provisioning_keys(self) -> frozenset[str]:
        return frozenset(k.strip() for k in self.provisioning_api_keys.split(",") if k.strip())

    @model_validator(mode="after")
    def _credentials_are_distinct(self) -> Settings:
        """Refuse a configuration where one credential is also another.

        The whole point of three credentials is that holding one does not confer the others. Reusing
        the same string for two of them is the configuration that looks correct, passes every test,
        and silently grants the union of both privileges.
        """
        provisioning = self.provisioning_keys
        if provisioning & self.operator_keys:
            raise ValueError(
                "TG_PROVISIONING_API_KEYS must not reuse a value from TG_OPERATOR_API_KEYS: "
                "minting ingest keys and reading behavioral history are separate privileges"
            )
        if self.dev_shared_ingest_key and self.dev_shared_ingest_key in provisioning:
            raise ValueError(
                "TG_PROVISIONING_API_KEYS must not reuse TG_DEV_SHARED_INGEST_KEY: an ingest key "
                "ships inside the app, and an app must not be able to mint keys"
            )
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def operator_ui_enabled(self) -> bool:
        return self.operator_ui_in_production or not self.is_production


@lru_cache
def get_settings() -> Settings:
    return Settings()
