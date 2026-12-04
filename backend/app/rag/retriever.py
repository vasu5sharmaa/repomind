"""Repository-scoped RAG retriever reusing M4 SemanticIndexingService validation."""

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import RagRetrievalError
from app.models.embeddings import CodeChunk
from app.rag.context_builder import BuiltRagContext, build_rag_context
from app.services.indexing_service import SemanticIndexingService


@dataclass(frozen=True, slots=True)
class RagRetrievalResult:
    """Verified retrieval output bound to an exact repository and active index generation."""

    repository_id: str
    generation_id: str
    parse_run_id: str | None
    raw_hits: tuple[tuple[CodeChunk, float], ...]
    hits: tuple[tuple[CodeChunk, float], ...]
    context: BuiltRagContext


class CodeRetriever(Protocol):
    """Protocol for repository code retrievers used by QA orchestration."""

    def retrieve(
        self,
        db: Session,
        repository_id: str,
        *,
        query: str,
        top_k: int | None = None,
        file_path_prefix: str | None = None,
        language: str | None = None,
        symbol_type: str | None = None,
    ) -> RagRetrievalResult:
        """Retrieve relevant, repository-isolated code chunks and built RAG context."""


class FaissRagRetriever:
    """Retrieves verified CodeChunks via M4 SemanticIndexingService without bypassing checks."""

    def __init__(
        self,
        *,
        indexing_service: SemanticIndexingService,
        settings: Settings,
    ) -> None:
        self.indexing_service = indexing_service
        self.settings = settings

    def retrieve(
        self,
        db: Session,
        repository_id: str,
        *,
        query: str,
        top_k: int | None = None,
        file_path_prefix: str | None = None,
        language: str | None = None,
        symbol_type: str | None = None,
    ) -> RagRetrievalResult:
        """Search the active non-stale FAISS index and build grounded Phase 2 context."""
        cleaned_query = query.strip()
        if not cleaned_query:
            raise RagRetrievalError("Search query must not be empty.")

        requested_k = self.settings.rag_top_k if top_k is None else top_k
        bounded_k = max(1, min(requested_k, 20))

        generation, hits = self.indexing_service.search_repository(
            db,
            repository_id,
            query=cleaned_query,
            top_k=bounded_k,
            file_path_prefix=file_path_prefix,
            language=language,
            symbol_type=symbol_type,
        )

        if generation.repository_id != repository_id:
            raise RagRetrievalError(
                "Active index generation repository mismatch detected during retrieval."
            )

        for chunk, _score in hits:
            if chunk.repository_id != repository_id or chunk.generation_id != generation.id:
                raise RagRetrievalError(
                    "Retrieved chunk violated repository or generation isolation boundaries."
                )

        raw_tuple = tuple((chunk, float(score)) for chunk, score in hits[:bounded_k])
        qualified_tuple = tuple(
            (chunk, score)
            for chunk, score in raw_tuple
            if score >= self.settings.rag_min_score
        )
        built_context = build_rag_context(
            raw_tuple,
            settings=self.settings,
            expected_repository_id=repository_id,
            expected_generation_id=generation.id,
        )

        return RagRetrievalResult(
            repository_id=repository_id,
            generation_id=generation.id,
            parse_run_id=generation.parse_run_id,
            raw_hits=raw_tuple,
            hits=qualified_tuple,
            context=built_context,
        )
