"""API routes for Milestone 5 repository-aware hybrid RAG Q&A and sessions."""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_db, get_qa_service
from app.schemas.rag import (
    AskQuestionRequest,
    AskQuestionResponse,
    QaSessionDetailResponse,
    QaSessionListResponse,
)
from app.services.qa_service import RepositoryQaService

router = APIRouter(prefix="/repositories", tags=["Repository Q&A"])


@router.post(
    "/{repository_id}/qa",
    response_model=AskQuestionResponse,
    status_code=status.HTTP_200_OK,
    summary="Ask a question about an analyzed and indexed repository",
    description=(
        "Retrieves relevant code chunks from the repository's active non-stale FAISS index, "
        "optionally calls the local-only Ollama LLM with prompt-injection boundaries, verifies "
        "claim grounding and backend citations, falls back deterministically to extractive "
        "answers when Ollama is unavailable/disabled/ungrounded, and persists bounded turns."
    ),
)
def ask_repository_question(
    repository_id: str,
    payload: AskQuestionRequest,
    db: Session = Depends(get_db),  # noqa: B008
    service: RepositoryQaService = Depends(get_qa_service),  # noqa: B008
) -> AskQuestionResponse:
    """Answer a repository question with verified file/line citations and session persistence."""
    return service.ask_question(
        db,
        repository_id,
        question=payload.question,
        session_id=payload.session_id,
        top_k=payload.top_k,
        use_llm=payload.use_llm,
        file_path_prefix=payload.file_path_prefix,
        language=payload.language,
        symbol_type=payload.symbol_type,
    )


@router.get(
    "/{repository_id}/qa/sessions",
    response_model=QaSessionListResponse,
    summary="List repository-scoped QA sessions",
)
def list_repository_qa_sessions(
    repository_id: str,
    limit: int = Query(default=20, ge=1, le=100, description="Maximum sessions per page."),
    offset: int = Query(default=0, ge=0, description="Pagination offset."),
    db: Session = Depends(get_db),  # noqa: B008
    service: RepositoryQaService = Depends(get_qa_service),  # noqa: B008
) -> QaSessionListResponse:
    """List paginated QA conversation sessions strictly isolated to repository_id."""
    return service.list_sessions(db, repository_id, limit=limit, offset=offset)


@router.get(
    "/{repository_id}/qa/sessions/{session_id}",
    response_model=QaSessionDetailResponse,
    summary="Get QA session conversation history",
)
def get_repository_qa_session_detail(
    repository_id: str,
    session_id: str,
    limit: int = Query(default=50, ge=1, le=200, description="Maximum messages per page."),
    offset: int = Query(default=0, ge=0, description="Pagination offset."),
    db: Session = Depends(get_db),  # noqa: B008
    service: RepositoryQaService = Depends(get_qa_service),  # noqa: B008
) -> QaSessionDetailResponse:
    """Return bounded message history and citations for a repository-scoped QA session."""
    return service.get_session_detail(
        db,
        repository_id,
        session_id,
        limit=limit,
        offset=offset,
    )
