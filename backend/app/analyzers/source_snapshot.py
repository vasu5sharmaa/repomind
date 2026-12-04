"""Bounded, repository-scoped source snapshot collection with hash and symlink checks."""

import hashlib
import logging
import os
import stat
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.config import Settings
from app.core.exceptions import (
    AnalysisStaleError,
    RepoMindError,
    RepositoryNotFoundError,
    RepositoryNotParsedError,
    RepositorySecurityError,
)
from app.models.code_analysis import RepositoryParseRun
from app.models.repository import Repository, RepositoryFile
from app.services.file_scanner import (
    BINARY_EXTENSIONS,
    EXCLUDED_DIRS,
    _is_reparse_or_symlink,
    _validate_safe_entry,
    is_secret_file,
)

logger = logging.getLogger(__name__)

_PYTHON_EXTENSIONS: frozenset[str] = frozenset({".py", ".pyw", ".pyi"})


@dataclass(frozen=True, slots=True)
class SnapshotFile:
    """Verified regular Python source file snapshot ready for AST and Ruff inspection."""

    file_path: str
    language: str
    content: str
    sha256: str
    size_bytes: int
    line_count: int


@dataclass(frozen=True, slots=True)
class SnapshotFileStatus:
    """Explicit per-file snapshot outcome (analyzed, skipped, failed, or unsupported)."""

    file_path: str
    status: str  # "analyzed" | "skipped" | "failed" | "unsupported"
    reason: str
    language: str | None = None


@dataclass(frozen=True)
class SourceSnapshot:
    """Verified, bounded collection of repository Python source files."""

    repository_id: str
    parse_run_id: str
    files: tuple[SnapshotFile, ...]
    file_statuses: tuple[SnapshotFileStatus, ...]
    total_repo_files: int
    total_source_bytes: int
    analyzed_files_count: int
    skipped_files_count: int
    failed_files_count: int
    unsupported_files_count: int
    truncated: bool
    truncation_reasons: tuple[str, ...]

    @property
    def file_paths(self) -> frozenset[str]:
        """Return immutable set of approved repository-relative snapshot file paths."""
        return frozenset(item.file_path for item in self.files)


def _validate_snapshot_rel_path(raw_path: str) -> str:
    if not isinstance(raw_path, str):
        raise RepositorySecurityError("Repository file path must be a string.")
    cleaned = raw_path.strip()
    if not cleaned:
        raise RepositorySecurityError("Repository file path must not be empty.")
    if "\x00" in cleaned or "\\" in cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise RepositorySecurityError("Repository file path contains invalid characters.")
    is_drive = len(cleaned) >= 2 and cleaned[1] == ":" and cleaned[0].isalpha()
    if cleaned.startswith("/") or is_drive:
        raise RepositorySecurityError("Absolute repository file paths are not allowed.")
    posix = PurePosixPath(cleaned)
    if any(part == ".." for part in posix.parts):
        raise RepositorySecurityError("Path traversal segments are not allowed.")
    return posix.as_posix()


def _resolve_verified_repo_root(repository: Repository, settings: Settings) -> Path:
    if not repository.local_path:
        raise RepoMindError(
            f"Workspace path for repository '{repository.id}' is unavailable.",
            status_code=409,
            error_code="workspace_unavailable",
        )
    allowed_base = settings.repos_dir.resolve()
    raw_root = Path(repository.local_path)
    if _is_reparse_or_symlink(raw_root):
        raise RepositorySecurityError(
            f"Symlink or reparse point rejected for repository workspace '{repository.id}'."
        )
    try:
        repo_root = raw_root.resolve(strict=True)
    except OSError as exc:
        raise RepoMindError(
            f"Local workspace for repository '{repository.id}' is unavailable.",
            status_code=409,
            error_code="workspace_unavailable",
        ) from exc

    if not repo_root.is_relative_to(allowed_base):
        raise RepositorySecurityError(
            f"Repository workspace escaped configured repos dir for '{repository.id}'."
        )
    return repo_root


def _is_python_file(rf: RepositoryFile, norm_path: str) -> bool:
    if (rf.language or "").lower() == "python":
        return True
    suffix = PurePosixPath(norm_path).suffix.lower()
    return suffix in _PYTHON_EXTENSIONS


def _validate_path_ancestors_safe(repo_root: Path, rel_path: str) -> Path:
    """Validate every directory component and target file stays inside repo_root without links."""
    current = repo_root
    parts = PurePosixPath(rel_path).parts
    for part in parts[:-1]:
        current = current / part
        if _validate_safe_entry(current, repo_root):
            raise RepositorySecurityError(
                f"Symlink or junction detected along path to '{rel_path}'."
            )
    target = current / parts[-1]
    if _validate_safe_entry(target, repo_root):
        raise RepositorySecurityError(
            f"Symlink or reparse point rejected for source file '{rel_path}'."
        )
    return target


