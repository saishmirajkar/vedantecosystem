"""Application configuration, loaded from environment variables (see `.env.example`)."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_DEV_SECRETS = {"dev-insecure-change-me-dev-insecure-change-me", "dev-webhook-secret"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["development", "test", "demo", "production"] = "development"
    demo_mode: bool = False
    app_name: str = "Above Residential"
    api_prefix: str = "/api/v1"
    public_base_url: str = "http://localhost:8000"
    frontend_base_url: str = "http://localhost:5173"
    # Added to a local mobile number typed without a country code (10 digits, or 0 and 10 digits). Empty: never.
    default_phone_prefix: str = "+91"

    database_url: str = "postgresql+psycopg://above:above@localhost:5432/above"
    redis_url: str = "redis://localhost:6379/0"

    secret_key: str = Field(default="dev-insecure-change-me-dev-insecure-change-me", min_length=32)
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    cookie_secure: bool = False
    # Comma-separated in the environment (a JSON list also works).
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Storage
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = "var/storage"
    s3_endpoint_url: str | None = None
    # Browser-reachable endpoint used only to sign download URLs (e.g. MinIO behind Docker networking).
    s3_public_endpoint_url: str | None = None
    s3_bucket: str = "above-private"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_region: str = "us-east-1"
    # Encryption at rest for S3 uploads; set empty for MinIO without a KMS (encrypt its volume instead).
    s3_server_side_encryption: str | None = "AES256"
    max_upload_mb: int = 15
    signed_url_seconds: int = 300
    allow_staff_id_documents: bool = False

    # Notifications
    email_backend: Literal["console", "smtp"] = "console"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    email_from: str = "no-reply@example.com"
    sms_backend: Literal["mock"] = "mock"
    whatsapp_backend: Literal["mock"] = "mock"

    # Payments
    payment_provider: Literal["mock"] = "mock"
    payment_webhook_secret: str = "dev-webhook-secret"

    # AI
    ai_provider: Literal["auto", "anthropic", "offline"] = "auto"
    anthropic_api_key: str | None = None
    ai_model: str = "claude-opus-5-5"
    ai_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    ai_router_effort: Literal["low", "medium", "high"] = "low"
    ai_server_fallbacks: bool = True
    ai_max_agents: int = 5
    ai_max_tool_calls: int = 6
    ai_max_iterations: int = 6
    ai_max_tokens: int = 16000
    ai_draft_ttl_minutes: int = 30
    ai_history_turns: int = 10
    ai_agent_timeout_seconds: int = 90

    # Rate limits (requests per window)
    rate_limit_enabled: bool = True

    # Celery
    celery_eager: bool = False

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            if v.strip().startswith("["):
                return json.loads(v)
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @model_validator(mode="after")
    def _refuse_dev_secrets_in_production(self) -> Settings:
        if self.environment == "production":
            weak = [name for name, value in (("SECRET_KEY", self.secret_key),
                                             ("PAYMENT_WEBHOOK_SECRET", self.payment_webhook_secret))
                    if not value or value in _DEV_SECRETS or "change-me" in value]
            if weak:
                raise ValueError(f"Set real values for {', '.join(weak)} before running in production")
            if self.demo_mode:
                raise ValueError("DEMO_MODE must be false in production")
        return self

    @property
    def effective_ai_provider(self) -> str:
        if self.ai_provider == "auto":
            return "anthropic" if self.anthropic_api_key else "offline"
        return self.ai_provider

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
