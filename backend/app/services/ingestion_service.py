"""Repository ingestion orchestration and SQLite persistence service."""

import json
import logging
import os
import shutil
import stat
import uuid
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    RepositoryConflictError,
    RepositoryNotFoundError,
    RepositorySecurityError,
)
from app.embeddings.vector_store import FaissVectorStore
from app.models.repository import Repository, RepositoryFile
from app.services.file_scanner import ScanResult, scan_repository
from app.services.github_client import (
    GitHubRepositoryFetcher,
    RepositoryFetcher,
    sanitize_error_message,
)
from app.services.url_validator import validate_branch_name, validate_github_url

logger = logging.getLogger(__name__)


def _handle_remove_readonly(func, path: str, _exc_info) -> None:
    """Clear read-only attributes on Windows (e.g., .git pack files) during cleanup."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def safe_rmtree(path: Path) -> None:
    """Remove a directory tree cleanly across Windows and POSIX platforms."""
    if not path.exists():
        return
    try:
        shutil.rmtree(path, onexc=_handle_remove_readonly)
    except TypeError:
        # Fallback for Python < 3.12 where onerror is used instead of onexc
        shutil.rmtree(path, onerror=_handle_remove_readonly)


class RepositoryIngestionService:
    """Coordinates URL validation, safe cloning, scanning, and DB persistence."""

    def __init__(
        self,
        settings: Settings,
        fetcher: RepositoryFetcher | None = None,
        vector_store: FaissVectorStore | None = None,
    ) -> None:
        self.settings = settings
        self.fetcher = fetcher or GitHubRepositoryFetcher(
            max_repo_size_mb=settings.max_repo_size_mb,
            request_timeout_seconds=settings.github_request_timeout_seconds,
            clone_timeout_seconds=settings.git_clone_timeout_seconds,
        )
        self.vector_store = vector_store

    def _find_existing_repository(
        self,
        db: Session,
        canonical_url: str,
        resolved_branch: str | None,
    ) -> Repository | None:
        """Look up the most recent matching repository record by URL and branch."""
        stmt = (
            select(Repository)
            .where(
                Repository.url == canonical_url,
                Repository.default_branch == resolved_branch,
            )
            .order_by(Repository.created_at.desc())
        )
        return db.scalars(stmt).first()

    def ingest_repository(
        self,
        db: Session,
        raw_url: str,
        *,
        branch: str | None = None,
        force_refresh: bool = False,
    ) -> Repository:
        """Validate, clone, scan, and persist a public GitHub repository."""
        parsed = validate_github_url(raw_url)
        safe_branch = validate_branch_name(branch)
        metadata = self.fetcher.fetch_metadata(parsed)
        resolved_branch = safe_branch or metadata.default_branch

        existing = self._find_existing_repository(db, parsed.canonical_url, resolved_branch)
        if existing is not None:
            if existing.status in {"cloning", "scanning"}:
                raise RepositoryConflictError(
                    f"Ingestion for '{parsed.canonical_url}' is already in progress."
                )
            if (
                existing.status == "completed"
                and not force_refresh
                and existing.local_path
                and Path(existing.local_path).exists()
            ):
                logger.info(
                    "Reusing completed repository analysis %s for %s",
                    existing.id,
                    parsed.canonical_url,
                )
                return existing

        repo_id = str(uuid.uuid4())
        target_dir = (self.settings.repos_dir / repo_id).resolve()

        repository = Repository(
            id=repo_id,
            url=parsed.canonical_url,
            owner=parsed.owner,
            name=parsed.name,
            default_branch=resolved_branch,
            description=metadata.description,
            status="cloning",
        )
        db.add(repository)
        db.commit()
        db.refresh(repository)

        try:
            logger.info("Cloning %s into workspace %s", parsed.canonical_url, repo_id)
            self.fetcher.clone_repository(
                parsed.clone_url,
                target_dir,
                branch=safe_branch,
            )

            repository.status = "scanning"
            repository.local_path = str(target_dir)
            db.commit()

            scan_result: ScanResult = scan_repository(
                target_dir,
                parsed.name,
                max_repo_size_bytes=self.settings.max_repo_size_bytes,
                max_file_count=self.settings.max_file_count,
                max_single_file_size_bytes=self.settings.max_single_file_size_bytes,
            )

            repository.total_files = scan_result.total_files
            repository.total_size_bytes = scan_result.total_size_bytes
            repository.total_lines = scan_result.total_lines
            repository.excluded_files_count = scan_result.excluded_files_count
            repository.languages_json = json.dumps(scan_result.languages)
            repository.important_files_json = json.dumps(scan_result.important_files)
            repository.excluded_reasons_json = json.dumps(scan_result.excluded_reasons)
            repository.structure_json = json.dumps(scan_result.structure)
            repository.status = "completed"
            repository.error_message = None

            file_records = [
                RepositoryFile(
                    repository_id=repo_id,
                    path=item.path,
                    name=item.name,
                    extension=item.extension,
                    language=item.language,
                    size_bytes=item.size_bytes,
                    line_count=item.line_count,
                    is_important=item.is_important,
                    sha256=item.sha256,
                )
                for item in scan_result.files
            ]
            db.add_all(file_records)

            if force_refresh and existing is not None and existing.id != repo_id:
                old_id = existing.id
                old_path = Path(existing.local_path) if existing.local_path else None
                old_index_dir = self.settings.indexes_dir / old_id
                if self.vector_store is not None:
                    self.vector_store.invalidate_repository(old_id)
                db.delete(existing)
                db.commit()
                if old_path is not None:
                    try:
                        safe_rmtree(old_path)
                    except OSError:
                        logger.warning("Failed to remove old workspace for %s", old_id)
                if old_index_dir.exists():
                    try:
                        safe_rmtree(old_index_dir)
                    except OSError:
                        logger.warning("Failed to remove old index dir for %s", old_id)
            else:
                db.commit()

            db.refresh(repository)
            return repository

        except Exception as exc:
            db.rollback()
            try:
                safe_rmtree(target_dir)
            except OSError:
                logger.exception("Failed to remove temporary clone directory for %s", repo_id)

            sanitized_err = sanitize_error_message(str(exc))
            try:
                db.execute(delete(RepositoryFile).where(RepositoryFile.repository_id == repo_id))
                persisted = db.get(Repository, repo_id)
                if persisted is not None:
                    persisted.status = "failed"
                    persisted.error_message = sanitized_err
                    persisted.local_path = None
                    persisted.total_files = 0
                    persisted.total_size_bytes = 0
                    persisted.total_lines = 0
                    persisted.excluded_files_count = 0
                    persisted.languages_json = "{}"
                    persisted.important_files_json = "[]"
                    persisted.excluded_reasons_json = "{}"
                    persisted.structure_json = "{}"
                db.commit()
            except SQLAlchemyError:
                db.rollback()
                logger.exception("Failed to persist failure cleanup state for %s", repo_id)

            logger.warning(
                "Ingestion failed for %s (%s): %s",
                parsed.canonical_url,
                repo_id,
                sanitized_err,
            )
            raise

    def get_repository(self, db: Session, repository_id: str) -> Repository:
        """Fetch a persisted repository by ID or raise RepositoryNotFoundError."""
        repository = db.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")
        return repository

    def list_repository_files(
        self,
        db: Session,
        repository_id: str,
        *,
        language: str | None = None,
        path_prefix: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[RepositoryFile], int]:
        """List scanned files for a repository with optional language and path filters."""
        self.get_repository(db, repository_id)

        filters = [RepositoryFile.repository_id == repository_id]
        if language:
            filters.append(func.lower(RepositoryFile.language) == language.lower())
        if path_prefix:
            normalized_prefix = path_prefix.strip().lstrip("/")
            if ".." in normalized_prefix or "\\" in normalized_prefix:
                raise RepositorySecurityError("Invalid path_prefix filter.")
            filters.append(RepositoryFile.path.startswith(normalized_prefix))

        total = db.scalar(select(func.count()).select_from(RepositoryFile).where(*filters)) or 0
        rows = list(
            db.scalars(
                select(RepositoryFile)
                .where(*filters)
                .order_by(RepositoryFile.path.asc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return rows, int(total)
