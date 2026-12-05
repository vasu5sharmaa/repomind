"""Pydantic schemas for repository ingestion, metadata, files, and directory structure."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AnalyzeRepositoryRequest(BaseModel):
    """Request payload for POST /api/repositories/analyze."""

    url: str = Field(
        ...,
        min_length=1,
        max_length=512,
        description="Public GitHub HTTPS repository URL (e.g., https://github.com/fastapi/fastapi).",
    )
    branch: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Optional branch or tag name to analyze.",
    )
    force_refresh: bool = Field(
        default=False,
        description="Force re-cloning even if a completed analysis exists for the same URL.",
    )


class LanguageStats(BaseModel):
    """Per-language file and size metrics."""

    file_count: int
    size_bytes: int
    line_count: int
    percentage: float


class RepositoryDetailResponse(BaseModel):
    """Summary and analysis status for an ingested repository."""

    id: str
    url: str
    owner: str
    name: str
    default_branch: str | None
    description: str | None
    status: str
    error_message: str | None
    total_files: int
    total_size_bytes: int
    total_lines: int
    excluded_files_count: int
    excluded_reasons: dict[str, int]
    languages: dict[str, LanguageStats]
    important_files: list[str]
    created_at: datetime
    updated_at: datetime


class RepositoryFileItem(BaseModel):
    """Single scanned file record."""

    path: str
    name: str
    extension: str
    language: str | None
    size_bytes: int
    line_count: int
    is_important: bool
    sha256: str


class RepositoryFilesResponse(BaseModel):
    """Paginated list of scanned files for a repository."""

    repository_id: str
    total: int
    limit: int
    offset: int
    files: list[RepositoryFileItem]


class DirectoryNode(BaseModel):
    """Recursive directory/file tree node."""

    name: str
    path: str
    type: str
    language: str | None = None
    size_bytes: int | None = None
    line_count: int | None = None
    is_important: bool | None = None
    children: list["DirectoryNode"] | None = None


class RepositoryStructureResponse(BaseModel):
    """Directory tree structure for an ingested repository."""

    repository_id: str
    name: str
    total_files: int
    total_size_bytes: int
    structure: dict[str, Any]


class RepositoryFileContentResponse(BaseModel):
    """Read-only source content payload for a single verified scanned file."""

    repository_id: str
    file_path: str
    language: str | None
    size_bytes: int
    line_count: int
    sha256: str
    content: str
    truncated: bool = False
