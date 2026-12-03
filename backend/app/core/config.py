"""Application configuration loaded from environment variables."""

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _is_wsl_environment() -> bool:
    """Return True when running inside Windows Subsystem for Linux (WSL/WSL2)."""
    if os.name != "posix":
        return False
    if "WSL_DISTRO_NAME" in os.environ or "WSL_INTEROP" in os.environ:
        return True
    try:
        proc_version = Path("/proc/version").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return "microsoft" in proc_version.lower()


def _default_data_dir() -> Path:
    """Use Linux-native storage on WSL2 so SQLite, clones, and FAISS avoid /mnt/c."""
    if _is_wsl_environment():
        return Path.home() / ".local" / "share" / "repomind" / "data"
    return Path("./data")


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

    # Milestone 4: Code chunking, embeddings, and FAISS vector search
    embedding_model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dimension: int = 384
    embedding_batch_size: int = 16
    model_cache_dir: Path | None = None
    chunk_max_chars: int = 1800
    chunk_max_lines: int = 80
    chunk_fallback_lines: int = 60
    chunk_overlap_lines: int = 8
    max_chunks_per_repo: int = 10000
    max_loaded_faiss_indexes: int = 4
    auto_index_on_search: bool = False

    data_dir: Path = Field(default_factory=_default_data_dir)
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

    @property
    def indexes_dir(self) -> Path:
        """Directory where per-repository FAISS index generations are stored."""
        return self.data_dir / "indexes"


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
