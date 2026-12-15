"""Repository ingestion orchestration and SQLite persistence service."""

import json
import logging
import os
import shutil
import stat
import threading
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.concurrency import HeavyJobLimiter
from app.core.config import Settings
from app.core.exceptions import (
    RepositoryConflictError,
    RepositoryNotFoundError,
    RepositorySecurityError,
)
from app.embeddings.vector_store import FaissVectorStore
from app.models.architecture import RepositoryAnalysisRun
from app.models.embeddings import IndexGeneration
from app.models.repository import Repository, RepositoryFile
from app.services.file_scanner import ScanResult, _is_reparse_or_symlink, scan_repository
from app.services.github_client import (
    GitHubRepositoryFetcher,
    RepositoryFetcher,
    sanitize_error_message,
)
from app.services.url_validator import validate_branch_name, validate_github_url

logger = logging.getLogger(__name__)


def _ensure_within_parent(path: Path, expected_parent: Path) -> None:
    """Reject cleanup targets located outside expected_parent (including expected_parent itself)."""
    parent_resolved = expected_parent.resolve()
    target_resolved = path.resolve(strict=False)
    if not target_resolved.is_relative_to(parent_resolved) or target_resolved == parent_resolved:
        raise RepositorySecurityError(
            "Refused cleanup of path outside expected storage directory."
        )


