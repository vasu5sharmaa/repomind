"""API routes for GitHub repository ingestion, inspection, files, and structure."""

import json

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_db, get_ingestion_service, get_source_content_service
from app.models.repository import Repository
from app.schemas.repository import (
    AnalyzeRepositoryRequest,
    LanguageStats,
    RepositoryDetailResponse,
    RepositoryFileContentResponse,
    RepositoryFileItem,
    RepositoryFilesResponse,
    RepositoryStructureResponse,
)
from app.services.ingestion_service import RepositoryIngestionService
from app.services.source_content_service import SourceContentService

router = APIRouter(prefix="/repositories", tags=["Repositories"])


def _to_detail_response(repository: Repository) -> RepositoryDetailResponse:
    """Serialize a Repository ORM model into RepositoryDetailResponse."""
    raw_languages = json.loads(repository.languages_json or "{}")
    languages = {
        lang: LanguageStats(**metrics)
        for lang, metrics in raw_languages.items()
    }
    return RepositoryDetailResponse(
        id=repository.id,
        url=repository.url,
        owner=repository.owner,
        name=repository.name,
        default_branch=repository.default_branch,
        description=repository.description,
        status=repository.status,
        error_message=repository.error_message,
        total_files=repository.total_files,
        total_size_bytes=repository.total_size_bytes,
        total_lines=repository.total_lines,
        excluded_files_count=repository.excluded_files_count,
        excluded_reasons=json.loads(repository.excluded_reasons_json or "{}"),
        languages=languages,
        important_files=json.loads(repository.important_files_json or "[]"),
        created_at=repository.created_at,
        updated_at=repository.updated_at,
    )


@router.post(
    "/analyze",
    response_model=RepositoryDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Analyze a public GitHub repository",
    description=(
        "Validates a public GitHub HTTPS URL, shallow-clones without executing code, "
        "scans safe source files with size/secret/traversal guards, and persists metadata."
    ),
)
def analyze_repository(
    payload: AnalyzeRepositoryRequest,
    db: Session = Depends(get_db),  # noqa: B008
    service: RepositoryIngestionService = Depends(get_ingestion_service),  # noqa: B008
) -> RepositoryDetailResponse:
    """Ingest and scan a public GitHub repository."""
    repository = service.ingest_repository(
        db,
        payload.url,
        branch=payload.branch,
        force_refresh=payload.force_refresh,
    )
    return _to_detail_response(repository)


@router.get(
    "/{repository_id}",
    response_model=RepositoryDetailResponse,
    summary="Get repository analysis summary",
)
def get_repository(
    repository_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    service: RepositoryIngestionService = Depends(get_ingestion_service),  # noqa: B008
) -> RepositoryDetailResponse:
    """Return metadata, language distribution, and status for an analyzed repository."""
    repository = service.get_repository(db, repository_id)
    return _to_detail_response(repository)


@router.get(
    "/{repository_id}/files",
    response_model=RepositoryFilesResponse,
    summary="List scanned repository files",
)
def get_repository_files(
    repository_id: str,
    language: str | None = Query(
        default=None,
        max_length=64,
        description="Filter files by detected language.",
    ),
    path_prefix: str | None = Query(
        default=None,
        max_length=1024,
        description="Filter files by relative path prefix.",
    ),
    limit: int = Query(
        default=200,
        ge=1,
        le=1000,
        description="Maximum number of files to return.",
    ),
    offset: int = Query(default=0, ge=0, description="Pagination offset."),
    db: Session = Depends(get_db),  # noqa: B008
    service: RepositoryIngestionService = Depends(get_ingestion_service),  # noqa: B008
) -> RepositoryFilesResponse:
    """Return scanned file metadata for a repository with optional filtering."""
    files, total = service.list_repository_files(
        db,
        repository_id,
        language=language,
        path_prefix=path_prefix,
        limit=limit,
        offset=offset,
    )
    return RepositoryFilesResponse(
        repository_id=repository_id,
        total=total,
        limit=limit,
        offset=offset,
        files=[
            RepositoryFileItem(
                path=item.path,
                name=item.name,
                extension=item.extension,
                language=item.language,
                size_bytes=item.size_bytes,
                line_count=item.line_count,
                is_important=item.is_important,
                sha256=item.sha256,
            )
            for item in files
        ],
    )


@router.get(
    "/{repository_id}/structure",
    response_model=RepositoryStructureResponse,
    summary="Get repository directory structure",
)
def get_repository_structure(
    repository_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    service: RepositoryIngestionService = Depends(get_ingestion_service),  # noqa: B008
) -> RepositoryStructureResponse:
    """Return the hierarchical directory tree of safe scanned files."""
    repository = service.get_repository(db, repository_id)
    return RepositoryStructureResponse(
        repository_id=repository.id,
        name=repository.name,
        total_files=repository.total_files,
        total_size_bytes=repository.total_size_bytes,
        structure=json.loads(repository.structure_json or "{}"),
    )


@router.get(
    "/{repository_id}/content",
    response_model=RepositoryFileContentResponse,
    summary="Get verified read-only source file content",
)
def get_repository_file_content(
    repository_id: str,
    path: str = Query(
        ...,
        min_length=1,
        max_length=1024,
        description="Repository-relative POSIX path of a previously scanned file.",
    ),
    db: Session = Depends(get_db),  # noqa: B008
    service: SourceContentService = Depends(get_source_content_service),  # noqa: B008
) -> RepositoryFileContentResponse:
    """Return bounded, hash-verified UTF-8 content for a scanned repository file."""
    return service.read_repository_file_content(db, repository_id, path)
