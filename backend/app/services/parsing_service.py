"""Code parsing orchestration service with atomic force_reparse and strict safety checks."""

import json
import logging
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from pathlib import Path, PurePosixPath

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.analyzers.base import FileParseResult, ParserRegistry
from app.analyzers.dependency_analyzer import (
    analyze_dependencies,
    extract_declared_packages,
)
from app.analyzers.python_parser import PythonAstParser
from app.core.concurrency import HeavyJobLimiter
from app.core.config import Settings
from app.core.exceptions import (
    RepoMindError,
    RepositoryConflictError,
    RepositoryLimitExceededError,
    RepositoryNotFoundError,
    RepositoryNotParsedError,
    RepositorySecurityError,
)
from app.models.code_analysis import (
    CodeDependency,
    CodeSymbol,
    ParsedFile,
    RepositoryParseRun,
)
from app.models.repository import Repository, RepositoryFile
from app.services.file_scanner import _validate_safe_entry

logger = logging.getLogger(__name__)

_PARSE_REGISTRY_LOCK = threading.Lock()
_PARSE_LOCKS: dict[str, tuple[threading.Lock, int]] = {}


@contextmanager
def _acquire_repo_parse_lock(repository_id: str) -> Iterator[None]:
    """Serialize in-process parse_repository operations per repository without global locking."""
    with _PARSE_REGISTRY_LOCK:
        entry = _PARSE_LOCKS.get(repository_id)
        if entry is None:
            lock = threading.Lock()
            _PARSE_LOCKS[repository_id] = (lock, 1)
        else:
            lock, refcount = entry
            _PARSE_LOCKS[repository_id] = (lock, refcount + 1)

    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _PARSE_REGISTRY_LOCK:
            current = _PARSE_LOCKS.get(repository_id)
            if current is not None:
                cur_lock, refcount = current
                if refcount <= 1:
                    _PARSE_LOCKS.pop(repository_id, None)
                else:
                    _PARSE_LOCKS[repository_id] = (cur_lock, refcount - 1)


def build_default_parser_registry() -> ParserRegistry:
    """Create the default parser registry (Python AST now; extensible for Tree-sitter)."""
    registry = ParserRegistry()
    registry.register(PythonAstParser())
    return registry


