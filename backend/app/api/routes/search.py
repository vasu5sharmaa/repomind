"""API routes for generation-based code indexing and FAISS semantic search."""

from fastapi import APIRouter, Body, Depends, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_db, get_indexing_service
from app.schemas.search import (
    IndexRepositoryRequest,
    IndexRepositoryResponse,
    IndexStatusResponse,
    SemanticSearchRequest,
    SemanticSearchResponse,
    SemanticSearchResultItem,
)
from app.services.indexing_service import SemanticIndexingService

router = APIRouter(prefix="/repositories", tags=["Semantic Search"])


@router.post(
    "/{repository_id}/index",
    response_model=IndexRepositoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Build or reuse repository code embeddings and FAISS index",
    description=(
        "Chunks safe source files using Milestone 3 AST symbols (with line-window fallback), "
        "embeds on local CPU using all-MiniLM-L6-v2, builds an immutable IndexFlatIP generation, "
        "validates integrity, and activates atomically."
    ),
)
def index_repository(
    repository_id: str,
    payload: IndexRepositoryRequest | None = Body(default=None),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
    service: SemanticIndexingService = Depends(get_indexing_service),  # noqa: B008
) -> IndexRepositoryResponse:
    """Index repository source code into a validated FAISS vector generation."""
    force_rebuild = payload.force_rebuild if payload is not None else False
    generation = service.index_repository(
        db,
        repository_id,
        force_rebuild=force_rebuild,
    )
    return IndexRepositoryResponse(
        repository_id=generation.repository_id,
        generation_id=generation.id,
        parse_run_id=generation.parse_run_id,
        status=generation.status,
        embedding_model=generation.embedding_model,
        embedding_dimension=generation.embedding_dimension,
        chunk_count=generation.chunk_count,
        vector_count=generation.vector_count,
        indexed_at=generation.activated_at or generation.created_at,
    )


@router.get(
    "/{repository_id}/index/status",
    response_model=IndexStatusResponse,
    summary="Get repository vector index status and staleness",
)
def get_index_status(
    repository_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    service: SemanticIndexingService = Depends(get_indexing_service),  # noqa: B008
) -> IndexStatusResponse:
    """Return active index generation metadata, staleness, and integrity status."""
    status_data = service.get_index_status(db, repository_id)
    return IndexStatusResponse(**status_data)


@router.post(
    "/{repository_id}/search",
    response_model=SemanticSearchResponse,
    summary="Semantic code search with source citations",
    description=(
        "Runs exact cosine similarity search against the active non-stale FAISS generation "
        "with optional file path prefix, language, and symbol type filtering."
    ),
)
def search_repository(
    repository_id: str,
    payload: SemanticSearchRequest,
    db: Session = Depends(get_db),  # noqa: B008
    service: SemanticIndexingService = Depends(get_indexing_service),  # noqa: B008
) -> SemanticSearchResponse:
    """Search indexed code chunks for a repository and return exact file/line citations."""
    generation, hits = service.search_repository(
        db,
        repository_id,
        query=payload.query,
        top_k=payload.top_k,
        file_path_prefix=payload.file_path_prefix,
        language=payload.language,
        symbol_type=payload.symbol_type,
    )
    return SemanticSearchResponse(
        repository_id=repository_id,
        generation_id=generation.id,
        query=payload.query,
        top_k=payload.top_k,
        total_results=len(hits),
        results=[
            SemanticSearchResultItem(
                vector_id=chunk.vector_id,
                score=round(score, 6),
                file_path=chunk.file_path,
                language=chunk.language,
                symbol_name=chunk.symbol_name,
                symbol_type=chunk.symbol_type,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                snippet=chunk.content,
            )
            for chunk, score in hits
        ],
    )
