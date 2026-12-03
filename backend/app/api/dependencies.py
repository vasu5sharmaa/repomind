"""Shared FastAPI route dependencies."""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import Settings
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
    return RepositoryIngestionService(settings=request.app.state.settings)


def get_parsing_service(request: Request) -> CodeParsingService:
    """Return configured CodeParsingService (or test-injected instance)."""
    custom_service = getattr(request.app.state, "parsing_service", None)
    if custom_service is not None:
        return custom_service
    return CodeParsingService(settings=request.app.state.settings)