class CodeParsingService:
    """Orchestrates safe static parsing, dependency resolution, and atomic DB persistence."""

    def __init__(
        self,
        settings: Settings,
        registry: ParserRegistry | None = None,
        *,
        job_limiter: HeavyJobLimiter | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry or build_default_parser_registry()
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
                f"Repository '{repository_id}' is not ready for parsing "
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

    def parse_repository(
        self,
        db: Session,
        repository_id: str,
        *,
        force_reparse: bool = False,
    ) -> tuple[RepositoryParseRun, list[ParsedFile]]:
        """Parse scanned source files and extract dependencies atomically.

        Coordinates concurrent in-process parse calls per repository_id; SQLite
        write serialization protects cross-process DB swaps atomically.
        """
        with _acquire_repo_parse_lock(repository_id):
            return self._parse_repository_locked(
                db,
                repository_id,
                force_reparse=force_reparse,
            )

    def _parse_repository_locked(
        self,
        db: Session,
        repository_id: str,
        *,
        force_reparse: bool = False,
    ) -> tuple[RepositoryParseRun, list[ParsedFile]]:
        """Execute parsing while holding the per-repository coordination lock."""
        db.expire_all()
        repository = self._get_completed_repository(db, repository_id)

        existing_run = db.scalar(
            select(RepositoryParseRun).where(
                RepositoryParseRun.repository_id == repository_id
            )
        )
        if (
            existing_run is not None
            and existing_run.status == "completed"
            and not force_reparse
        ):
            existing_files = list(
                db.scalars(
                    select(ParsedFile)
                    .where(ParsedFile.repository_id == repository_id)
                    .order_by(ParsedFile.file_path.asc())
                ).all()
            )
            return existing_run, existing_files

        repo_root = self._resolve_safe_repo_root(repository)
        repo_files = list(
            db.scalars(
                select(RepositoryFile)
                .where(RepositoryFile.repository_id == repository_id)
                .order_by(RepositoryFile.path.asc())
            ).all()
        )
        if len(repo_files) > self.settings.max_file_count:
            limit = self.settings.max_file_count
            raise RepositoryLimitExceededError(
                f"Repository exceeds maximum parseable file count of {limit}."
            )

        with self._acquire_job_slot("code parsing"):
            return self._execute_parse_and_persist(
                db,
                repository_id=repository_id,
                repo_root=repo_root,
                repo_files=repo_files,
            )

    def _execute_parse_and_persist(
        self,
        db: Session,
        *,
        repository_id: str,
        repo_root: Path,
        repo_files: list[RepositoryFile],
    ) -> tuple[RepositoryParseRun, list[ParsedFile]]:
        # Phase 1: Perform ALL parsing and dependency analysis in memory before mutating DB.
        scanned_paths = [item.path for item in repo_files]
        python_paths = [item.path for item in repo_files if item.language == "Python"]
        declared_packages = extract_declared_packages(
            repo_root,
            scanned_paths,
            max_file_bytes=self.settings.max_single_file_size_bytes,
        )

        parse_results: list[FileParseResult] = []
        parsed_file_rows: list[ParsedFile] = []
        parsed_count = 0
        failed_count = 0
        skipped_count = 0
        unsupported_count = 0

        for item in repo_files:
            parser = self.registry.get(item.language)
            if parser is None:
                unsupported_count += 1
                parsed_file_rows.append(
                    ParsedFile(
                        repository_id=repository_id,
                        file_path=item.path,
                        language=item.language,
                        parse_status="unsupported",
                        error_message=None,
                        symbol_count=0,
                        import_count=0,
                    )
                )
                continue

            rel_posix = PurePosixPath(item.path)
            if rel_posix.is_absolute() or ".." in rel_posix.parts or "\\" in item.path:
                raise RepositorySecurityError(f"Unsafe stored file path rejected: '{item.path}'.")

            full_path = repo_root / item.path
            if _validate_safe_entry(full_path, repo_root):
                skipped_count += 1
                parsed_file_rows.append(
                    ParsedFile(
                        repository_id=repository_id,
                        file_path=item.path,
                        language=item.language,
                        parse_status="skipped",
                        error_message="Symlink or junction skipped.",
                        symbol_count=0,
                        import_count=0,
                    )
                )
                continue

            if not full_path.exists():
                skipped_count += 1
                parsed_file_rows.append(
                    ParsedFile(
                        repository_id=repository_id,
                        file_path=item.path,
                        language=item.language,
                        parse_status="skipped",
                        error_message="File no longer present in workspace.",
                        symbol_count=0,
                        import_count=0,
                    )
                )
                continue

            file_result = parser.parse_file(
                full_path,
                item.path,
                max_file_bytes=self.settings.max_single_file_size_bytes,
            )
            parse_results.append(file_result)

            if file_result.parse_status == "parsed":
                parsed_count += 1
            elif file_result.parse_status == "skipped":
                skipped_count += 1
            else:
                failed_count += 1

            parsed_file_rows.append(
                ParsedFile(
                    repository_id=repository_id,
                    file_path=file_result.file_path,
                    language=file_result.language,
                    parse_status=file_result.parse_status,
                    error_message=file_result.error_message,
                    symbol_count=len(file_result.symbols),
                    import_count=len(file_result.imports),
                )
            )

        dep_analysis = analyze_dependencies(
            parse_results,
            python_file_paths=python_paths,
            declared_packages=declared_packages,
        )

        symbol_rows: list[CodeSymbol] = []
        for res in parse_results:
            for sym in res.symbols:
                symbol_rows.append(
                    CodeSymbol(
                        repository_id=repository_id,
                        file_path=sym.file_path,
                        kind=sym.kind,
                        name=sym.name,
                        qualified_name=sym.qualified_name,
                        parent_symbol=sym.parent_symbol,
                        start_line=sym.start_line,
                        end_line=sym.end_line,
                        arguments_json=json.dumps([asdict(arg) for arg in sym.arguments]),
                        decorators_json=json.dumps(sym.decorators),
                        return_annotation=sym.return_annotation,
                        docstring=sym.docstring,
                        is_async=sym.is_async,
                    )
                )

        dependency_rows = [
            CodeDependency(
                repository_id=repository_id,
                source_file=dep.source_file,
                target_file=dep.target_file,
                target_module=dep.target_module,
                imported_names_json=json.dumps(dep.imported_names),
                category=dep.category,
                resolution_status=dep.resolution_status,
                relative_level=dep.relative_level,
                line_number=dep.line_number,
            )
            for dep in dep_analysis.dependencies
        ]

        parse_run = RepositoryParseRun(
            id=str(uuid.uuid4()),
            repository_id=repository_id,
            status="completed",
            parsed_files_count=parsed_count,
            failed_files_count=failed_count,
            skipped_files_count=skipped_count,
            unsupported_files_count=unsupported_count,
            total_symbols=len(symbol_rows),
            total_dependencies=len(dependency_rows),
            external_packages_json=json.dumps(dep_analysis.external_packages),
            stdlib_modules_json=json.dumps(dep_analysis.stdlib_modules),
            unresolved_imports_json=json.dumps(dep_analysis.unresolved_imports),
            file_edges_json=json.dumps([asdict(edge) for edge in dep_analysis.file_edges]),
            circular_cycles_json=json.dumps(dep_analysis.circular_cycles),
            scc_groups_json=json.dumps(dep_analysis.strongly_connected_groups),
            cycles_truncated=dep_analysis.cycles_truncated,
            error_message=None,
        )

        # Phase 2: Atomic swap in DB — rollback preserves previous successful state on failure.
        try:
            db.expire_all()
            current_repo = db.get(Repository, repository_id)
            if current_repo is None or current_repo.status != "completed":
                raise RepositoryConflictError(
                    f"Repository '{repository_id}' changed state while parsing was in progress."
                )
            db.execute(delete(CodeDependency).where(CodeDependency.repository_id == repository_id))
            db.execute(delete(CodeSymbol).where(CodeSymbol.repository_id == repository_id))
            db.execute(delete(ParsedFile).where(ParsedFile.repository_id == repository_id))
            db.execute(
                delete(RepositoryParseRun).where(
                    RepositoryParseRun.repository_id == repository_id
                )
            )
            db.flush()

            db.add(parse_run)
            db.add_all(parsed_file_rows)
            db.add_all(symbol_rows)
            db.add_all(dependency_rows)
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            logger.exception("Atomic parse persistence failed for repository %s", repository_id)
            raise RepoMindError(
                "Failed to persist parsed repository artifacts; previous results preserved.",
                status_code=500,
                error_code="parse_persistence_failed",
            ) from exc

        db.refresh(parse_run)
        logger.info(
            "Parsed repo %s: %d parsed, %d failed, %d symbols, %d deps, %d cycles",
            repository_id,
            parsed_count,
            failed_count,
            len(symbol_rows),
            len(dependency_rows),
            len(dep_analysis.circular_cycles),
        )
        return parse_run, parsed_file_rows

    def get_parse_status(
        self,
        db: Session,
        repository_id: str,
    ) -> RepositoryParseRun | None:
        """Inspect persisted parse run metadata without triggering parsing."""
        repository = db.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")
        return db.scalar(
            select(RepositoryParseRun).where(RepositoryParseRun.repository_id == repository_id)
        )

    def require_parsed_run(self, db: Session, repository_id: str) -> RepositoryParseRun:
        """Return completed parse run or raise RepositoryNotParsedError (lazy off by default)."""
        self._get_completed_repository(db, repository_id)
        parse_run = db.scalar(
            select(RepositoryParseRun).where(
                RepositoryParseRun.repository_id == repository_id,
                RepositoryParseRun.status == "completed",
            )
        )
        if parse_run is not None:
            return parse_run

        if self.settings.auto_parse_on_read:
            run, _ = self.parse_repository(db, repository_id)
            return run

        raise RepositoryNotParsedError(
            f"Repository '{repository_id}' has not been parsed yet. "
            f"Trigger parsing via POST /api/repositories/{repository_id}/parse."
        )

    def list_symbols(
        self,
        db: Session,
        repository_id: str,
        *,
        file_path: str | None = None,
        kind: str | None = None,
        name: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[CodeSymbol], int]:
        """Query extracted code symbols for a parsed repository."""
        self.require_parsed_run(db, repository_id)

        filters = [CodeSymbol.repository_id == repository_id]
        if file_path:
            cleaned = file_path.strip().lstrip("/")
            if ".." in cleaned or "\\" in cleaned:
                raise RepositorySecurityError("Invalid file_path filter.")
            filters.append(CodeSymbol.file_path == cleaned)
        if kind:
            filters.append(func.lower(CodeSymbol.kind) == kind.strip().lower())
        if name:
            filters.append(
                func.lower(CodeSymbol.name).contains(name.strip().lower(), autoescape=True)
            )

        total = db.scalar(select(func.count()).select_from(CodeSymbol).where(*filters)) or 0
        rows = list(
            db.scalars(
                select(CodeSymbol)
                .where(*filters)
                .order_by(CodeSymbol.file_path.asc(), CodeSymbol.start_line.asc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return rows, int(total)

    def list_imports(
        self,
        db: Session,
        repository_id: str,
        *,
        file_path: str | None = None,
        category: str | None = None,
        resolution_status: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[CodeDependency], int]:
        """Query extracted imports and dependency classifications for a parsed repository."""
        self.require_parsed_run(db, repository_id)

        filters = [CodeDependency.repository_id == repository_id]
        if file_path:
            cleaned = file_path.strip().lstrip("/")
            if ".." in cleaned or "\\" in cleaned:
                raise RepositorySecurityError("Invalid file_path filter.")
            filters.append(CodeDependency.source_file == cleaned)
        if category:
            filters.append(func.lower(CodeDependency.category) == category.strip().lower())
        if resolution_status:
            filters.append(
                func.lower(CodeDependency.resolution_status) == resolution_status.strip().lower()
            )

        total = db.scalar(select(func.count()).select_from(CodeDependency).where(*filters)) or 0
        rows = list(
            db.scalars(
                select(CodeDependency)
                .where(*filters)
                .order_by(CodeDependency.source_file.asc(), CodeDependency.line_number.asc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return rows, int(total)

    def get_dependencies_summary(
        self,
        db: Session,
        repository_id: str,
    ) -> RepositoryParseRun:
        """Return repository dependency graph, external packages, and circular cycles."""
        return self.require_parsed_run(db, repository_id)