def _handle_remove_readonly(func, path: str, _exc_info) -> None:
    """Clear read-only attributes on Windows (e.g., .git pack files) during cleanup."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def safe_rmtree(path: Path, *, expected_parent: Path | None = None) -> None:
    """Remove a directory tree cleanly without traversing symlinks, junctions, or parent roots."""
    if not (path.exists() or path.is_symlink() or _is_reparse_or_symlink(path)):
        return

    if path.is_symlink():
        path.unlink(missing_ok=True)
        return

    if _is_reparse_or_symlink(path):
        try:
            os.rmdir(path)
        except OSError:
            path.unlink(missing_ok=True)
        return

    if expected_parent is not None:
        _ensure_within_parent(path, expected_parent)

    try:
        shutil.rmtree(path, onexc=_handle_remove_readonly)
    except TypeError:
        # Fallback for Python < 3.12 where onerror is used instead of onexc
        shutil.rmtree(path, onerror=_handle_remove_readonly)


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


class RepositoryIngestionService:
    """Coordinates URL validation, safe cloning, scanning, and DB persistence."""

    def __init__(
        self,
        settings: Settings,
        fetcher: RepositoryFetcher | None = None,
        vector_store: FaissVectorStore | None = None,
        job_limiter: HeavyJobLimiter | None = None,
    ) -> None:
        self.settings = settings
        self.fetcher = fetcher or GitHubRepositoryFetcher(
            max_repo_size_mb=settings.max_repo_size_mb,
            request_timeout_seconds=settings.github_request_timeout_seconds,
            clone_timeout_seconds=settings.git_clone_timeout_seconds,
        )
        self.vector_store = vector_store
        self.job_limiter = job_limiter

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

    def _ensure_no_active_downstream_jobs(self, db: Session, repository_id: str) -> None:
        """Prevent force_refresh from deleting workspaces under active index or analysis runs."""
        now = datetime.now(UTC)
        active_index = db.scalar(
            select(IndexGeneration.id).where(
                IndexGeneration.repository_id == repository_id,
                IndexGeneration.status == "building",
            )
        )
        if active_index is not None:
            raise RepositoryConflictError(
                f"Cannot refresh repository '{repository_id}' while indexing is in progress."
            )
        active_analysis = db.scalar(
            select(RepositoryAnalysisRun.id).where(
                RepositoryAnalysisRun.repository_id == repository_id,
                RepositoryAnalysisRun.status.in_(("pending", "running")),
                or_(
                    RepositoryAnalysisRun.lease_expires_at.is_(None),
                    RepositoryAnalysisRun.lease_expires_at > now,
                ),
            )
        )
        if active_analysis is not None:
            raise RepositoryConflictError(
                f"Cannot refresh repository '{repository_id}' while static analysis is in progress."
            )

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
            if existing.status in {"pending", "cloning", "scanning"}:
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
            if force_refresh:
                self._ensure_no_active_downstream_jobs(db, existing.id)

        repo_id = str(uuid.uuid4())
        target_dir = (self.settings.repos_dir / repo_id).resolve()
        owner_token = uuid.uuid4().hex
        lease_delta = timedelta(seconds=self.settings.analysis_lease_seconds)

        slot_ctx = (
            self.job_limiter.acquire_slot(operation="repository ingestion")
            if self.job_limiter is not None
            else nullcontext()
        )
        with slot_ctx:
            lease_now = datetime.now(UTC)
            repository = Repository(
                id=repo_id,
                url=parsed.canonical_url,
                owner=parsed.owner,
                name=parsed.name,
                default_branch=resolved_branch,
                description=metadata.description,
                status="cloning",
                owner_token=owner_token,
                lease_expires_at=lease_now + lease_delta,
            )
            try:
                db.add(repository)
                db.commit()
                db.refresh(repository)
            except IntegrityError as exc:
                db.rollback()
                raise RepositoryConflictError(
                    f"Ingestion for '{parsed.canonical_url}' is already in progress."
                ) from exc

            stop_hb_event = threading.Event()
            hb_thread: threading.Thread | None = None
            bind = db.get_bind()
            if str(getattr(bind, "url", "")) != "sqlite:///:memory:":
                hb_factory = sessionmaker(
                    bind=bind,
                    autoflush=False,
                    autocommit=False,
                    expire_on_commit=False,
                )

                def _heartbeat_loop() -> None:
                    interval = float(self.settings.analysis_heartbeat_interval_seconds)
                    while not stop_hb_event.wait(interval):
                        hb_now = datetime.now(UTC)
                        try:
                            with hb_factory() as hb_db:
                                res = hb_db.execute(
                                    update(Repository)
                                    .execution_options(synchronize_session=False)
                                    .where(
                                        Repository.id == repo_id,
                                        Repository.owner_token == owner_token,
                                        Repository.status.in_(("pending", "cloning", "scanning")),
                                    )
                                    .values(lease_expires_at=hb_now + lease_delta)
                                )
                                hb_db.commit()
                                if (res.rowcount or 0) != 1:
                                    break
                        except SQLAlchemyError:
                            break

                hb_thread = threading.Thread(
                    target=_heartbeat_loop,
                    name=f"repomind-ingest-{repo_id[:8]}",
                    daemon=True,
                )
                hb_thread.start()

            def _stop_heartbeat() -> None:
                stop_hb_event.set()
                if hb_thread is not None and hb_thread.is_alive():
                    hb_thread.join(timeout=2.0)

            try:
                logger.info("Cloning %s into workspace %s", parsed.canonical_url, repo_id)
                self.fetcher.clone_repository(
                    parsed.clone_url,
                    target_dir,
                    branch=safe_branch,
                )

                scan_now = datetime.now(UTC)
                scan_upd = db.execute(
                    update(Repository)
                    .execution_options(synchronize_session=False)
                    .where(
                        Repository.id == repo_id,
                        Repository.owner_token == owner_token,
                        Repository.status == "cloning",
                    )
                    .values(
                        status="scanning",
                        local_path=str(target_dir),
                        lease_expires_at=scan_now + lease_delta,
                    )
                )
                if (scan_upd.rowcount or 0) != 1:
                    db.rollback()
                    raise RepositoryConflictError(
                        f"Ingestion lease for '{parsed.canonical_url}' was lost while cloning."
                    )
                db.commit()

                scan_result: ScanResult = scan_repository(
                    target_dir,
                    parsed.name,
                    max_repo_size_bytes=self.settings.max_repo_size_bytes,
                    max_file_count=self.settings.max_file_count,
                    max_single_file_size_bytes=self.settings.max_single_file_size_bytes,
                )

                _stop_heartbeat()

                comp_upd = db.execute(
                    update(Repository)
                    .execution_options(synchronize_session=False)
                    .where(
                        Repository.id == repo_id,
                        Repository.owner_token == owner_token,
                        Repository.status == "scanning",
                    )
                    .values(
                        total_files=scan_result.total_files,
                        total_size_bytes=scan_result.total_size_bytes,
                        total_lines=scan_result.total_lines,
                        excluded_files_count=scan_result.excluded_files_count,
                        languages_json=json.dumps(scan_result.languages),
                        important_files_json=json.dumps(scan_result.important_files),
                        excluded_reasons_json=json.dumps(scan_result.excluded_reasons),
                        structure_json=json.dumps(scan_result.structure),
                        status="completed",
                        error_message=None,
                        owner_token=None,
                        lease_expires_at=None,
                    )
                )
                if (comp_upd.rowcount or 0) != 1:
                    db.rollback()
                    raise RepositoryConflictError(
                        f"Ingestion lease for '{parsed.canonical_url}' was lost before completion."
                    )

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
                    self._ensure_no_active_downstream_jobs(db, existing.id)
                    old_id = existing.id
                    old_path = Path(existing.local_path) if existing.local_path else None
                    old_index_dir = self.settings.indexes_dir / old_id
                    if self.vector_store is not None:
                        self.vector_store.invalidate_repository(old_id)
                    db.delete(existing)
                    db.commit()
                    if old_path is not None:
                        try:
                            _ensure_within_parent(old_path, self.settings.repos_dir)
                            safe_rmtree(old_path)
                        except (OSError, RepositorySecurityError):
                            logger.warning("Failed to remove old workspace for %s", old_id)
                    if old_index_dir.exists() or old_index_dir.is_symlink():
                        try:
                            _ensure_within_parent(old_index_dir, self.settings.indexes_dir)
                            safe_rmtree(old_index_dir)
                        except (OSError, RepositorySecurityError):
                            logger.warning("Failed to remove old index dir for %s", old_id)
                else:
                    db.commit()

                db.expire_all()
                completed = db.get(Repository, repo_id)
                assert completed is not None
                return completed

            except Exception as exc:
                _stop_heartbeat()
                db.rollback()
                try:
                    _ensure_within_parent(target_dir, self.settings.repos_dir)
                    safe_rmtree(target_dir)
                except (OSError, RepositorySecurityError):
                    logger.exception("Failed to remove temporary clone directory for %s", repo_id)

                sanitized_err = sanitize_error_message(
                    str(exc), target_dir, self.settings.data_dir
                )
                try:
                    db.expire_all()
                    db.execute(
                        delete(RepositoryFile)
                        .execution_options(synchronize_session=False)
                        .where(RepositoryFile.repository_id == repo_id)
                    )
                    db.execute(
                        update(Repository)
                        .execution_options(synchronize_session=False)
                        .where(Repository.id == repo_id)
                        .values(
                            status="failed",
                            error_message=sanitized_err,
                            local_path=None,
                            owner_token=None,
                            lease_expires_at=None,
                            total_files=0,
                            total_size_bytes=0,
                            total_lines=0,
                            excluded_files_count=0,
                            languages_json="{}",
                            important_files_json="[]",
                            excluded_reasons_json="{}",
                            structure_json="{}",
                        )
                    )
                    db.commit()
                    db.expire_all()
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


def recover_interrupted_repositories(db: Session, settings: Settings) -> int:
    """Recover only expired/unleased interrupted ingestions and clean verified orphans."""
    current_now = datetime.now(UTC)
    candidates = list(
        db.scalars(
            select(Repository).where(Repository.status.in_(("pending", "cloning", "scanning")))
        ).all()
    )
    recovered = 0
    for repo in candidates:
        owner_pred = (
            Repository.owner_token.is_(None)
            if repo.owner_token is None
            else Repository.owner_token == repo.owner_token
        )
        res = db.execute(
            update(Repository)
            .execution_options(synchronize_session=False)
            .where(
                Repository.id == repo.id,
                Repository.status == repo.status,
                owner_pred,
                or_(
                    Repository.lease_expires_at.is_(None),
                    Repository.lease_expires_at <= current_now,
                ),
            )
            .values(
                status="failed",
                local_path=None,
                owner_token=None,
                lease_expires_at=None,
                error_message="Interrupted during server restart or process crash.",
                total_files=0,
                total_size_bytes=0,
                total_lines=0,
                excluded_files_count=0,
                languages_json="{}",
                important_files_json="[]",
                excluded_reasons_json="{}",
                structure_json="{}",
            )
        )
        if (res.rowcount or 0) == 1:
            db.execute(
                delete(RepositoryFile)
                .execution_options(synchronize_session=False)
                .where(RepositoryFile.repository_id == repo.id)
            )
            recovered += 1

    if recovered:
        db.commit()
        db.expire_all()

    repos_root = settings.repos_dir.resolve()
    if repos_root.exists():
        known_rows = list(db.execute(select(Repository.id, Repository.status)).all())
        protected_ids = {
            row_id
            for row_id, status in known_rows
            if status in ("completed", "pending", "cloning", "scanning")
        }
        for entry in list(repos_root.iterdir()):
            if _is_reparse_or_symlink(entry):
                try:
                    _ensure_within_parent(entry, repos_root)
                    safe_rmtree(entry)
                except (OSError, RepositorySecurityError):
                    logger.warning("Failed removing unsafe symlink/junction in repos_dir")
                continue
            if not entry.is_dir():
                continue
            if entry.name not in protected_ids:
                try:
                    _ensure_within_parent(entry, repos_root)
                    safe_rmtree(entry)
                    logger.info("Removed orphaned repository workspace %s", entry.name)
                except (OSError, RepositorySecurityError):
                    logger.warning("Failed to remove orphaned repository workspace %s", entry.name)

    return recovered
