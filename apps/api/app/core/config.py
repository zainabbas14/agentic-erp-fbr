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

    cors_origins: str = "http://localhost:3000"
    web_base_url: str = "http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
