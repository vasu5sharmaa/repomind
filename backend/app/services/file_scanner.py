"""Safe repository file scanner with exclusion rules, size caps, and path checks."""

import hashlib
import logging
import os
import stat
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.exceptions import RepositoryLimitExceededError, RepositorySecurityError
from app.services.language_detector import detect_language, is_important_file

logger = logging.getLogger(__name__)

EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "env",
        ".env",
        "__pycache__",
        "build",
        "dist",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".eggs",
        ".next",
        ".nuxt",
        "coverage",
        "htmlcov",
        "target",
        "out",
        "vendor",
    }
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".bmp",
        ".webp",
        ".ico",
        ".tiff",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".a",
        ".o",
        ".obj",
        ".lib",
        ".bin",
        ".pyc",
        ".pyo",
        ".pyd",
        ".class",
        ".jar",
        ".war",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        ".mp3",
        ".mp4",
        ".wav",
        ".avi",
        ".mov",
        ".mkv",
        ".flac",
        ".ogg",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".pkl",
        ".pickle",
        ".onnx",
        ".pt",
        ".pth",
        ".safetensors",
        ".h5",
        ".parquet",
        ".wasm",
    }
)

SECRET_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".htpasswd",
        ".git-credentials",
        ".pgpass",
        ".my.cnf",
        ".dockercfg",
        "auth.json",
        "kubeconfig",
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
        "secrets.toml",
        "secrets.ini",
        "secrets.env",
        "vault.yml",
        "vault.yaml",
        "credentials.json",
        "serviceaccountkey.json",
        "terraform.tfvars",
    }
)

SECRET_PREFIXES: tuple[str, ...] = (
    ".env.",
    "id_rsa",
    "id_ed25519",
    "id_dsa",
    "id_ecdsa",
    "aws_credentials",
)

SECRET_SUFFIXES: tuple[str, ...] = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".secrets",
    ".kdbx",
    ".ppk",
    ".ovpn",
    ".der",
    ".kubeconfig",
    ".tfvars",
    ".tfstate",
    ".tfstate.backup",
    ".token",
)

SECRET_REL_PATHS: frozenset[str] = frozenset(
    {
        ".aws/credentials",
        ".aws/config",
        ".docker/config.json",
        ".ssh/config",
        ".ssh/authorized_keys",
        ".ssh/known_hosts",
    }
)


@dataclass(frozen=True, slots=True)
class ScannedFile:
    """Metadata for a single validated text/source file in a repository."""

    path: str
    name: str
    extension: str
    language: str | None
    size_bytes: int
    line_count: int
    is_important: bool
    sha256: str


@dataclass(frozen=True, slots=True)
class ScanResult:
    """Aggregate result of scanning a repository directory."""

    files: list[ScannedFile]
    total_files: int
    total_size_bytes: int
    total_lines: int
    excluded_files_count: int
    excluded_reasons: dict[str, int]
    languages: dict[str, dict[str, int | float]]
    important_files: list[str]
    structure: dict[str, object]


def is_secret_file(filename: str, rel_posix_path: str | None = None) -> bool:
    """Return True if a filename or relative path matches secret/private-key patterns."""
    lower_name = filename.lower()
    if rel_posix_path and rel_posix_path.lower() in SECRET_REL_PATHS:
        return True
    if lower_name in SECRET_FILENAMES:
        return True
    if lower_name.startswith(SECRET_PREFIXES):
        return True
    if lower_name.endswith(SECRET_SUFFIXES):
        return True
    if (
        "service-account" in lower_name or "service_account" in lower_name
    ) and lower_name.endswith(".json"):
        return True
    return False


def _is_reparse_or_symlink(entry_path: Path) -> bool:
    """Detect POSIX symlinks as well as Windows junctions and NTFS reparse points."""
    if entry_path.is_symlink():
        return True
    is_junction_fn = getattr(os.path, "isjunction", None)
    if callable(is_junction_fn) and is_junction_fn(entry_path):
        return True
    try:
        st = entry_path.lstat()
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse_flag and (attrs & reparse_flag))


