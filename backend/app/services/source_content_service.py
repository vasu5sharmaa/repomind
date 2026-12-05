"""Secure, bounded, read-only source file reader scoped to scanned repositories."""

import errno
import hashlib
import os
import stat
import unicodedata
from pathlib import Path, PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analyzers.source_snapshot import _resolve_verified_repo_root
from app.core.config import Settings
from app.core.exceptions import (
    RepoMindError,
    RepositoryFileNotFoundError,
    RepositoryLimitExceededError,
    RepositoryNotFoundError,
    RepositorySecurityError,
    SourceFileStaleError,
    UnsupportedSourceFileError,
)
from app.models.repository import Repository, RepositoryFile
from app.schemas.repository import RepositoryFileContentResponse
from app.services.file_scanner import (
    BINARY_EXTENSIONS,
    EXCLUDED_DIRS,
    _is_reparse_or_symlink,
    is_secret_file,
)

_WINDOWS_RESERVED_DEVICE_NAMES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def validate_source_rel_path(raw_path: str) -> str:
    """Validate and normalize a strict repository-relative POSIX path."""
    if not isinstance(raw_path, str):
        raise RepositorySecurityError("Repository file path must be a string.")
    if not raw_path or not raw_path.strip() or raw_path != raw_path.strip():
        raise RepositorySecurityError("Repository file path must be a non-empty relative path.")
    if (
        "\x00" in raw_path
        or "\\" in raw_path
        or ":" in raw_path
        or any(ord(ch) < 32 for ch in raw_path)
    ):
        raise RepositorySecurityError("Repository file path contains invalid characters.")

    if raw_path.startswith("/"):
        raise RepositorySecurityError("Absolute repository file paths are not allowed.")
    if raw_path.endswith("/"):
        raise RepositorySecurityError("Directory paths are not valid source file targets.")

    parts = raw_path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise RepositorySecurityError("Path traversal or empty path segments are not allowed.")
    if any(part.endswith(".") or part.endswith(" ") or part != part.strip() for part in parts):
        raise RepositorySecurityError(
            "Path segments must not contain trailing dots or surrounding whitespace."
        )
    if any(
        unicodedata.normalize("NFKC", part.split(".", 1)[0]).strip().rstrip(".").upper()
        in _WINDOWS_RESERVED_DEVICE_NAMES
        for part in parts
    ):
        raise RepositorySecurityError("Reserved OS device names are not allowed in source paths.")

    return PurePosixPath(*parts).as_posix()


def _validate_safe_source_target(repo_root: Path, rel_path: str) -> tuple[Path, os.stat_result]:
    """Verify every ancestor and leaf target reside inside repo_root without links/junctions."""
    current = repo_root
    parts = rel_path.split("/")

    for part in parts[:-1]:
        current = current / part
        if _is_reparse_or_symlink(current):
            raise RepositorySecurityError(
                f"Symlink or junction detected along path '{rel_path}'."
            )
        try:
            resolved_dir = current.resolve(strict=True)
        except FileNotFoundError as exc:
            raise RepositoryFileNotFoundError(
                f"Source file '{rel_path}' was not found in the repository workspace."
            ) from exc
        except OSError as exc:
            raise RepoMindError(
                f"Source directory for '{rel_path}' is unavailable.",
                status_code=409,
                error_code="workspace_unavailable",
            ) from exc

        if not resolved_dir.is_relative_to(repo_root):
            raise RepositorySecurityError(
                f"Path escape detected along path '{rel_path}'."
            )
        if not current.is_dir():
            raise RepositoryFileNotFoundError(
                f"Source file '{rel_path}' was not found in the repository workspace."
            )

    target = current / parts[-1]
    if _is_reparse_or_symlink(target):
        raise RepositorySecurityError(
            f"Symlink or reparse point rejected for source file '{rel_path}'."
        )

    try:
        lstat_before = target.lstat()
    except FileNotFoundError as exc:
        raise RepositoryFileNotFoundError(
            f"Source file '{rel_path}' was not found in the repository workspace."
        ) from exc
    except OSError as exc:
        raise RepoMindError(
            f"Source file '{rel_path}' cannot be inspected.",
            status_code=409,
            error_code="workspace_unavailable",
        ) from exc

    if not stat.S_ISREG(lstat_before.st_mode):
        raise RepositorySecurityError(
            f"Non-regular file rejected for source path '{rel_path}'."
        )

    try:
        resolved_target = target.resolve(strict=True)
    except FileNotFoundError as exc:
        raise RepositoryFileNotFoundError(
            f"Source file '{rel_path}' was not found in the repository workspace."
        ) from exc
    except OSError as exc:
        raise RepositorySecurityError(
            f"Unresolvable path detected for source file '{rel_path}'."
        ) from exc

    if not resolved_target.is_relative_to(repo_root):
        raise RepositorySecurityError(
            f"Resolved target for '{rel_path}' escaped repository workspace."
        )

    return target, lstat_before


