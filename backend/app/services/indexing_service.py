"""Generation-based vector indexing, crash recovery, staleness tracking, and semantic search."""

import hashlib
import logging
import re
import threading
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.concurrency import HeavyJobLimiter
from app.core.config import Settings
from app.core.exceptions import (
    IndexCorruptError,
    IndexingConflictError,
    IndexStaleError,
    RepoMindError,
    RepositoryNotFoundError,
    RepositoryNotIndexedError,
    RepositoryNotParsedError,
    RepositorySecurityError,
)
from app.embeddings.chunker import build_repository_chunks
from app.embeddings.embedder import EmbeddingProvider, get_shared_embedding_provider
from app.embeddings.vector_store import FaissVectorStore
from app.models.code_analysis import CodeSymbol, ParsedFile, RepositoryParseRun
from app.models.embeddings import CodeChunk, IndexGeneration
from app.models.repository import Repository, RepositoryFile
from app.services.github_client import sanitize_error_message
from app.services.ingestion_service import safe_rmtree

logger = logging.getLogger(__name__)

_TOKEN_PATTERN = re.compile(r"\b(?:hf|gh[pousr])_[A-Za-z0-9]{6,}\b")
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-+=]+")
_PROXY_URL_PATTERN = re.compile(r"(?i)(?:https?|socks[45]?h?)://[^\s'\"<>]*proxy[^\s'\"<>]*")
_SOCKS_CRED_PATTERN = re.compile(r"(?i)(socks[45]?h?://)[^/@\s]+@")
_HOME_POSIX_PATH_PATTERN = re.compile(r"/(?:home|Users)/[^\s'\"/:]+(?:/[^\s'\"]*)*")
_HOME_WIN_PATH_PATTERN = re.compile(r"[A-Za-z]:\\Users\\[^\s'\"\\]+(?:\\[^\s'\"]*)*")


