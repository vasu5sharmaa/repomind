"""Application configuration loaded from environment variables."""

import os
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.exceptions import InvalidLlmEndpointError

_ALLOWED_OLLAMA_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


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


def validate_local_ollama_url(
    raw_url: str,
    *,
    allowed_ports: Sequence[int] = (11434,),
) -> str:
    """Validate and normalize a strict local loopback Ollama endpoint URL."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise InvalidLlmEndpointError("Ollama base URL must not be empty.")

    candidate = raw_url.strip()
    if "\\" in candidate or any(ord(ch) < 32 or ch.isspace() for ch in candidate):
        raise InvalidLlmEndpointError("Ollama base URL contains invalid whitespace or characters.")

    parsed = urlsplit(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise InvalidLlmEndpointError("Ollama base URL must use http or https scheme.")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise InvalidLlmEndpointError("Ollama base URL must not contain embedded credentials.")

    if parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        raise InvalidLlmEndpointError(
            "Ollama base URL must not contain path segments, query parameters, or fragments."
        )

    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_OLLAMA_HOSTS:
        raise InvalidLlmEndpointError(
            "Ollama base URL must use a local loopback host (localhost, 127.0.0.1, or ::1)."
        )

    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise InvalidLlmEndpointError("Ollama base URL specifies an invalid port.") from exc

    default_port = 443 if scheme == "https" else 80
    effective_port = explicit_port if explicit_port is not None else default_port
    if effective_port not in set(allowed_ports):
        raise InvalidLlmEndpointError(
            f"Ollama port {effective_port} is not in allowed_ports {list(allowed_ports)}."
        )

    formatted_host = f"[{host}]" if host == "::1" else host
    return f"{scheme}://{formatted_host}:{effective_port}"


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
    max_source_content_bytes: int = Field(default=524_288, ge=1024, le=1_048_576)
    max_request_body_bytes: int = Field(
        default=1_048_576,
        ge=1,
        le=10_485_760,
    )  # 1 MiB (cap 10 MiB)
    max_concurrent_heavy_jobs: int = Field(default=3, ge=1, le=16)
    github_request_timeout_seconds: float = 15.0
    git_clone_timeout_seconds: int = Field(default=90, ge=1, le=600)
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

    # Milestone 5: Repository-aware Hybrid RAG (optional local Ollama + extractive fallback)
    ollama_enabled: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_allowed_ports: list[int] = Field(
        default_factory=lambda: [11434],
        min_length=1,
        max_length=10,
    )
    ollama_model: str = "qwen2.5-coder:1.5b"
    ollama_connect_timeout_seconds: float = Field(default=1.5, gt=0.0, le=30.0)
    ollama_read_timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    ollama_max_response_chars: int = Field(default=8000, ge=200, le=100_000)
    ollama_num_ctx: int = Field(default=4096, ge=512, le=32768)
    ollama_temperature: float = Field(default=0.1, ge=0.0, le=1.0)
    ollama_follow_redirects: Literal[False] = False

    rag_top_k: int = Field(default=6, ge=1, le=20)
    # Provisional configurable cosine-similarity relevance threshold for retrieved chunks
    rag_min_score: float = Field(default=0.25, ge=0.0, le=1.0)
    rag_max_context_chars: int = Field(default=12000, ge=500, le=60000)
    rag_max_chunk_chars: int = Field(default=2000, ge=200, le=10000)
    rag_max_chunks_per_file: int = Field(default=3, ge=1, le=10)
    rag_max_history_turns: int = Field(default=4, ge=0, le=20)
    rag_max_history_chars: int = Field(default=2000, ge=0, le=10000)
    rag_max_question_chars: int = Field(default=1000, ge=50, le=4000)
    rag_max_answer_chars: int = Field(default=8000, ge=200, le=50000)

    # Milestone 6: Static architecture analysis & quality/security scanning
    analysis_enabled: bool = True
    analysis_ruff_enabled: bool = True
    analysis_ruff_timeout_seconds: int = Field(default=30, ge=5, le=120)
    analysis_max_files: int = Field(default=1500, ge=1, le=2000)
    analysis_max_file_size_bytes: int = Field(default=524_288, ge=1024, le=1_048_576)
    analysis_max_total_source_bytes: int = Field(default=20_971_520, ge=4096, le=52_428_800)
    analysis_max_findings: int = Field(default=500, ge=10, le=5000)
    analysis_max_tool_output_bytes: int = Field(default=1_048_576, ge=4096, le=10_485_760)
    analysis_hard_graph_max_nodes: int = Field(default=300, ge=10, le=1000)
    analysis_hard_graph_max_edges: int = Field(default=800, ge=10, le=3000)
    analysis_default_graph_max_nodes: int = Field(default=120, ge=1, le=1000)
    analysis_default_graph_max_edges: int = Field(default=350, ge=1, le=3000)
    analysis_lease_seconds: int = Field(default=60, ge=10, le=600)
    analysis_heartbeat_interval_seconds: int = Field(default=15, ge=2, le=120)

    data_dir: Path = Field(default_factory=_default_data_dir)
    database_url: str | None = None

    @field_validator("ollama_allowed_ports")
    @classmethod
    def _validate_ollama_ports(cls, ports: list[int]) -> list[int]:
        deduped: list[int] = []
        for port in ports:
            if isinstance(port, bool) or not (1 <= port <= 65535):
                raise ValueError(f"Invalid Ollama TCP port: {port!r}")
            if port not in deduped:
                deduped.append(port)
        return deduped

    @field_validator("ollama_model")
    @classmethod
    def _validate_ollama_model(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped or len(stripped) > 200 or any(ch.isspace() for ch in stripped):
            raise ValueError("ollama_model must be a non-empty model identifier without spaces.")
        return stripped

    @model_validator(mode="after")
    def _validate_m5_constraints(self) -> "Settings":
        try:
            self.ollama_base_url = validate_local_ollama_url(
                self.ollama_base_url,
                allowed_ports=self.ollama_allowed_ports,
            )
        except InvalidLlmEndpointError as exc:
            raise ValueError(exc.message) from exc

        if self.rag_max_chunk_chars > self.rag_max_context_chars:
            raise ValueError("rag_max_chunk_chars must not exceed rag_max_context_chars.")
        return self

    @model_validator(mode="after")
    def _validate_m6_constraints(self) -> "Settings":
        if self.analysis_max_files > self.max_file_count:
            if "analysis_max_files" in self.model_fields_set:
                raise ValueError("analysis_max_files must not exceed max_file_count.")
            self.analysis_max_files = max(1, self.max_file_count)

        if self.analysis_max_file_size_bytes > self.max_single_file_size_bytes:
            if "analysis_max_file_size_bytes" in self.model_fields_set:
                raise ValueError(
                    "analysis_max_file_size_bytes must not exceed max_single_file_size_bytes."
                )
            self.analysis_max_file_size_bytes = max(1, self.max_single_file_size_bytes)

        if self.analysis_max_total_source_bytes > self.max_repo_size_bytes:
            if "analysis_max_total_source_bytes" in self.model_fields_set:
                raise ValueError(
                    "analysis_max_total_source_bytes must not exceed max_repo_size_bytes."
                )
            self.analysis_max_total_source_bytes = max(1, self.max_repo_size_bytes)

        if self.analysis_max_file_size_bytes > self.analysis_max_total_source_bytes:
            if (
                "analysis_max_file_size_bytes" in self.model_fields_set
                or "analysis_max_total_source_bytes" in self.model_fields_set
            ):
                raise ValueError(
                    "analysis_max_file_size_bytes must not exceed analysis_max_total_source_bytes."
                )
            self.analysis_max_file_size_bytes = self.analysis_max_total_source_bytes

        if self.analysis_default_graph_max_nodes > self.analysis_hard_graph_max_nodes:
            raise ValueError(
                "analysis_default_graph_max_nodes must not exceed analysis_hard_graph_max_nodes."
            )

        if self.analysis_default_graph_max_edges > self.analysis_hard_graph_max_edges:
            raise ValueError(
                "analysis_default_graph_max_edges must not exceed analysis_hard_graph_max_edges."
            )

        if self.analysis_heartbeat_interval_seconds >= self.analysis_lease_seconds:
            if "analysis_heartbeat_interval_seconds" in self.model_fields_set:
                raise ValueError(
                    "analysis_heartbeat_interval_seconds must be strictly less than "
                    "analysis_lease_seconds."
                )
            self.analysis_heartbeat_interval_seconds = max(
                2,
                self.analysis_lease_seconds // 3,
            )

        if self.max_source_content_bytes > self.max_single_file_size_bytes:
            if "max_source_content_bytes" in self.model_fields_set:
                raise ValueError(
                    "max_source_content_bytes must not exceed max_single_file_size_bytes."
                )
            self.max_source_content_bytes = max(1, self.max_single_file_size_bytes)

        return self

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
