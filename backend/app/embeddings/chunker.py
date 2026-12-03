"""Code-aware AST symbol chunker with safe line-window fallback and citation tracking."""

import hashlib
import logging
import os
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.exceptions import RepositoryLimitExceededError, RepositorySecurityError
from app.models.code_analysis import CodeSymbol
from app.models.repository import RepositoryFile
from app.services.file_scanner import _validate_safe_entry, is_secret_file

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ChunkCandidate:
    """Prepared code chunk ready for batch embedding and vector indexing."""

    file_path: str
    language: str | None
    symbol_name: str | None
    symbol_type: str | None
    start_line: int
    end_line: int
    content: str
    embedding_text: str
    content_sha256: str


def _read_text_safely(file_path: Path, max_file_bytes: int) -> str | None:
    """Read a regular UTF-8 file safely with O_NOFOLLOW; return None if unreadable/binary."""
    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(file_path, open_flags)
    except OSError as exc:
        raise RepositorySecurityError(
            f"Unable to open file safely without following symlinks: '{file_path.name}'."
        ) from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RepositorySecurityError(
                f"Non-regular file rejected during chunking: '{file_path.name}'."
            )
        if st.st_size > max_file_bytes:
            return None
    except Exception:
        os.close(fd)
        raise

    with os.fdopen(fd, "rb") as handle:
        raw_bytes = handle.read(max_file_bytes + 1)

    if len(raw_bytes) > max_file_bytes or b"\x00" in raw_bytes:
        return None

    try:
        return raw_bytes.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        return None


def _format_embedding_text(
    *,
    file_path: str,
    symbol_name: str | None,
    symbol_type: str | None,
    start_line: int,
    end_line: int,
    content: str,
) -> str:
    """Prepend compact structural metadata for higher-quality semantic embeddings."""
    symbol_label = f"{symbol_name} ({symbol_type})" if symbol_name else (symbol_type or "file")
    return (
        f"File: {file_path}\n"
        f"Symbol: {symbol_label}\n"
        f"Lines: {start_line}-{end_line}\n\n"
        f"{content}"
    )


def _split_line_slice(
    lines: list[str],
    *,
    slice_start_line: int,
    slice_end_line: int,
    file_path: str,
    language: str | None,
    symbol_name: str | None,
    symbol_type: str | None,
    max_lines: int,
    max_chars: int,
    overlap_lines: int,
) -> list[ChunkCandidate]:
    """Split a 1-based inclusive line range into bounded, overlapping ChunkCandidates."""
    total_lines = len(lines)
    start_idx = max(0, slice_start_line - 1)
    end_idx = min(total_lines, slice_end_line)
    if start_idx >= end_idx:
        return []

    chunks: list[ChunkCandidate] = []
    cursor = start_idx

    while cursor < end_idx:
        char_count = 0
        window_end = cursor
        while window_end < end_idx and (window_end - cursor) < max_lines:
            next_len = len(lines[window_end]) + 1
            if window_end > cursor and (char_count + next_len) > max_chars:
                break
            char_count += next_len
            window_end += 1

        if window_end == cursor:
            window_end = cursor + 1

        raw_snippet = "\n".join(lines[cursor:window_end])
        if len(raw_snippet) > max_chars:
            raw_snippet = raw_snippet[:max_chars]

        if raw_snippet.strip():
            c_start = cursor + 1
            c_end = window_end
            chunks.append(
                ChunkCandidate(
                    file_path=file_path,
                    language=language,
                    symbol_name=symbol_name,
                    symbol_type=symbol_type,
                    start_line=c_start,
                    end_line=c_end,
                    content=raw_snippet,
                    embedding_text=_format_embedding_text(
                        file_path=file_path,
                        symbol_name=symbol_name,
                        symbol_type=symbol_type,
                        start_line=c_start,
                        end_line=c_end,
                        content=raw_snippet,
                    ),
                    content_sha256=hashlib.sha256(raw_snippet.encode("utf-8")).hexdigest(),
                )
            )

        if window_end >= end_idx:
            break

        effective_overlap = min(max(0, overlap_lines), max(0, (window_end - cursor) - 1))
        next_cursor = window_end - effective_overlap
        cursor = next_cursor if next_cursor > cursor else window_end

    return chunks


