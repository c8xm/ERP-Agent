"""Application settings loaded from environment variables."""

from functools import lru_cache
from typing import Literal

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
    media_local_dir: str = "./data/media"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    langbot_webhook_secret: str = "dev-langbot-webhook-secret"
    langbot_outbound_url: str | None = None

    # === Lite Mode: Direct OneBot v11 (NapCatQQ -> ERP-Agent without LangBot/Docker) ===
    onebot_api_url: str | None = None
    onebot_access_token: str | None = None
    onebot_webhook_secret: str = ""
    onebot_group_require_at: bool = True
    qq_app_id: str = ""
    qq_app_secret: str = ""
    qq_official_enabled: bool = False
    qq_trust_group_admins: bool = False
    qq_reply_mode: Literal["observe", "draft", "auto"] = "draft"
    auto_reply_enabled: bool = False
    qq_auto_adapter: str = "qq_official"
    qq_auto_account: str = ""
    qq_auto_peers: str = ""
    qq_auto_groups: str = ""
    rag_auto_threshold: float = Field(0.85, ge=0, le=1)
    qq_internal_ids: str = ""
    qq_system_ids: str = ""
    qq_self_ids: str = ""
    qq_desktop_nickname: str = ""
    qq_staff_ids: str = ""
    qq_allowed_group_ids: str = ""
    qq_learn_private: bool = False
    trial_doubao: bool = False
    trial_group_analysis: bool = False
    learning_pair_window_seconds: int = Field(600, ge=1)
    learning_interval_seconds: int = Field(120, ge=0)
    learning_enabled: bool = True
    learning_raw_retention_days: int = Field(30, ge=1)
    auto_init_sqlite: bool = True

    # === Phase 3: External WeCom & Odoo Adapters ===
    wecom_corp_id: str | None = None
    wecom_token: str = "dev-wecom-callback-token"
    wecom_access_token: str | None = None
    odoo_url: str | None = None
    odoo_db: str | None = None
    odoo_uid: int | None = None
    odoo_api_key: str | None = None

    # === Phase 2: Omnichannel Guards ===
    channel_debounce_seconds: float = 2.5
    human_takeover_silence_seconds: int = 1800

    # === Phase 2: LLM & Embeddings (OpenAI-Compatible: DeepSeek / OpenAI / Gemini / vLLM) ===
    llm_provider: Literal["deepseek", "doubao"] = "deepseek"
    llm_base_url: str = "https://api.deepseek.com"
    llm_timeout_seconds: float = Field(20, gt=0)
    llm_max_retries: int = Field(2, ge=0, le=5)
    llm_max_output_tokens: int = Field(500, ge=1)
    llm_daily_token_budget: int = Field(500000, ge=0)
    llm_session_rpm: int = Field(6, ge=1)
    llm_input_per_million: float | None = None
    llm_output_per_million: float | None = None
    llm_api_key: str | None = None
    llm_model: str = "deepseek-flash"
    llm_temperature: float = 0.2
    embedding_provider: str = "deterministic"
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 256


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
