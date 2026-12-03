"""Shared FastAPI route dependencies."""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.embeddings.embedder import EmbeddingProvider, get_shared_embedding_provider
from app.embeddings.vector_store import FaissVectorStore
from app.services.indexing_service import SemanticIndexingService
from app.services.ingestion_service import RepositoryIngestionService
from app.services.parsing_service import CodeParsingService


def get_app_settings(request: Request) -> Settings:
    """Return the Settings instance attached to the active FastAPI app."""
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    """Yield a SQLAlchemy database session bound to the app's session factory."""
    session_factory = request.app.state.session_factory
    db = session_factory()
    try:
        yield db
    finally:
        db.close()


def get_ingestion_service(request: Request) -> RepositoryIngestionService:
    """Return configured RepositoryIngestionService (or test-injected instance)."""
    custom_service = getattr(request.app.state, "ingestion_service", None)
    if custom_service is not None:
        return custom_service
    return RepositoryIngestionService(
        settings=request.app.state.settings,
        vector_store=get_vector_store(request),
    )


def get_parsing_service(request: Request) -> CodeParsingService:
    """Return configured CodeParsingService (or test-injected instance)."""
    custom_service = getattr(request.app.state, "parsing_service", None)
    if custom_service is not None:
        return custom_service
    return CodeParsingService(settings=request.app.state.settings)


def get_embedding_provider(request: Request) -> EmbeddingProvider:
    """Return lazy shared EmbeddingProvider (or test-injected provider)."""
    custom_provider = getattr(request.app.state, "embedding_provider", None)
    if custom_provider is not None:
        return custom_provider
    return get_shared_embedding_provider(request.app.state.settings)


def get_vector_store(request: Request) -> FaissVectorStore:
    """Return shared FaissVectorStore attached to app state."""
    store = getattr(request.app.state, "vector_store", None)
    if store is None:
        settings: Settings = request.app.state.settings
        store = FaissVectorStore(
            indexes_dir=settings.indexes_dir,
            max_cached_indexes=settings.max_loaded_faiss_indexes,
        )
        request.app.state.vector_store = store
    return store


def get_indexing_service(request: Request) -> SemanticIndexingService:
    """Return configured SemanticIndexingService (or test-injected instance)."""
    custom_service = getattr(request.app.state, "indexing_service", None)
    if custom_service is not None:
        return custom_service
    return SemanticIndexingService(
        settings=request.app.state.settings,
        embedder=get_embedding_provider(request),
        vector_store=get_vector_store(request),
    )