def _chunk_python_with_symbols(
    lines: list[str],
    *,
    file_path: str,
    symbols: list[CodeSymbol],
    max_lines: int,
    max_chars: int,
    overlap_lines: int,
) -> list[ChunkCandidate]:
    """Create AST-symbol-bounded chunks for a parsed Python file."""
    total_lines = len(lines)
    chunks: list[ChunkCandidate] = []
    covered_top_ranges: list[tuple[int, int]] = []

    top_functions = [
        sym
        for sym in symbols
        if sym.parent_symbol is None and sym.kind in {"function", "async_function"}
    ]
    top_classes = [
        sym
        for sym in symbols
        if sym.parent_symbol is None and sym.kind == "class"
    ]
    methods_and_nested = [
        sym
        for sym in symbols
        if sym.parent_symbol is not None
    ]

    # Collect top-level covered ranges so remaining imports/module globals form a module header
    for sym in [*top_functions, *top_classes]:
        covered_top_ranges.append((sym.start_line, sym.end_line))

    covered_line_set: set[int] = set()
    for s_line, e_line in covered_top_ranges:
        covered_line_set.update(range(s_line, e_line + 1))

    # Build contiguous uncovered module-level blocks (imports, constants, module docstring)
    uncovered_blocks: list[tuple[int, int]] = []
    block_start: int | None = None
    for line_no in range(1, total_lines + 1):
        is_covered = line_no in covered_line_set
        if not is_covered and lines[line_no - 1].strip():
            if block_start is None:
                block_start = line_no
        elif is_covered and block_start is not None:
            uncovered_blocks.append((block_start, line_no - 1))
            block_start = None
    if block_start is not None:
        uncovered_blocks.append((block_start, total_lines))

    for blk_start, blk_end in uncovered_blocks:
        # Trim trailing blank lines from uncovered block
        while blk_end >= blk_start and not lines[blk_end - 1].strip():
            blk_end -= 1
        if blk_start <= blk_end:
            chunks.extend(
                _split_line_slice(
                    lines,
                    slice_start_line=blk_start,
                    slice_end_line=blk_end,
                    file_path=file_path,
                    language="Python",
                    symbol_name=None,
                    symbol_type="module_header",
                    max_lines=max_lines,
                    max_chars=max_chars,
                    overlap_lines=overlap_lines,
                )
            )

    # Emit top-level functions
    for fn in top_functions:
        chunks.extend(
            _split_line_slice(
                lines,
                slice_start_line=fn.start_line,
                slice_end_line=fn.end_line,
                file_path=file_path,
                language="Python",
                symbol_name=fn.qualified_name,
                symbol_type=fn.kind,
                max_lines=max_lines,
                max_chars=max_chars,
                overlap_lines=overlap_lines,
            )
        )

    # Emit class headers (up to first nested method/class) or full class if no nested members
    for cls in top_classes:
        nested = [
            m
            for m in methods_and_nested
            if m.parent_symbol == cls.qualified_name
            or m.qualified_name.startswith(f"{cls.qualified_name}.")
        ]
        if nested:
            first_nested_line = min(m.start_line for m in nested)
            header_end = max(cls.start_line, first_nested_line - 1)
            while header_end > cls.start_line and not lines[header_end - 1].strip():
                header_end -= 1
            chunks.extend(
                _split_line_slice(
                    lines,
                    slice_start_line=cls.start_line,
                    slice_end_line=header_end,
                    file_path=file_path,
                    language="Python",
                    symbol_name=cls.qualified_name,
                    symbol_type="class",
                    max_lines=max_lines,
                    max_chars=max_chars,
                    overlap_lines=overlap_lines,
                )
            )
        else:
            chunks.extend(
                _split_line_slice(
                    lines,
                    slice_start_line=cls.start_line,
                    slice_end_line=cls.end_line,
                    file_path=file_path,
                    language="Python",
                    symbol_name=cls.qualified_name,
                    symbol_type="class",
                    max_lines=max_lines,
                    max_chars=max_chars,
                    overlap_lines=overlap_lines,
                )
            )

    # Emit methods and nested symbols
    for nested_sym in methods_and_nested:
        chunks.extend(
            _split_line_slice(
                lines,
                slice_start_line=nested_sym.start_line,
                slice_end_line=nested_sym.end_line,
                file_path=file_path,
                language="Python",
                symbol_name=nested_sym.qualified_name,
                symbol_type=nested_sym.kind,
                max_lines=max_lines,
                max_chars=max_chars,
                overlap_lines=overlap_lines,
            )
        )

    chunks.sort(key=lambda c: (c.start_line, c.end_line))
    return chunks


def build_repository_chunks(
    repo_root: Path,
    repo_files: list[RepositoryFile],
    *,
    symbols_by_file: dict[str, list[CodeSymbol]],
    parse_status_by_file: dict[str, str],
    max_single_file_size_bytes: int,
    chunk_max_chars: int = 1800,
    chunk_max_lines: int = 80,
    chunk_fallback_lines: int = 60,
    chunk_overlap_lines: int = 8,
    max_chunks_per_repo: int = 10000,
) -> list[ChunkCandidate]:
    """Generate safe, code-aware chunks across all scanned non-excluded repository files."""
    root_resolved = repo_root.resolve(strict=True)
    all_chunks: list[ChunkCandidate] = []

    for item in repo_files:
        rel_posix = PurePosixPath(item.path)
        if rel_posix.is_absolute() or ".." in rel_posix.parts or "\\" in item.path:
            raise RepositorySecurityError(f"Unsafe stored file path rejected: '{item.path}'.")
        if is_secret_file(item.name, item.path):
            continue

        full_path = root_resolved / item.path
        if _validate_safe_entry(full_path, root_resolved):
            continue
        if not full_path.exists():
            continue

        text = _read_text_safely(full_path, max_single_file_size_bytes)
        if text is None or not text.strip():
            continue

        lines = text.splitlines()
        if not lines:
            continue

        file_symbols = symbols_by_file.get(item.path, [])
        parse_status = parse_status_by_file.get(item.path)

        if (
            item.language == "Python"
            and parse_status == "parsed"
            and any(
                s.kind in {"function", "async_function", "class", "method", "async_method"}
                for s in file_symbols
            )
        ):
            file_chunks = _chunk_python_with_symbols(
                lines,
                file_path=item.path,
                symbols=file_symbols,
                max_lines=chunk_max_lines,
                max_chars=chunk_max_chars,
                overlap_lines=chunk_overlap_lines,
            )
        else:
            file_chunks = _split_line_slice(
                lines,
                slice_start_line=1,
                slice_end_line=len(lines),
                file_path=item.path,
                language=item.language,
                symbol_name=None,
                symbol_type="file_window",
                max_lines=chunk_fallback_lines,
                max_chars=chunk_max_chars,
                overlap_lines=chunk_overlap_lines,
            )

        if len(all_chunks) + len(file_chunks) > max_chunks_per_repo:
            raise RepositoryLimitExceededError(
                f"Repository exceeds maximum indexable chunk limit of {max_chunks_per_repo}."
            )

        all_chunks.extend(file_chunks)

    logger.info(
        "Built %d code chunks across %d repository files",
        len(all_chunks),
        len(repo_files),
    )
    return all_chunks