def _read_verified_file_bytes(
    target_path: Path,
    *,
    max_file_bytes: int,
) -> bytes:
    """Open regular file without following symlinks and read up to max_file_bytes + 1."""
    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target_path, open_flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RepositorySecurityError("Non-regular file rejected during snapshot collection.")
        if st.st_size > max_file_bytes:
            raise ValueError("File exceeds analysis_max_file_size_bytes limit.")
    except Exception:
        os.close(fd)
        raise

    with os.fdopen(fd, "rb") as handle:
        raw_bytes = handle.read(max_file_bytes + 1)

    if len(raw_bytes) > max_file_bytes:
        raise ValueError("File exceeds analysis_max_file_size_bytes limit.")
    return raw_bytes


def collect_source_snapshot(
    *,
    repository: Repository,
    parse_run: RepositoryParseRun,
    repo_files: Sequence[RepositoryFile],
    settings: Settings,
    expected_parse_run_id: str | None = None,
) -> SourceSnapshot:
    """Collect bounded, hash-verified Python source snapshots for M6 static analysis."""
    if repository.status != "completed":
        raise RepositoryNotFoundError(
            f"Repository '{repository.id}' has not completed ingestion."
        )
    if parse_run.repository_id != repository.id:
        raise RepositorySecurityError("Parse run belongs to a different repository.")
    if parse_run.status != "completed":
        raise RepositoryNotParsedError(
            f"Repository '{repository.id}' does not have a completed parse run."
        )
    if expected_parse_run_id is not None and parse_run.id != expected_parse_run_id:
        raise AnalysisStaleError(
            "Parse run does not match the expected M3 generation."
        )

    for rf in repo_files:
        if rf.repository_id != repository.id:
            raise RepositorySecurityError(
                "Cross-repository RepositoryFile entry rejected during snapshot collection."
            )

    repo_root = _resolve_verified_repo_root(repository, settings)
    sorted_files = sorted(repo_files, key=lambda rf: _validate_snapshot_rel_path(rf.path))
    total_repo_files = len(sorted_files)

    snapshot_files: list[SnapshotFile] = []
    statuses: list[SnapshotFileStatus] = []
    total_bytes = 0
    analyzed_count = 0
    skipped_count = 0
    failed_count = 0
    unsupported_count = 0
    truncation_reasons: list[str] = []
    seen_limit_reasons: set[str] = set()

    def _record_skip(
        path: str,
        reason: str,
        lang: str | None,
        limit_note: str | None = None,
    ) -> None:
        nonlocal skipped_count
        skipped_count += 1
        statuses.append(
            SnapshotFileStatus(
                file_path=path,
                status="skipped",
                reason=reason,
                language=lang,
            )
        )
        if limit_note and limit_note not in seen_limit_reasons:
            seen_limit_reasons.add(limit_note)
            truncation_reasons.append(limit_note)

    max_files = settings.analysis_max_files
    max_single = settings.analysis_max_file_size_bytes
    max_total = settings.analysis_max_total_source_bytes

    for rf in sorted_files:
        norm_path = _validate_snapshot_rel_path(rf.path)
        posix = PurePosixPath(norm_path)
        file_name = posix.name
        dir_parts = {part.lower() for part in posix.parts[:-1]}

        if dir_parts & EXCLUDED_DIRS or is_secret_file(file_name, norm_path):
            _record_skip(norm_path, "secret_or_excluded_file", rf.language)
            continue

        if posix.suffix.lower() in BINARY_EXTENSIONS:
            _record_skip(norm_path, "binary_extension_excluded", rf.language)
            continue

        if not _is_python_file(rf, norm_path):
            unsupported_count += 1
            statuses.append(
                SnapshotFileStatus(
                    file_path=norm_path,
                    status="unsupported",
                    reason="unsupported_language",
                    language=rf.language,
                )
            )
            continue

        if len(snapshot_files) >= max_files:
            _record_skip(
                norm_path,
                "analysis_max_files_exceeded",
                rf.language,
                f"Analyzed file count capped at analysis_max_files={max_files}.",
            )
            continue

        if rf.size_bytes > max_single:
            _record_skip(
                norm_path,
                "analysis_max_file_size_exceeded",
                rf.language,
                f"Oversized file(s) exceeding {max_single} bytes skipped.",
            )
            continue

        target_path = _validate_path_ancestors_safe(repo_root, norm_path)
        try:
            raw_bytes = _read_verified_file_bytes(target_path, max_file_bytes=max_single)
        except RepositorySecurityError:
            raise
        except ValueError:
            _record_skip(
                norm_path,
                "analysis_max_file_size_exceeded",
                rf.language,
                f"Oversized file(s) exceeding {max_single} bytes skipped.",
            )
            continue
        except OSError:
            failed_count += 1
            statuses.append(
                SnapshotFileStatus(
                    file_path=norm_path,
                    status="failed",
                    reason="file_missing_or_unreadable",
                    language=rf.language,
                )
            )
            continue

        actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha256 != rf.sha256:
            raise AnalysisStaleError(
                f"Source file '{norm_path}' hash changed since repository ingestion."
            )

        if total_bytes + len(raw_bytes) > max_total:
            _record_skip(
                norm_path,
                "analysis_max_total_source_bytes_exceeded",
                rf.language,
                f"Total analyzed source bytes capped at {max_total} bytes.",
            )
            continue

        if b"\x00" in raw_bytes:
            failed_count += 1
            statuses.append(
                SnapshotFileStatus(
                    file_path=norm_path,
                    status="failed",
                    reason="binary_null_bytes_detected",
                    language=rf.language,
                )
            )
            continue

        try:
            decoded = raw_bytes.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError:
            failed_count += 1
            statuses.append(
                SnapshotFileStatus(
                    file_path=norm_path,
                    status="failed",
                    reason="invalid_utf8_encoding",
                    language=rf.language,
                )
            )
            continue

        total_bytes += len(raw_bytes)
        analyzed_count += 1
        snapshot_files.append(
            SnapshotFile(
                file_path=norm_path,
                language=rf.language or "Python",
                content=decoded,
                sha256=actual_sha256,
                size_bytes=len(raw_bytes),
                line_count=len(decoded.splitlines()),
            )
        )
        statuses.append(
            SnapshotFileStatus(
                file_path=norm_path,
                status="analyzed",
                reason="ok",
                language=rf.language or "Python",
            )
        )

    logger.debug(
        "Collected snapshot for repo %s: %d analyzed, %d skipped, %d failed, %d unsupported",
        repository.id,
        analyzed_count,
        skipped_count,
        failed_count,
        unsupported_count,
    )

    return SourceSnapshot(
        repository_id=repository.id,
        parse_run_id=parse_run.id,
        files=tuple(snapshot_files),
        file_statuses=tuple(statuses),
        total_repo_files=total_repo_files,
        total_source_bytes=total_bytes,
        analyzed_files_count=analyzed_count,
        skipped_files_count=skipped_count,
        failed_files_count=failed_count,
        unsupported_files_count=unsupported_count,
        truncated=bool(truncation_reasons),
        truncation_reasons=tuple(truncation_reasons),
    )


