"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for the RepoMind backend."""

    model_config = SettingsConfigDict(
        env_prefix="REPOMIND_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "RepoMind"
    app_version: str = "0.1.0"
    environment: str = "development"
    api_prefix: str = "/api"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    # Safety and resource-limit defaults for 12 GB RAM CPU machines
    max_repo_size_mb: int = 50
    max_file_count: int = 2000
    max_request_body_bytes: int = 1_048_576  # 1 MiB
    data_dir: Path = Path("./data")


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
