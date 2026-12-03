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
    max_single_file_size_bytes: int = 1_048_576  # 1 MB
    max_request_body_bytes: int = 1_048_576  # 1 MiB
    github_request_timeout_seconds: float = 15.0
    git_clone_timeout_seconds: int = 90
    auto_parse_on_read: bool = False

    data_dir: Path = Path("./data")
    database_url: str | None = None

    @property
    def max_repo_size_bytes(self) -> int:
        """Maximum allowed repository size in bytes."""
        return self.max_repo_size_mb * 1024 * 1024

    @property
    def resolved_database_url(self) -> str:
        """Return explicit database_url or default SQLite path inside data_dir."""
        if self.database_url:
            return self.database_url
        db_path = (self.data_dir / "repomind.db").resolve()
        return f"sqlite:///{db_path.as_posix()}"

    @property
    def repos_dir(self) -> Path:
        """Directory where cloned repositories are stored in isolation."""
        return self.data_dir / "repos"


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
