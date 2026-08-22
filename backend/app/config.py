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

    database_url: str = "postgresql+psycopg://touchguard:touchguard@db:5432/touchguard"
    sql_echo: bool = False

    require_https: bool = True
    trust_forwarded_proto: bool = True

    max_body_bytes: int = 16 * 1024

    replay_window_seconds: int = 300

    nonce_ttl_seconds: int = 900

    rate_limit_per_installation_per_minute: int = 60
    rate_limit_per_ip_per_minute: int = 600
    rate_limit_burst: int = 15

    provisioning_api_keys: str = ""

    self_enrollment_enabled: bool = False

    dev_shared_ingest_key: str = ""

    retroactive_user_linking: bool = False
    retention_days: int = 90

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