def _is_binary_bytes(sample: bytes) -> bool:
    """Detect binary content by null-byte presence or invalid UTF-8 sequences."""
    if b"\x00" in sample:
        return True
    if not sample:
        return False

    # Trim up to 3 trailing bytes in case the 8 KiB chunk cut mid-UTF-8 character
    for trim in range(min(4, len(sample))):
        chunk = sample[: len(sample) - trim] if trim else sample
        try:
            chunk.decode("utf-8", errors="strict")
            return False
        except UnicodeDecodeError as exc:
            # If the error is NOT at the very end of the chunk, it is non-UTF-8/binary
            if exc.end < len(chunk):
                return True
    return True


def _validate_safe_entry(entry_path: Path, root_resolved: Path) -> bool:
    """Verify an entry does not escape root_resolved; return True if symlink/junction."""
    if _is_reparse_or_symlink(entry_path):
        try:
            target = entry_path.resolve(strict=False)
        except OSError as exc:
            raise RepositorySecurityError(
                f"Unresolvable symlink or junction detected: '{entry_path.name}'."
            ) from exc

        if not target.is_relative_to(root_resolved):
            raise RepositorySecurityError(
                f"Symlink/junction escape detected for '{entry_path.name}' "
                "pointing outside repository root."
            )
        return True

    resolved = entry_path.resolve(strict=False)
    if not resolved.is_relative_to(root_resolved):
        raise RepositorySecurityError(
            f"Path traversal detected for '{entry_path}' outside repository root."
        )
    return False


