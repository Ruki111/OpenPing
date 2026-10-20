from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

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

    # WhatsApp Cloud API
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
    # Route MARKETING templates through the Marketing Messages (MM Lite) edge
    # instead of /messages. Off by default: the WABA has to be onboarded to it
    # first, and an un-onboarded account gets a 403 on every send.
    meta_use_mm_lite: bool = False
    # How fast a broadcast sends. By default it follows Meta's throughput for
    # the sending number, read before each run (modules/broadcasts/pacing.py):
    # 80 messages a second normally, 1,000 once Meta upgrades the number.
    # BROADCAST_RATE_LIMIT lowers that (messages per second, 0 = Meta's
    # limit); BROADCAST_CONCURRENCY caps sends in flight at once (0 = enough
    # for the rate).
    broadcast_rate_limit: float = 0
    broadcast_concurrency: int = 0
    # Country code for imported numbers that come without one. Only added to
    # a bare 10-digit number; see contacts/parser.py normalize_phone.
    default_country_code: str = "91"
    # Uploaded contact files wait here until imported. Must be shared by
    # every API process (one machine, or a shared volume).
    upload_dir: str = "data/uploads"
    inbox_media_dir: str = "data/inbox-media"
    inbox_contact_actor_id: int | None = None
    inbox_replies_enabled: bool = False
    inbox_media_enabled: bool = False
    # Enable only after the pinned version/account contract is verified live.
    inbox_reactions_enabled: bool = False
    webhook_max_bytes: int = 4 * 1024 * 1024
    webhook_queue_max_bytes: int = 1024 * 1024 * 1024
    inbox_broadcast_slice_seconds: float = 1.0

    @model_validator(mode="after")
    def validate_cookie_settings(self) -> "Settings":
        # The resolved value, not the raw one: production defaults SameSite to
        # "none", so checking the raw field let APP_ENV=production with
        # COOKIE_SECURE=false through, and browsers then silently drop every
        # login cookie.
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
        """Templates need a WABA; sending also needs a phone number to send
        from. Reading `meta_configured` as "we can send" meant a broadcast
        POSTed to `/None/messages` and came back as an opaque Graph error."""
        return self.meta_configured and bool(self.meta_phone_number_id)

    @property
    def resolved_cors_origins(self) -> list[str]:
        if self.cors_origins:
            return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
        if self.app_env == "development":
            return ["http://localhost:3000", "http://127.0.0.1:3000"]
        return []


settings = Settings()