def _read_regular_source_bytes(
    target_path: Path,
    *,
    lstat_before: os.stat_result,
    max_bytes: int,
    rel_path: str,
) -> bytes:
    """Open regular file race-safely without following symlinks and enforce max_bytes."""
    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target_path, open_flags)
    except FileNotFoundError as exc:
        raise RepositoryFileNotFoundError(
            f"Source file '{rel_path}' was not found in the repository workspace."
        ) from exc
    except OSError as exc:
        if exc.errno == getattr(errno, "ELOOP", -1):
            raise RepositorySecurityError(
                f"Symlink or reparse point rejected for source file '{rel_path}'."
            ) from exc
        raise RepoMindError(
            f"Source file '{rel_path}' is unreadable.",
            status_code=409,
            error_code="workspace_unavailable",
        ) from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RepositorySecurityError(
                f"Non-regular file rejected for source path '{rel_path}'."
            )
        if (
            lstat_before.st_ino
            and st.st_ino
            and (st.st_dev, st.st_ino) != (lstat_before.st_dev, lstat_before.st_ino)
        ):
            raise RepositorySecurityError(
                f"File identity changed unexpectedly while opening '{rel_path}'."
            )
        if st.st_size > max_bytes:
            raise RepositoryLimitExceededError(
                f"Source file '{rel_path}' exceeds the {max_bytes}-byte safe response cap."
            )
    except Exception:
        os.close(fd)
        raise

    with os.fdopen(fd, "rb") as handle:
        raw_bytes = handle.read(max_bytes + 1)

    if len(raw_bytes) > max_bytes:
        raise RepositoryLimitExceededError(
            f"Source file '{rel_path}' exceeds the {max_bytes}-byte safe response cap."
        )
    return raw_bytes


class SourceContentService:
    """Reads bounded, hash-verified, scanned source files without code execution."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def read_repository_file_content(
        self,
        db: Session,
        repository_id: str,
        raw_path: str,
    ) -> RepositoryFileContentResponse:
        """Validate path/DB ownership/workspace safety and return decoded UTF-8 text."""
        norm_path = validate_source_rel_path(raw_path)

        repository = db.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")
        if repository.status != "completed":
            raise RepoMindError(
                f"Repository '{repository_id}' ingestion is not completed "
                f"(status='{repository.status}').",
                status_code=409,
                error_code="repository_not_ready",
            )

        stmt = select(RepositoryFile).where(
            RepositoryFile.repository_id == repository.id,
            RepositoryFile.path == norm_path,
        )
        repo_file = db.scalars(stmt).first()
        if repo_file is None:
            raise RepositoryFileNotFoundError(
                f"Source file '{norm_path}' is not in repository '{repository.id}' inventory."
            )

        posix = PurePosixPath(norm_path)
        dir_parts = {part.lower() for part in posix.parts[:-1]}
        if dir_parts & EXCLUDED_DIRS or is_secret_file(posix.name, norm_path):
            raise RepositorySecurityError(
                f"Access to excluded or secret path '{norm_path}' is denied."
            )
        if posix.suffix.lower() in BINARY_EXTENSIONS:
            raise UnsupportedSourceFileError(
                f"Binary file '{norm_path}' cannot be displayed as UTF-8 source."
            )

        max_bytes = self.settings.max_source_content_bytes
        if repo_file.size_bytes > max_bytes:
            raise RepositoryLimitExceededError(
                f"Source file '{norm_path}' exceeds the {max_bytes}-byte safe response cap."
            )

        repo_root = _resolve_verified_repo_root(repository, self.settings)
        if not repo_root.is_dir():
            raise RepoMindError(
                f"Local workspace for repository '{repository.id}' is unavailable.",
                status_code=409,
                error_code="workspace_unavailable",
            )

        target_path, lstat_before = _validate_safe_source_target(repo_root, norm_path)
        raw_bytes = _read_regular_source_bytes(
            target_path,
            lstat_before=lstat_before,
            max_bytes=max_bytes,
            rel_path=norm_path,
        )

        actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha256 != repo_file.sha256:
            raise SourceFileStaleError(
                f"Source file '{norm_path}' changed on disk since ingestion and must be re-scanned."
            )

        if b"\x00" in raw_bytes:
            raise UnsupportedSourceFileError(
                f"Source file '{norm_path}' contains binary NUL bytes and cannot be displayed."
            )

        try:
            decoded = raw_bytes.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError as exc:
            raise UnsupportedSourceFileError(
                f"Source file '{norm_path}' is not valid UTF-8 text."
            ) from exc

        return RepositoryFileContentResponse(
            repository_id=repository.id,
            file_path=norm_path,
            language=repo_file.language,
            size_bytes=len(raw_bytes),
            line_count=repo_file.line_count,
            sha256=actual_sha256,
            content=decoded,
            truncated=False,
        )
