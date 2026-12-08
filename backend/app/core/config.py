from functools import lru_cache
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]

class Settings(BaseSettings):
    app_name: str = "CraftHub API"
    environment: str = "development"
    log_level: str = "INFO"
    log_dir: str = str(PROJECT_ROOT / "logs")
    storage_dir: str = str(PROJECT_ROOT / "storage")
    secret_key: str = Field(default="local-development-only-change-me")
    database_url: str = Field(default=f"sqlite:///{PROJECT_ROOT / 'crafthub.db'}")
    redis_url: str = "redis://localhost:6379/0"
    allowed_origins: str = "http://localhost:5173"
    owner_email: str | None = None
    owner_password: str | None = None
    model_config = SettingsConfigDict(env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / "backend" / ".env"), env_file_encoding="utf-8", extra="ignore")

    @property
    def cors_origins(self) -> list[str]:
        return [value.strip() for value in self.allowed_origins.split(",") if value.strip()]

@lru_cache
def get_settings() -> Settings:
    return Settings()
