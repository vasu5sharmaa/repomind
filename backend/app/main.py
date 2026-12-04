"""FastAPI application entrypoint and factory."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.exceptions import RepoMindError
from app.core.logging import configure_logging
from app.database.session import create_db_engine, create_session_factory, init_db
from app.embeddings.embedder import EmbeddingProvider
from app.embeddings.vector_store import FaissVectorStore
from app.rag.llm_provider import LlmAnswerProvider
from app.rag.retriever import CodeRetriever
from app.services.architecture_analysis_service import (
    ArchitectureAnalysisService,
    recover_interrupted_analysis_runs,
)
from app.services.indexing_service import recover_interrupted_index_generations
from app.services.ingestion_service import RepositoryIngestionService

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Handle application startup and shutdown lifecycle events."""
    settings: Settings = app.state.settings
    logger.info(
        "Starting %s v%s in %s mode",
        settings.app_name,
        settings.app_version,
        settings.environment,
    )
    yield
    logger.info("Shutting down %s", settings.app_name)
    app.state.db_engine.dispose()


def create_app(
    settings: Settings | None = None,
    *,
    ingestion_service: RepositoryIngestionService | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    code_retriever: CodeRetriever | None = None,
    llm_provider: LlmAnswerProvider | None = None,
    architecture_analysis_service: ArchitectureAnalysisService | None = None,
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    resolved_settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(resolved_settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    # Recover interrupted index builds and stale abandoned analyses safely on boot
    with session_factory() as db:
        recover_interrupted_index_generations(db, resolved_settings)
        recover_interrupted_analysis_runs(db, resolved_settings)

    application = FastAPI(
        title=resolved_settings.app_name,
        description="RepoMind — AI-Powered GitHub Repository Intelligence Engine.",
        version=resolved_settings.app_version,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.db_engine = engine
    application.state.session_factory = session_factory
    application.state.vector_store = FaissVectorStore(
        indexes_dir=resolved_settings.indexes_dir,
        max_cached_indexes=resolved_settings.max_loaded_faiss_indexes,
    )
    if ingestion_service is not None:
        if ingestion_service.vector_store is None:
            ingestion_service.vector_store = application.state.vector_store
        application.state.ingestion_service = ingestion_service
    if embedding_provider is not None:
        application.state.embedding_provider = embedding_provider
    if code_retriever is not None:
        application.state.code_retriever = code_retriever
    if llm_provider is not None:
        application.state.llm_provider = llm_provider
    if architecture_analysis_service is not None:
        application.state.architecture_analysis_service = architecture_analysis_service

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def enforce_request_size_limit(request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > resolved_settings.max_request_body_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "detail": "Request payload exceeds maximum allowed size.",
                            "error_code": "request_too_large",
                        },
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={
                        "detail": "Invalid Content-Length header.",
                        "error_code": "invalid_content_length",
                    },
                )
        return await call_next(request)

    @application.exception_handler(RepoMindError)
    async def repomind_exception_handler(_request: Request, exc: RepoMindError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.message,
                "error_code": exc.error_code,
            },
        )

    application.include_router(api_router, prefix=resolved_settings.api_prefix)
    return application


app = create_app()
