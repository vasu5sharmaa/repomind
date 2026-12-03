"""Pydantic schemas for Milestone 4 vector indexing and semantic code search."""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class IndexRepositoryRequest(BaseModel):
    """Optional request payload for POST /api/repositories/{repository_id}/index."""

    force_rebuild: bool = Field(
        default=False,
        description="Build a new immutable index generation even if a valid active one exists.",
    )


class IndexRepositoryResponse(BaseModel):
    """Summary returned when an index generation is built or reused."""

    repository_id: str
    generation_id: str
    parse_run_id: str | None = None
    status: str
    embedding_model: str
    embedding_dimension: int
    chunk_count: int
    vector_count: int
    indexed_at: datetime | None = None


class IndexStatusResponse(BaseModel):
    """Current index generation health and staleness status for a repository."""

    repository_id: str
    status: str  # not_indexed | building | completed | stale | corrupt
    is_stale: bool
    active_generation_id: str | None = None
    parse_run_id: str | None = None
    embedding_model: str
    embedding_dimension: int
    chunk_count: int
    vector_count: int
    indexed_at: datetime | None = None


class SemanticSearchRequest(BaseModel):
    """Query and filter parameters for POST /api/repositories/{repository_id}/search."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Natural-language or code search query.",
    )
    top_k: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum number of ranked code chunks to return.",
    )
    file_path_prefix: str | None = Field(
        default=None,
        max_length=512,
        description="Optional relative file path prefix filter (e.g. 'src/').",
    )
    language: str | None = Field(
        default=None,
        max_length=64,
        description="Optional language filter (e.g. 'Python').",
    )
    symbol_type: str | None = Field(
        default=None,
        max_length=64,
        description="Optional chunk symbol type filter (e.g. 'function', 'method', 'class').",
    )

    @field_validator("query")
    @classmethod
    def _validate_non_blank_query(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Search query must not be blank.")
        return stripped


class SemanticSearchResultItem(BaseModel):
    """Single ranked code search hit with exact file path and line citations."""

    vector_id: int
    score: float
    file_path: str
    language: str | None = None
    symbol_name: str | None = None
    symbol_type: str | None = None
    start_line: int
    end_line: int
    snippet: str


class SemanticSearchResponse(BaseModel):
    """Response payload for POST /api/repositories/{repository_id}/search."""

    repository_id: str
    generation_id: str
    query: str
    top_k: int
    total_results: int
    results: list[SemanticSearchResultItem]
