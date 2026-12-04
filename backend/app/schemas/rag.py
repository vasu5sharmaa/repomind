"""Pydantic request and response contracts for Milestone 5 repository QA endpoints."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class AskQuestionRequest(BaseModel):
    """Request payload for POST /api/repositories/{repository_id}/qa."""

    question: str = Field(
        ...,
        min_length=1,
        max_length=4000,
        description="Natural-language question about the analyzed repository.",
    )
    session_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=36,
        description="Optional repository-scoped QA session ID for multi-turn follow-ups.",
    )
    top_k: int | None = Field(
        default=None,
        ge=1,
        le=20,
        description="Maximum number of semantic chunks to retrieve (1..20).",
    )
    use_llm: bool = Field(
        default=True,
        description=(
            "Attempt local Ollama synthesis when enabled; false forces extractive fallback."
        ),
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
        description="Optional symbol type filter (e.g. 'function', 'method', 'class').",
    )

    @field_validator("question")
    @classmethod
    def _validate_non_blank_question(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Question must not be blank.")
        return stripped

    @field_validator("session_id")
    @classmethod
    def _validate_optional_session_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("session_id must not be blank when provided.")
        return stripped


class QaCitationItem(BaseModel):
    """Backend-verified source citation strictly mapped to a retrieved CodeChunk."""

    evidence_id: str
    vector_id: int
    generation_id: str
    file_path: str
    language: str | None = None
    symbol_name: str | None = None
    symbol_type: str | None = None
    start_line: int
    end_line: int
    score: float
    snippet: str


class AskQuestionResponse(BaseModel):
    """Response payload for POST /api/repositories/{repository_id}/qa."""

    repository_id: str
    session_id: str
    generation_id: str
    turn_index: int
    question: str
    answer: str
    answer_mode: Literal["ollama", "extractive", "insufficient_evidence"]
    used_llm: bool
    model_name: str | None = None
    fallback_reason: str | None = None
    insufficient_evidence: bool
    max_relevance_score: float
    citations: list[QaCitationItem]
    created_at: datetime


class QaSessionSummaryItem(BaseModel):
    """Paginated summary item for GET /api/repositories/{repository_id}/qa/sessions."""

    session_id: str
    repository_id: str
    title: str | None = None
    message_count: int
    created_at: datetime
    updated_at: datetime


class QaSessionListResponse(BaseModel):
    """Paginated list of repository-scoped QA sessions."""

    repository_id: str
    total: int
    limit: int
    offset: int
    sessions: list[QaSessionSummaryItem]


class QaMessageItem(BaseModel):
    """Persisted user or assistant turn inside a repository-scoped QA session."""

    turn_index: int
    role: Literal["user", "assistant"]
    content: str
    answer_mode: Literal["ollama", "extractive", "insufficient_evidence"] | None = None
    used_llm: bool = False
    model_name: str | None = None
    generation_id: str | None = None
    citations: list[QaCitationItem]
    created_at: datetime


class QaSessionDetailResponse(BaseModel):
    """Detailed repository-scoped QA session with paginated message history."""

    session_id: str
    repository_id: str
    title: str | None = None
    total_messages: int
    limit: int
    offset: int
    messages: list[QaMessageItem]
    created_at: datetime
    updated_at: datetime
