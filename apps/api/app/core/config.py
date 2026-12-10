from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"

    # The API connects as a role WITHOUT BYPASSRLS. Migrations use the owner role.
    database_url: str = "postgresql+psycopg://erp_app:erp_app@localhost:5432/erp"
    database_url_migrations: str = "postgresql+psycopg://erp_owner:erp_owner@localhost:5432/erp"
    app_db_role: str = "erp_app"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = Field(default="dev-only-secret-change-me-please-0123456789", min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 14
    invite_ttl_hours: int = 72

    # FBR Digital Invoicing (PRAL). Defaults point at the local mock; set the real gateway
    # (https://gw.fbr.gov.pk) and a business's PRAL token to go live.
    fbr_api_base: str = "http://localhost:8090"
    # Fernet key that encrypts each business's PRAL token at rest. Generate your own:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    fbr_token_key: str = "ZGV2LW9ubHkta2V5LWZvci1sb2NhbC11c2UtMDAwMCE="  # dev only
    fbr_timeout_seconds: float = 20.0
    fbr_max_attempts: int = 8
    fbr_worker_interval_seconds: float = 3.0

    # LLM for the M4 agents. "heuristic" needs no key and runs offline (rules, not a model);
    # "anthropic" or "openai" (any OpenAI-compatible API: OpenAI, Groq, local Ollama).
    llm_provider: str = "heuristic"
    llm_model: str = ""  # e.g. claude-haiku-5-5, or llama3.1:8b on Ollama
    llm_api_key: str = ""
    llm_base_url: str = ""  # OpenAI-compatible only, e.g. http://localhost:11434/v1
    llm_timeout_seconds: float = 30.0

    # WhatsApp Business Cloud API (Meta). The simulator works without any of these.
    whatsapp_verify_token: str = "dev-verify-token"
    whatsapp_app_secret: str = "dev-app-secret"  # signs webhook payloads (X-Hub-Signature-256)
    whatsapp_graph_base: str = "https://graph.facebook.com/v23.0"

    # "Try the live demo": each visitor gets a private sandbox business, deleted after this
    # long. The cap protects a small server from someone scripting the button.
    demo_enabled: bool = True
    demo_ttl_hours: int = 24
    demo_max_live: int = 300
    demo_purge_interval_seconds: float = 300.0

    # Per-IP limits (Redis fixed windows). They fail open if Redis is down.
    rate_limit_enabled: bool = True
    login_limit_per_15min: int = 20
    signup_limit_per_hour: int = 10
    demo_limit_per_hour: int = 6

    # JSON log lines (one per request) instead of plain text.
    json_logs: bool = False

    cors_origins: str = "http://localhost:3000"
    web_base_url: str = "http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def production_problems(self) -> list[str]:
        """Settings that must not ship with their development defaults."""
        if not self.is_production:
            return []
        dev = Settings.model_fields
        out = [
            name
            for name in (
                "jwt_secret",
                "fbr_token_key",
                "whatsapp_verify_token",
                "whatsapp_app_secret",
            )
            if getattr(self, name) == dev[name].default or "change-me" in str(getattr(self, name))
        ]
        if "localhost" in self.web_base_url:
            out.append("web_base_url")
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