def verify_snapshot_unchanged(
    *,
    repository: Repository,
    snapshot: SourceSnapshot,
    settings: Settings,
    expected_repo_root: Path | None = None,
    max_verify_seconds: float = 15.0,
) -> Path:
    """Re-verify workspace identity and analyzed file SHA-256 hashes immediately before activation.

    Respects file-count, per-file byte, total source byte, and bounded time limits.
    """
    verified_root = _resolve_verified_repo_root(repository, settings)
    if expected_repo_root is not None and verified_root != expected_repo_root:
        raise AnalysisStaleError(
            "Repository workspace root changed while static analysis was executing."
        )

    max_files = settings.analysis_max_files
    if len(snapshot.files) > max_files:
        raise AnalysisStaleError("Analyzed file snapshot exceeds configured file-count budget.")

    total_bytes = 0
    deadline = time.monotonic() + max(1.0, max_verify_seconds)
    for sf in snapshot.files:
        if time.monotonic() > deadline:
            raise AnalysisStaleError(
                "Pre-activation source verification exceeded configured time budget."
            )
        norm_path = _validate_snapshot_rel_path(sf.file_path)
        target_path = _validate_path_ancestors_safe(verified_root, norm_path)
        try:
            raw_bytes = _read_verified_file_bytes(
                target_path,
                max_file_bytes=settings.analysis_max_file_size_bytes,
            )
        except RepositorySecurityError:
            raise
        except (OSError, ValueError) as exc:
            raise AnalysisStaleError(
                f"Analyzed source file '{norm_path}' changed or became unreadable "
                "prior to activation."
            ) from exc

        total_bytes += len(raw_bytes)
        if total_bytes > settings.analysis_max_total_source_bytes:
            raise AnalysisStaleError(
                "Analyzed source byte total exceeded limit during pre-activation verification."
            )

        actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha256 != sf.sha256:
            raise AnalysisStaleError(
                f"Source file '{norm_path}' changed on disk prior to analysis activation."
            )

    return verified_root