def _measure_excluded_dir_usage(
    excluded_dir: Path,
    root_resolved: Path,
    *,
    max_bytes: int,
    max_entries: int,
) -> tuple[int, int]:
    """Measure extracted disk usage inside an excluded dir while guarding against escapes."""
    total_bytes = 0
    total_entries = 0

    for dirpath, dirnames, filenames in os.walk(excluded_dir, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        _validate_safe_entry(current_dir, root_resolved)

        kept_dirs: list[str] = []
        for dirname in dirnames:
            total_entries += 1
            if total_entries > max_entries:
                raise RepositoryLimitExceededError(
                    "Repository exceeds maximum inspected directory entry budget."
                )
            subdir = current_dir / dirname
            if _validate_safe_entry(subdir, root_resolved):
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in filenames:
            total_entries += 1
            if total_entries > max_entries:
                raise RepositoryLimitExceededError(
                    "Repository exceeds maximum inspected directory entry budget."
                )
            file_path = current_dir / filename
            if _validate_safe_entry(file_path, root_resolved):
                continue
            total_bytes += file_path.lstat().st_size
            if total_bytes > max_bytes:
                limit_mb = max_bytes // (1024 * 1024)
                raise RepositoryLimitExceededError(
                    f"Repository extracted size exceeds maximum allowed limit of {limit_mb} MB."
                )

    return total_bytes, total_entries


def _count_lines_and_hash(file_path: Path) -> tuple[int, str, bool]:
    """Read a regular file safely without following symlinks to compute hash and line count."""
    hasher = hashlib.sha256()
    line_count = 0
    saw_bytes = False
    ends_with_newline = False
    first_chunk = True

    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(file_path, open_flags)
    except OSError as exc:
        raise RepositorySecurityError(
            f"Unable to open file safely without following symlinks: '{file_path.name}'."
        ) from exc

    try:
        fd_stat = os.fstat(fd)
        if not stat.S_ISREG(fd_stat.st_mode):
            raise RepositorySecurityError(
                f"Non-regular file rejected during scan: '{file_path.name}'."
            )
    except Exception:
        os.close(fd)
        raise

    with os.fdopen(fd, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            if first_chunk:
                first_chunk = False
                if _is_binary_bytes(chunk[:8192]):
                    return 0, "", True
            elif b"\x00" in chunk:
                return 0, "", True

            saw_bytes = True
            hasher.update(chunk)
            line_count += chunk.count(b"\n")
            ends_with_newline = chunk.endswith(b"\n")

    if saw_bytes and not ends_with_newline:
        line_count += 1
    return line_count, hasher.hexdigest(), False


def _build_directory_tree(files: list[ScannedFile], repo_name: str) -> dict[str, object]:
    """Build a deterministic nested directory tree structure from scanned files."""
    root: dict[str, object] = {
        "name": repo_name,
        "path": "",
        "type": "directory",
        "children": [],
    }
    dir_index: dict[str, dict[str, object]] = {"": root}

    for scanned in files:
        parts = PurePosixPath(scanned.path).parts
        parent_path = ""
        for part in parts[:-1]:
            current_path = f"{parent_path}/{part}" if parent_path else part
            if current_path not in dir_index:
                node: dict[str, object] = {
                    "name": part,
                    "path": current_path,
                    "type": "directory",
                    "children": [],
                }
                dir_index[current_path] = node
                parent_children = dir_index[parent_path]["children"]
                assert isinstance(parent_children, list)
                parent_children.append(node)
            parent_path = current_path

        file_node: dict[str, object] = {
            "name": scanned.name,
            "path": scanned.path,
            "type": "file",
            "language": scanned.language,
            "size_bytes": scanned.size_bytes,
            "line_count": scanned.line_count,
            "is_important": scanned.is_important,
        }
        parent_children = dir_index[parent_path]["children"]
        assert isinstance(parent_children, list)
        parent_children.append(file_node)

    def _sort_tree(node: dict[str, object]) -> None:
        children = node.get("children")
        if isinstance(children, list):
            children.sort(
                key=lambda item: (
                    0 if item["type"] == "directory" else 1,
                    str(item["name"]).lower(),
                )
            )
            for child in children:
                if child["type"] == "directory":
                    _sort_tree(child)

    _sort_tree(root)
    return root


def _compute_language_breakdown(
    files: list[ScannedFile],
    total_size_bytes: int,
) -> dict[str, dict[str, int | float]]:
    """Aggregate file count, byte size, line count, and share percentage per language."""
    stats: dict[str, dict[str, int | float]] = {}
    for item in files:
        lang = item.language or "Other"
        bucket = stats.setdefault(
            lang,
            {"file_count": 0, "size_bytes": 0, "line_count": 0, "percentage": 0.0},
        )
        bucket["file_count"] = int(bucket["file_count"]) + 1
        bucket["size_bytes"] = int(bucket["size_bytes"]) + item.size_bytes
        bucket["line_count"] = int(bucket["line_count"]) + item.line_count

    for bucket in stats.values():
        if total_size_bytes > 0:
            bucket["percentage"] = round((int(bucket["size_bytes"]) / total_size_bytes) * 100, 2)
        else:
            bucket["percentage"] = 0.0

    return dict(
        sorted(stats.items(), key=lambda pair: (-int(pair[1]["size_bytes"]), pair[0]))
    )


def scan_repository(
    repo_root: Path,
    repo_name: str,
    *,
    max_repo_size_bytes: int,
    max_file_count: int,
    max_single_file_size_bytes: int,
) -> ScanResult:
    """Safely scan a cloned repository directory without executing any repository code."""
    root_resolved = repo_root.resolve(strict=True)
    scanned_files: list[ScannedFile] = []
    excluded_reasons: Counter[str] = Counter()
    important_files: list[str] = []

    cumulative_worktree_bytes = 0
    total_included_bytes = 0
    total_lines = 0
    inspected_entries = 0
    max_inspected_entries = max(max_file_count * 10, 10_000)

    for dirpath, dirnames, filenames in os.walk(root_resolved, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        _validate_safe_entry(current_dir, root_resolved)

        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            inspected_entries += 1
            if inspected_entries > max_inspected_entries:
                raise RepositoryLimitExceededError(
                    "Repository exceeds maximum inspected directory entry budget."
                )

            subdir = current_dir / dirname
            if _validate_safe_entry(subdir, root_resolved):
                excluded_reasons["symlink"] += 1
                continue

            if dirname.lower() in EXCLUDED_DIRS:
                excluded_reasons["excluded_directory"] += 1
                if dirname.lower() == ".git":
                    _, git_entries = _measure_excluded_dir_usage(
                        subdir,
                        root_resolved,
                        max_bytes=max_repo_size_bytes,
                        max_entries=max_inspected_entries - inspected_entries,
                    )
                    inspected_entries += git_entries
                else:
                    remaining_budget = max_repo_size_bytes - cumulative_worktree_bytes
                    dir_bytes, dir_entries = _measure_excluded_dir_usage(
                        subdir,
                        root_resolved,
                        max_bytes=max(0, remaining_budget),
                        max_entries=max_inspected_entries - inspected_entries,
                    )
                    cumulative_worktree_bytes += dir_bytes
                    inspected_entries += dir_entries
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            inspected_entries += 1
            if inspected_entries > max_inspected_entries:
                raise RepositoryLimitExceededError(
                    "Repository exceeds maximum inspected directory entry budget."
                )

            file_path = current_dir / filename
            if _validate_safe_entry(file_path, root_resolved):
                excluded_reasons["symlink"] += 1
                continue

            rel_path = file_path.relative_to(root_resolved)
            rel_posix = PurePosixPath(*rel_path.parts).as_posix()
            if ".." in rel_path.parts:
                raise RepositorySecurityError(f"Unsafe relative path detected: '{rel_posix}'.")

            file_size = file_path.lstat().st_size
            cumulative_worktree_bytes += file_size
            if cumulative_worktree_bytes > max_repo_size_bytes:
                limit_mb = max_repo_size_bytes // (1024 * 1024)
                raise RepositoryLimitExceededError(
                    f"Repository exceeds maximum allowed size of {limit_mb} MB."
                )

            if is_secret_file(filename, rel_posix):
                excluded_reasons["secret_or_env"] += 1
                continue

            if file_size > max_single_file_size_bytes:
                excluded_reasons["file_too_large"] += 1
                continue

            suffix = PurePosixPath(filename.lower()).suffix
            if suffix in BINARY_EXTENSIONS:
                excluded_reasons["binary_file"] += 1
                continue

            line_count, sha256_hex, is_binary = _count_lines_and_hash(file_path)
            if is_binary:
                excluded_reasons["binary_file"] += 1
                continue

            if len(scanned_files) + 1 > max_file_count:
                raise RepositoryLimitExceededError(
                    f"Repository exceeds maximum allowed file count of {max_file_count} files."
                )

            language = detect_language(filename)
            important = is_important_file(rel_posix, filename)
            if important:
                important_files.append(rel_posix)

            scanned_files.append(
                ScannedFile(
                    path=rel_posix,
                    name=filename,
                    extension=suffix,
                    language=language,
                    size_bytes=file_size,
                    line_count=line_count,
                    is_important=important,
                    sha256=sha256_hex,
                )
            )
            total_included_bytes += file_size
            total_lines += line_count

    languages = _compute_language_breakdown(scanned_files, total_included_bytes)
    structure = _build_directory_tree(scanned_files, repo_name)
    excluded_total = sum(excluded_reasons.values())

    logger.info(
        "Scanned repository '%s': %d files included (%d bytes, %d lines), %d entries excluded",
        repo_name,
        len(scanned_files),
        total_included_bytes,
        total_lines,
        excluded_total,
    )

    return ScanResult(
        files=scanned_files,
        total_files=len(scanned_files),
        total_size_bytes=total_included_bytes,
        total_lines=total_lines,
        excluded_files_count=excluded_total,
        excluded_reasons=dict(sorted(excluded_reasons.items())),
        languages=languages,
        important_files=important_files,
        structure=structure,
    )