def _sanitize_index_error_message(message: str, *sensitive_paths: Path) -> str:
    """Redact credentials, tokens, proxy URLs, and host filesystem paths."""
    cleaned = sanitize_error_message(message)
    cleaned = _SOCKS_CRED_PATTERN.sub(r"\1***@", cleaned)
    cleaned = _PROXY_URL_PATTERN.sub("<redacted-proxy-url>", cleaned)
    cleaned = _BEARER_PATTERN.sub("Bearer ***", cleaned)
    cleaned = _TOKEN_PATTERN.sub("***", cleaned)

    for path in sensitive_paths:
        resolved_path = path.resolve()
        candidates = {str(resolved_path), resolved_path.as_posix()}
        if path.is_absolute():
            candidates.add(str(path))
        for candidate in candidates:
            if candidate and len(candidate) > 4:
                cleaned = cleaned.replace(candidate, "<path>")

    cleaned = _HOME_POSIX_PATH_PATTERN.sub("<path>", cleaned)
    cleaned = _HOME_WIN_PATH_PATTERN.sub("<path>", cleaned)
    return sanitize_error_message(cleaned)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def compute_repo_fingerprint(repo_files: list[RepositoryFile]) -> str:
    """Compute deterministic SHA-256 fingerprint over sorted scanned file paths and hashes."""
    hasher = hashlib.sha256()
    for item in sorted(repo_files, key=lambda f: f.path):
        hasher.update(item.path.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(item.sha256.encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()


class SemanticIndexingService:
    """Coordinates code-aware chunking, CPU embedding, generation storage, and search."""

    def __init__(
        self,
        settings: Settings,
        *,
        embedder: EmbeddingProvider | None = None,
        vector_store: FaissVectorStore | None = None,
        job_limiter: HeavyJobLimiter | None = None,
    ) -> None:
        self.settings = settings
        self.embedder = embedder or get_shared_embedding_provider(settings)
        self.vector_store = vector_store or FaissVectorStore(
            indexes_dir=settings.indexes_dir,
            max_cached_indexes=settings.max_loaded_faiss_indexes,
        )
        self.job_limiter = job_limiter

    def _acquire_job_slot(self, operation: str):
        if self.job_limiter is None:
            return nullcontext()
        return self.job_limiter.acquire_slot(operation=operation)

    def _get_completed_repository(self, db: Session, repository_id: str) -> Repository:
        repository = db.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")
        if repository.status != "completed" or not repository.local_path:
            raise RepoMindError(
                f"Repository '{repository_id}' is not ready for indexing "
                f"(status='{repository.status}').",
                status_code=409,
                error_code="repository_not_ready",
            )
        return repository

    def _resolve_safe_repo_root(self, repository: Repository) -> Path:
        assert repository.local_path is not None
        allowed_base = self.settings.repos_dir.resolve()
        try:
            repo_root = Path(repository.local_path).resolve(strict=True)
        except OSError as exc:
            raise RepoMindError(
                f"Local workspace for repository '{repository.id}' is unavailable.",
                status_code=409,
                error_code="workspace_unavailable",
            ) from exc

        if not repo_root.is_relative_to(allowed_base):
            raise RepositorySecurityError(
                f"Repository workspace path escaped configured repos dir for '{repository.id}'."
            )
        return repo_root

    def _get_expected_parse_run(
        self,
        db: Session,
        repository_id: str,
        repo_files: list[RepositoryFile],
    ) -> RepositoryParseRun | None:
        """Require completed M3 parse run when Python files exist; return None otherwise."""
        has_python = any(item.language == "Python" for item in repo_files)
        if not has_python:
            return None

        parse_run = db.scalar(
            select(RepositoryParseRun).where(
                RepositoryParseRun.repository_id == repository_id,
                RepositoryParseRun.status == "completed",
            )
        )
        if parse_run is None:
            raise RepositoryNotParsedError(
                f"Repository '{repository_id}' contains Python files and must be parsed first "
                f"via POST /api/repositories/{repository_id}/parse."
            )
        return parse_run

    def _is_generation_stale(
        self,
        generation: IndexGeneration,
        *,
        expected_parse_run_id: str | None,
        current_fingerprint: str,
    ) -> bool:
        return (
            generation.parse_run_id != expected_parse_run_id
            or generation.repo_fingerprint != current_fingerprint
            or generation.embedding_model != self.embedder.model_name
            or generation.embedding_dimension != self.embedder.dimension
        )

    def _is_generation_files_valid(self, generation: IndexGeneration) -> bool:
        try:
            self.vector_store.load_validated_index(
                gen_dir=Path(generation.index_dir),
                expected_sha256=generation.index_sha256,
                expected_dimension=generation.embedding_dimension,
                expected_count=generation.vector_count,
                expected_repository_id=generation.repository_id,
                expected_generation_id=generation.id,
            )
        except (IndexCorruptError, RepositorySecurityError) as exc:
            logger.warning(
                "Generation %s for repository %s failed integrity check: %s",
                generation.id,
                generation.repository_id,
                exc,
            )
            return False
        return True

    def index_repository(
        self,
        db: Session,
        repository_id: str,
        *,
        force_rebuild: bool = False,
    ) -> IndexGeneration:
        """Build or reuse an immutable FAISS index generation for a repository."""
        repository = self._get_completed_repository(db, repository_id)
        repo_root = self._resolve_safe_repo_root(repository)

        repo_files = list(
            db.scalars(
                select(RepositoryFile)
                .where(RepositoryFile.repository_id == repository_id)
                .order_by(RepositoryFile.path.asc())
            ).all()
        )
        parse_run = self._get_expected_parse_run(db, repository_id, repo_files)
        expected_parse_run_id = parse_run.id if parse_run is not None else None
        repo_fingerprint = compute_repo_fingerprint(repo_files)

        active_gen = db.scalar(
            select(IndexGeneration).where(
                IndexGeneration.repository_id == repository_id,
                IndexGeneration.is_active.is_(True),
            )
        )
        if (
            active_gen is not None
            and not force_rebuild
            and not self._is_generation_stale(
                active_gen,
                expected_parse_run_id=expected_parse_run_id,
                current_fingerprint=repo_fingerprint,
            )
            and self._is_generation_files_valid(active_gen)
        ):
            return active_gen

        inflight = db.scalar(
            select(IndexGeneration.id).where(
                IndexGeneration.repository_id == repository_id,
                IndexGeneration.status == "building",
            )
        )
        if inflight is not None:
            raise IndexingConflictError(
                f"Indexing for repository '{repository_id}' is already in progress."
            )

        with self._acquire_job_slot("semantic indexing"):
            return self._execute_index_build(
                db,
                repository_id=repository_id,
                repo_root=repo_root,
                repo_files=repo_files,
                parse_run=parse_run,
                expected_parse_run_id=expected_parse_run_id,
                repo_fingerprint=repo_fingerprint,
            )

    def _execute_index_build(
        self,
        db: Session,
        *,
        repository_id: str,
        repo_root: Path,
        repo_files: list[RepositoryFile],
        parse_run: RepositoryParseRun | None,
        expected_parse_run_id: str | None,
        repo_fingerprint: str,
    ) -> IndexGeneration:
        generation_id = str(uuid.uuid4())
        owner_token = uuid.uuid4().hex
        reserve_now = _utc_now()
        lease_delta = timedelta(seconds=self.settings.analysis_lease_seconds)
        gen_dir = self.vector_store.generation_dir_for(repository_id, generation_id)

        # Database-level concurrency lock enforced via unique partial index on status='building'
        building_gen = IndexGeneration(
            id=generation_id,
            repository_id=repository_id,
            parse_run_id=expected_parse_run_id,
            repo_fingerprint=repo_fingerprint,
            status="building",
            is_active=False,
            embedding_model=self.embedder.model_name,
            embedding_dimension=self.embedder.dimension,
            chunk_count=0,
            vector_count=0,
            index_dir=str(gen_dir),
            index_sha256="",
            owner_token=owner_token,
            lease_expires_at=reserve_now + lease_delta,
        )
        try:
            db.add(building_gen)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise IndexingConflictError(
                f"Indexing for repository '{repository_id}' is already in progress."
            ) from exc

        stop_hb_event = threading.Event()
        lease_lost_event = threading.Event()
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
                    hb_now = _utc_now()
                    try:
                        with hb_factory() as hb_db:
                            res = hb_db.execute(
                                update(IndexGeneration)
                                .execution_options(synchronize_session=False)
                                .where(
                                    IndexGeneration.id == generation_id,
                                    IndexGeneration.repository_id == repository_id,
                                    IndexGeneration.owner_token == owner_token,
                                    IndexGeneration.status == "building",
                                )
                                .values(lease_expires_at=hb_now + lease_delta)
                            )
                            hb_db.commit()
                            if (res.rowcount or 0) != 1:
                                lease_lost_event.set()
                                break
                    except SQLAlchemyError:
                        lease_lost_event.set()
                        break

            hb_thread = threading.Thread(
                target=_heartbeat_loop,
                name=f"repomind-index-{generation_id[:8]}",
                daemon=True,
            )
            hb_thread.start()

        def _stop_heartbeat() -> None:
            stop_hb_event.set()
            if hb_thread is not None and hb_thread.is_alive():
                hb_thread.join(timeout=2.0)

        try:
            symbols_by_file: dict[str, list[CodeSymbol]] = {}
            parse_status_by_file: dict[str, str] = {}
            if parse_run is not None:
                parsed_files = list(
                    db.scalars(
                        select(ParsedFile).where(ParsedFile.repository_id == repository_id)
                    ).all()
                )
                parse_status_by_file = {pf.file_path: pf.parse_status for pf in parsed_files}
                symbols = list(
                    db.scalars(
                        select(CodeSymbol)
                        .where(CodeSymbol.repository_id == repository_id)
                        .order_by(CodeSymbol.file_path.asc(), CodeSymbol.start_line.asc())
                    ).all()
                )
                for sym in symbols:
                    symbols_by_file.setdefault(sym.file_path, []).append(sym)

            chunks = build_repository_chunks(
                repo_root,
                repo_files,
                symbols_by_file=symbols_by_file,
                parse_status_by_file=parse_status_by_file,
                max_single_file_size_bytes=self.settings.max_single_file_size_bytes,
                chunk_max_chars=self.settings.chunk_max_chars,
                chunk_max_lines=self.settings.chunk_max_lines,
                chunk_fallback_lines=self.settings.chunk_fallback_lines,
                chunk_overlap_lines=self.settings.chunk_overlap_lines,
                max_chunks_per_repo=self.settings.max_chunks_per_repo,
            )

            vectors: list[list[float]] = []
            if chunks:
                vectors = self.embedder.embed_texts(
                    [chunk.embedding_text for chunk in chunks],
                    batch_size=self.settings.embedding_batch_size,
                )
                if len(vectors) != len(chunks):
                    raise IndexCorruptError(
                        f"Embedding count mismatch ({len(vectors)} vectors "
                        f"for {len(chunks)} chunks)."
                    )

            artifacts = self.vector_store.build_and_validate_generation(
                repository_id=repository_id,
                generation_id=generation_id,
                parse_run_id=expected_parse_run_id,
                repo_fingerprint=repo_fingerprint,
                embedding_model=self.embedder.model_name,
                dimension=self.embedder.dimension,
                vectors=vectors,
            )

            _stop_heartbeat()
            if lease_lost_event.is_set():
                raise IndexingConflictError(
                    f"Indexing lease for generation '{generation_id}' was lost before activation."
                )

            # Revalidate repository completion state & input fingerprint before atomic swap.
            db.expire_all()
            current_repo = db.get(Repository, repository_id)
            if (
                current_repo is None
                or current_repo.status != "completed"
                or not current_repo.local_path
            ):
                raise IndexingConflictError(
                    f"Repository '{repository_id}' changed state while indexing was in progress."
                )
            current_repo_files = list(
                db.scalars(
                    select(RepositoryFile)
                    .where(RepositoryFile.repository_id == repository_id)
                    .order_by(RepositoryFile.path.asc())
                ).all()
            )
            current_fingerprint = compute_repo_fingerprint(current_repo_files)
            current_parse = self._get_expected_parse_run(db, repository_id, current_repo_files)
            current_parse_id = current_parse.id if current_parse is not None else None
            if (
                current_fingerprint != repo_fingerprint
                or current_parse_id != expected_parse_run_id
            ):
                raise IndexingConflictError(
                    f"Repository '{repository_id}' parse or file state changed during indexing."
                )

            ownership_ok = db.scalar(
                select(IndexGeneration.id).where(
                    IndexGeneration.id == generation_id,
                    IndexGeneration.repository_id == repository_id,
                    IndexGeneration.owner_token == owner_token,
                    IndexGeneration.status == "building",
                )
            )
            if ownership_ok is None:
                raise IndexingConflictError(
                    f"Indexing lease for generation '{generation_id}' was lost before activation."
                )

            # Activate new generation atomically in SQLite, preserving old one on any failure
            prior_active = list(
                db.scalars(
                    select(IndexGeneration).where(
                        IndexGeneration.repository_id == repository_id,
                        IndexGeneration.is_active.is_(True),
                        IndexGeneration.id != generation_id,
                    )
                ).all()
            )
            for old in prior_active:
                old.is_active = False
                old.status = "superseded"
            db.flush()

            chunk_rows = [
                CodeChunk(
                    generation_id=generation_id,
                    repository_id=repository_id,
                    vector_id=idx,
                    file_path=chunk.file_path,
                    language=chunk.language,
                    symbol_name=chunk.symbol_name,
                    symbol_type=chunk.symbol_type,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    content=chunk.content,
                    content_sha256=chunk.content_sha256,
                )
                for idx, chunk in enumerate(chunks)
            ]
            db.add_all(chunk_rows)
            db.flush()

            act_upd = db.execute(
                update(IndexGeneration)
                .execution_options(synchronize_session=False)
                .where(
                    IndexGeneration.id == generation_id,
                    IndexGeneration.repository_id == repository_id,
                    IndexGeneration.owner_token == owner_token,
                    IndexGeneration.status == "building",
                )
                .values(
                    status="active",
                    is_active=True,
                    chunk_count=len(chunks),
                    vector_count=artifacts.vector_count,
                    index_sha256=artifacts.index_sha256,
                    activated_at=_utc_now(),
                    error_message=None,
                    owner_token=None,
                    lease_expires_at=None,
                )
            )
            if (act_upd.rowcount or 0) != 1:
                db.rollback()
                raise IndexingConflictError(
                    f"Indexing lease for generation '{generation_id}' was lost during activation."
                )

            db.commit()
            db.expire_all()
            current_gen = db.get(IndexGeneration, generation_id)
            assert current_gen is not None

        except Exception as exc:
            _stop_heartbeat()
            db.rollback()
            self.vector_store.invalidate_generation(gen_dir)
            try:
                safe_rmtree(gen_dir, expected_parent=self.settings.indexes_dir)
            except OSError:
                logger.warning("Failed to remove failed generation dir %s", gen_dir)

            try:
                fail_res = db.execute(
                    update(IndexGeneration)
                    .execution_options(synchronize_session=False)
                    .where(
                        IndexGeneration.id == generation_id,
                        IndexGeneration.repository_id == repository_id,
                        IndexGeneration.owner_token == owner_token,
                        IndexGeneration.status == "building",
                    )
                    .values(
                        status="failed",
                        is_active=False,
                        owner_token=None,
                        lease_expires_at=None,
                        error_message=_sanitize_index_error_message(
                            str(exc),
                            self.settings.data_dir,
                            self.settings.indexes_dir,
                            self.settings.repos_dir,
                            repo_root,
                            gen_dir,
                        ),
                    )
                )
                if (fail_res.rowcount or 0) == 1:
                    db.execute(
                        delete(CodeChunk)
                        .execution_options(synchronize_session=False)
                        .where(CodeChunk.generation_id == generation_id)
                    )
                db.commit()
            except SQLAlchemyError:
                db.rollback()
                logger.exception("Failed to record failed generation state for %s", generation_id)

            raise
        finally:
            _stop_heartbeat()

        # Post-activation cleanup of superseded generations (never touches active generation)
        self._cleanup_superseded_generations(
            db,
            repository_id=repository_id,
            active_id=generation_id,
        )
        logger.info(
            "Activated index generation %s for repository %s (%d chunks, %d vectors)",
            generation_id,
            repository_id,
            current_gen.chunk_count,
            current_gen.vector_count,
        )
        return current_gen

    def _cleanup_superseded_generations(
        self,
        db: Session,
        *,
        repository_id: str,
        active_id: str,
    ) -> None:
        superseded = list(
            db.scalars(
                select(IndexGeneration).where(
                    IndexGeneration.repository_id == repository_id,
                    IndexGeneration.id != active_id,
                    IndexGeneration.is_active.is_(False),
                    IndexGeneration.status != "building",
                )
            ).all()
        )
        for old in superseded:
            old_dir = Path(old.index_dir)
            self.vector_store.invalidate_generation(old_dir)
            try:
                db.delete(old)
                db.commit()
            except SQLAlchemyError:
                db.rollback()
                continue
            try:
                safe_rmtree(old_dir, expected_parent=self.settings.indexes_dir)
            except OSError:
                logger.warning("Could not delete superseded generation dir %s", old_dir)

    def get_index_status(self, db: Session, repository_id: str) -> dict[str, object]:
        """Inspect active/building generation status and staleness without modifying state."""
        repository = db.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")

        building = db.scalar(
            select(IndexGeneration).where(
                IndexGeneration.repository_id == repository_id,
                IndexGeneration.status == "building",
            )
        )
        active = db.scalar(
            select(IndexGeneration).where(
                IndexGeneration.repository_id == repository_id,
                IndexGeneration.is_active.is_(True),
            )
        )

        if active is None:
            if building is not None:
                return {
                    "repository_id": repository_id,
                    "status": "building",
                    "is_stale": False,
                    "active_generation_id": None,
                    "parse_run_id": building.parse_run_id,
                    "embedding_model": building.embedding_model,
                    "embedding_dimension": building.embedding_dimension,
                    "chunk_count": 0,
                    "vector_count": 0,
                    "indexed_at": None,
                }
            return {
                "repository_id": repository_id,
                "status": "not_indexed",
                "is_stale": False,
                "active_generation_id": None,
                "parse_run_id": None,
                "embedding_model": self.embedder.model_name,
                "embedding_dimension": self.embedder.dimension,
                "chunk_count": 0,
                "vector_count": 0,
                "indexed_at": None,
            }

        repo_files = list(
            db.scalars(
                select(RepositoryFile).where(RepositoryFile.repository_id == repository_id)
            ).all()
        )
        current_fingerprint = compute_repo_fingerprint(repo_files)
        has_python = any(item.language == "Python" for item in repo_files)
        current_parse_run = (
            db.scalar(
                select(RepositoryParseRun).where(
                    RepositoryParseRun.repository_id == repository_id,
                    RepositoryParseRun.status == "completed",
                )
            )
            if has_python
            else None
        )
        expected_parse_run_id = current_parse_run.id if current_parse_run is not None else None

        is_stale = self._is_generation_stale(
            active,
            expected_parse_run_id=expected_parse_run_id,
            current_fingerprint=current_fingerprint,
        )
        files_valid = self._is_generation_files_valid(active)

        status_label = "completed"
        if not files_valid:
            status_label = "corrupt"
        elif is_stale:
            status_label = "stale"

        return {
            "repository_id": repository_id,
            "status": status_label,
            "is_stale": is_stale,
            "active_generation_id": active.id,
            "parse_run_id": active.parse_run_id,
            "embedding_model": active.embedding_model,
            "embedding_dimension": active.embedding_dimension,
            "chunk_count": active.chunk_count,
            "vector_count": active.vector_count,
            "indexed_at": active.activated_at or active.created_at,
        }

    def search_repository(
        self,
        db: Session,
        repository_id: str,
        *,
        query: str,
        top_k: int = 10,
        file_path_prefix: str | None = None,
        language: str | None = None,
        symbol_type: str | None = None,
    ) -> tuple[IndexGeneration, list[tuple[CodeChunk, float]]]:
        """Run exact cosine similarity search against the active non-stale generation."""
        self._get_completed_repository(db, repository_id)

        normalized_prefix: str | None = None
        if file_path_prefix is not None:
            stripped_prefix = file_path_prefix.strip()
            if stripped_prefix:
                if (
                    ".." in stripped_prefix
                    or "\\" in stripped_prefix
                    or stripped_prefix.startswith("/")
                ):
                    raise RepositorySecurityError("Invalid file_path_prefix filter.")
                if PurePosixPath(stripped_prefix).is_absolute():
                    raise RepositorySecurityError("Invalid file_path_prefix filter.")
                normalized_prefix = stripped_prefix

        active = db.scalar(
            select(IndexGeneration).where(
                IndexGeneration.repository_id == repository_id,
                IndexGeneration.is_active.is_(True),
            )
        )
        if active is None:
            if self.settings.auto_index_on_search:
                active = self.index_repository(db, repository_id)
            else:
                raise RepositoryNotIndexedError(
                    f"Repository '{repository_id}' is not indexed yet. "
                    f"Trigger indexing via POST /api/repositories/{repository_id}/index."
                )

        repo_files = list(
            db.scalars(
                select(RepositoryFile).where(RepositoryFile.repository_id == repository_id)
            ).all()
        )
        current_fingerprint = compute_repo_fingerprint(repo_files)
        has_python = any(item.language == "Python" for item in repo_files)
        current_parse_run = (
            db.scalar(
                select(RepositoryParseRun).where(
                    RepositoryParseRun.repository_id == repository_id,
                    RepositoryParseRun.status == "completed",
                )
            )
            if has_python
            else None
        )
        expected_parse_run_id = current_parse_run.id if current_parse_run is not None else None

        if self._is_generation_stale(
            active,
            expected_parse_run_id=expected_parse_run_id,
            current_fingerprint=current_fingerprint,
        ):
            raise IndexStaleError(
                f"Vector index for repository '{repository_id}' is stale because repository files "
                "or parse results changed. "
                f"Rebuild via POST /api/repositories/{repository_id}/index."
            )

        index = self.vector_store.load_validated_index(
            gen_dir=Path(active.index_dir),
            expected_sha256=active.index_sha256,
            expected_dimension=active.embedding_dimension,
            expected_count=active.vector_count,
            expected_repository_id=repository_id,
            expected_generation_id=active.id,
        )

        if active.vector_count == 0 or index.ntotal == 0:
            return active, []

        allowed_ids: list[int] | None = None
        if normalized_prefix is not None or language is not None or symbol_type is not None:
            filters = [
                CodeChunk.generation_id == active.id,
                CodeChunk.repository_id == repository_id,
            ]
            if normalized_prefix is not None:
                filters.append(CodeChunk.file_path.startswith(normalized_prefix, autoescape=True))
            if language is not None:
                filters.append(func.lower(CodeChunk.language) == language.strip().lower())
            if symbol_type is not None:
                filters.append(func.lower(CodeChunk.symbol_type) == symbol_type.strip().lower())

            allowed_ids = list(
                db.scalars(select(CodeChunk.vector_id).where(*filters)).all()
            )
            if not allowed_ids:
                return active, []

        query_vectors = self.embedder.embed_texts([query], batch_size=1)
        if not query_vectors:
            return active, []

        matches = self.vector_store.search(
            index=index,
            query_vector=query_vectors[0],
            top_k=top_k,
            allowed_vector_ids=allowed_ids,
        )
        if not matches:
            return active, []

        matched_ids = [match.vector_id for match in matches]
        chunks = list(
            db.scalars(
                select(CodeChunk).where(
                    CodeChunk.generation_id == active.id,
                    CodeChunk.repository_id == repository_id,
                    CodeChunk.vector_id.in_(matched_ids),
                )
            ).all()
        )
        chunk_by_vid = {chunk.vector_id: chunk for chunk in chunks}

        ordered_results: list[tuple[CodeChunk, float]] = []
        for match in matches:
            chunk = chunk_by_vid.get(match.vector_id)
            if chunk is not None:
                ordered_results.append((chunk, match.score))
        return active, ordered_results


def recover_interrupted_index_generations(
    db: Session,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> int:
    """Recover expired 'building' rows and clean orphan dirs without touching active leases."""
    current_now = now or _utc_now()
    recovered_count = 0

    # 1. Recover ONLY unleased or expired 'building' rows using ownership-fenced updates.
    stale_builds = list(
        db.scalars(
            select(IndexGeneration).where(
                IndexGeneration.status == "building",
                or_(
                    IndexGeneration.lease_expires_at.is_(None),
                    IndexGeneration.lease_expires_at <= current_now,
                ),
            )
        ).all()
    )
    for gen in stale_builds:
        owner_pred = (
            IndexGeneration.owner_token.is_(None)
            if gen.owner_token is None
            else IndexGeneration.owner_token == gen.owner_token
        )
        upd = db.execute(
            update(IndexGeneration)
            .execution_options(synchronize_session=False)
            .where(
                IndexGeneration.id == gen.id,
                IndexGeneration.status == "building",
                owner_pred,
                or_(
                    IndexGeneration.lease_expires_at.is_(None),
                    IndexGeneration.lease_expires_at <= current_now,
                ),
            )
            .values(
                status="failed",
                is_active=False,
                owner_token=None,
                lease_expires_at=None,
                error_message="Interrupted during server restart or process crash.",
            )
        )
        if (upd.rowcount or 0) == 1:
            db.execute(
                delete(CodeChunk)
                .execution_options(synchronize_session=False)
                .where(CodeChunk.generation_id == gen.id)
            )
            recovered_count += 1
    if recovered_count:
        db.commit()
        db.expire_all()

    # 2. Protect active AND still-building generation IDs — NEVER delete active workspaces.
    protected_ids = set(
        db.scalars(
            select(IndexGeneration.id).where(
                or_(
                    IndexGeneration.is_active.is_(True),
                    IndexGeneration.status == "building",
                )
            )
        ).all()
    )
    active_repo_ids = set(db.scalars(select(Repository.id)).all())

    indexes_root = settings.indexes_dir.resolve()
    if not indexes_root.exists() or indexes_root.is_symlink():
        return recovered_count

    for repo_dir in list(indexes_root.iterdir()):
        if not (repo_dir.is_dir() or repo_dir.is_symlink()):
            continue
        if repo_dir.name not in active_repo_ids:
            try:
                safe_rmtree(repo_dir, expected_parent=indexes_root)
            except OSError:
                logger.warning("Failed to remove orphan repo index dir %s", repo_dir)
            continue

        gens_dir = repo_dir / "generations"
        if gens_dir.is_symlink():
            try:
                safe_rmtree(gens_dir, expected_parent=repo_dir)
            except OSError:
                logger.warning("Failed to remove symlinked generations dir %s", gens_dir)
            continue
        if not gens_dir.is_dir():
            continue

        for gen_dir in list(gens_dir.iterdir()):
            if not (gen_dir.is_dir() or gen_dir.is_symlink()):
                continue
            if gen_dir.name in protected_ids:
                continue
            try:
                safe_rmtree(gen_dir, expected_parent=gens_dir)
                logger.info("Removed orphan/superseded generation directory %s", gen_dir)
            except OSError:
                logger.warning("Failed to remove orphan generation dir %s", gen_dir)

    return recovered_count
