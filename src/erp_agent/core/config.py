"""Application settings loaded from environment variables."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "erp-agent"
    app_env: str = "development"
    app_debug: bool = False
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    default_tenant_id: str = Field(default="default", min_length=1, max_length=64)
    internal_api_key: str = Field(default="dev-internal-ops-key", min_length=8)

    database_url: str = (
        "postgresql+asyncpg://erp_agent:change-me-strong-pg-password@localhost:5432/erp_agent"
    )
    db_echo: bool = False
    db_pool_size: int = 20
    db_max_overflow: int = 30

    redis_url: str = "redis://localhost:6379/0"

    minio_endpoint: str = "http://localhost:9000"
    minio_root_user: str = "erp_minio_admin"
    minio_root_password: str = "change-me-strong-minio-password"
    minio_bucket_media: str = "erp-packing-photos"
    minio_bucket_backups: str = "erp-backups"

    langbot_webhook_secret: str = "dev-langbot-webhook-secret"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
