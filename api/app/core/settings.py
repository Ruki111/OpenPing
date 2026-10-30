from typing import Annotated, Literal

from pydantic import PositiveInt, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_DEFAULT_JWT_SECRET = "change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_env: Literal["development", "production"] = "development"
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/openping"
    rabbitmq_url: str = "amqp://openping:openping@localhost:5672/"
    clickhouse_url: str = "http://openping:openping@localhost:8123/"
    # Holds each upload's contacts until its broadcasts are done; must run
    # with noeviction and appendonly (see docker-compose.yml).
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret_key: str = _DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    jwt_cookie_name: str = "access_token"
    cookie_secure: bool | None = None
    cookie_samesite: Literal["lax", "none", "strict"] | None = None
    cors_origins: str = ""

    # Email verification (magic link). Required in production, skipped in
    # development unless set explicitly.
    email_verification_required: bool | None = None
    # Where the magic link points: the frontend's public origin.
    frontend_url: str = "http://localhost:3000"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    # Public origin of this API, used to show the webhook URL during
    # onboarding. Falls back to the request's own base URL.
    public_api_url: str = ""

    # Temporal server the API and the flow worker connect to.
    temporal_address: str = "localhost:7233"

    meta_graph_version: str = "v21.0"
    # auto: env credentials in development if set, otherwise the onboarding DB row.
    meta_credentials_source: Literal["auto", "environment", "database"] = "auto"
    meta_access_token: str = ""
    meta_waba_id: str = ""
    meta_phone_number_id: str = ""
    # App secret signs webhook payloads (X-Hub-Signature-256).
    meta_app_secret: str = ""
    # Echoed back during the webhook subscription handshake.
    meta_webhook_verify_token: str = ""
    # Enable MM Lite only after WABA onboarding; otherwise marketing sends receive 403s.
    meta_use_mm_lite: bool = False
    # Follow Meta throughput by default; rate_limit lowers sends/s and concurrency caps in-flight
    # requests. Zero selects automatic values; see broadcasts/pacing.py.
    broadcast_rate_limit: float = 0
    broadcast_concurrency: int = 0
    # Country code for imported numbers that come without one. Only added to
    # a bare 10-digit number; see contacts/parser.py normalize_phone.
    default_country_code: str = "91"
    inbox_media_dir: str = "data/inbox-media"
    # Files for flow message steps. Kept apart from inbox attachments, whose cleanup removes
    # files no reply uses. The API and the flow worker must both see this directory.
    flow_media_dir: str = "data/flow-media"
    inbox_contact_actor_id: str | None = None
    inbox_replies_enabled: bool = False
    inbox_media_enabled: bool = False
    # Enable only after the pinned version/account contract is verified live.
    inbox_reactions_enabled: bool = False
    webhook_max_bytes: int = 4 * 1024 * 1024
    webhook_queue_max_bytes: int = 1024 * 1024 * 1024
    inbox_broadcast_slice_seconds: float = 1.0
    # Batch sizes. Read once at startup; restart to change.
    # Rows per queued contact-import batch.
    import_chunk_size: PositiveInt = 5000
    # Contacts a broadcast takes per chunk; also how many a crash can leave UNKNOWN.
    broadcast_chunk_size: PositiveInt = 500
    # Webhooks the worker takes from RabbitMQ at once (its prefetch).
    webhook_batch_size: PositiveInt = 500

    # Discord bot, run inside the API. Off while the token is empty.
    discord_token: str = ""
    # Comma-separated server IDs where slash commands register instantly. Empty registers
    # them globally, which can take up to an hour to show.
    discord_guild_ids: Annotated[list[int], NoDecode] = []

    @field_validator("discord_guild_ids", mode="before")
    @classmethod
    def split_discord_guild_ids(cls, value):
        if isinstance(value, str):
            return [int(part) for part in value.split(",") if part.strip()]
        return value

    @model_validator(mode="after")
    def validate_cookie_settings(self) -> "Settings":
        # Validate resolved SameSite: production defaults to none, which requires Secure or browsers
        # drop login cookies.
        if self.resolved_cookie_samesite == "none" and not self.resolved_cookie_secure:
            raise ValueError("SameSite=None requires Secure cookies (HTTPS)")
        return self

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.app_env == "production" and self.jwt_secret_key == _DEFAULT_JWT_SECRET:
            raise ValueError(
                "JWT_SECRET_KEY is still the default. Anyone who reads this "
                "repository can mint a session for any user."
            )
        return self

    @model_validator(mode="after")
    def validate_email_settings(self) -> "Settings":
        if self.resolved_email_verification_required and not (
            self.smtp_host and self.smtp_from
        ):
            raise ValueError(
                "Email verification is on, so SMTP_HOST and SMTP_FROM must be "
                "set — otherwise no one can verify their address and sign in."
            )
        return self

    @property
    def resolved_email_verification_required(self) -> bool:
        if self.email_verification_required is not None:
            return self.email_verification_required
        return self.app_env == "production"

    @property
    def resolved_cookie_secure(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.app_env == "production"

    @property
    def resolved_cookie_samesite(self) -> Literal["lax", "none", "strict"]:
        if self.cookie_samesite is not None:
            return self.cookie_samesite
        return "none" if self.app_env == "production" else "lax"

    @property
    def meta_configured(self) -> bool:
        return bool(self.meta_access_token and self.meta_waba_id)

    @property
    def meta_sending_configured(self) -> bool:
        """Sending requires both a WABA and a phone number; template access alone is
        insufficient."""
        return self.meta_configured and bool(self.meta_phone_number_id)

    @property
    def resolved_cors_origins(self) -> list[str]:
        if self.cors_origins:
            return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
        if self.app_env == "development":
            return ["http://localhost:3000", "http://127.0.0.1:3000"]
        return []


settings = Settings()
