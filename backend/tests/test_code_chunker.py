"""Unit tests for code-aware AST chunking, fallback chunking, and security exclusions."""

from pathlib import Path

import pytest

from app.core.exceptions import RepositoryLimitExceededError, RepositorySecurityError
from app.embeddings.chunker import build_repository_chunks
from app.models.code_analysis import CodeSymbol
from app.models.repository import RepositoryFile


def _repo_file(rel_path: str, language: str | None = "Python", size: int = 200) -> RepositoryFile:
    return RepositoryFile(
        repository_id="repo-1",
        path=rel_path,
        name=Path(rel_path).name,
        extension=Path(rel_path).suffix,
        language=language,
        size_bytes=size,
        line_count=10,
        is_important=False,
        sha256="abc",
    )


def test_ast_aware_chunking_and_line_citations(tmp_path: Path) -> None:
    """AST symbols produce module_header, function, class header, and method chunks."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    py_file = repo_root / "auth.py"
    py_file.write_text(
        "import hmac\n"
        "TOKEN_TTL = 3600\n\n"
        "def verify_token(token: str) -> bool:\n"
        "    return bool(token)\n\n"
        "class AuthService:\n"
        "    role = 'admin'\n\n"
        "    async def login(self, user: str) -> bool:\n"
        "        return user == self.role\n",
        encoding="utf-8",
    )

    symbols = [
        CodeSymbol(
            repository_id="repo-1",
            file_path="auth.py",
            kind="function",
            name="verify_token",
            qualified_name="verify_token",
            parent_symbol=None,
            start_line=4,
            end_line=5,
        ),
        CodeSymbol(
            repository_id="repo-1",
            file_path="auth.py",
            kind="class",
            name="AuthService",
            qualified_name="AuthService",
            parent_symbol=None,
            start_line=7,
            end_line=11,
        ),
        CodeSymbol(
            repository_id="repo-1",
            file_path="auth.py",
            kind="async_method",
            name="login",
            qualified_name="AuthService.login",
            parent_symbol="AuthService",
            start_line=10,
            end_line=11,
        ),
    ]

    chunks = build_repository_chunks(
        repo_root,
        [_repo_file("auth.py")],
        symbols_by_file={"auth.py": symbols},
        parse_status_by_file={"auth.py": "parsed"},
        max_single_file_size_bytes=1_048_576,
    )

    by_type = [(c.symbol_type, c.symbol_name, c.start_line, c.end_line) for c in chunks]
    assert ("module_header", None, 1, 2) in by_type
    assert ("function", "verify_token", 4, 5) in by_type
    assert ("class", "AuthService", 7, 8) in by_type
    assert ("async_method", "AuthService.login", 10, 11) in by_type
    assert "File: auth.py" in chunks[1].embedding_text


def test_oversized_symbol_splitting_and_fallback_chunking(tmp_path: Path) -> None:
    """Large symbols split with overlap; syntax-error Python and non-Python use fallback."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir()

    big_py = repo_root / "big.py"
    body_lines = ["def big_fn():"] + [f"    x_{i} = {i}" for i in range(12)]
    big_py.write_text("\n".join(body_lines) + "\n", encoding="utf-8")

    syntax_bad = repo_root / "broken.py"
    syntax_bad.write_text("def broken(:\n    pass\n", encoding="utf-8")

    readme = repo_root / "README.md"
    readme.write_text("# Title\nLine 2\nLine 3\n", encoding="utf-8")

    chunks = build_repository_chunks(
        repo_root,
        [
            _repo_file("big.py"),
            _repo_file("broken.py"),
            _repo_file("README.md", language="Markdown"),
        ],
        symbols_by_file={
            "big.py": [
                CodeSymbol(
                    repository_id="repo-1",
                    file_path="big.py",
                    kind="function",
                    name="big_fn",
                    qualified_name="big_fn",
                    parent_symbol=None,
                    start_line=1,
                    end_line=13,
                )
            ]
        },
        parse_status_by_file={"big.py": "parsed", "broken.py": "syntax_error"},
        max_single_file_size_bytes=1_048_576,
        chunk_max_lines=5,
        chunk_fallback_lines=2,
        chunk_overlap_lines=2,
    )

    big_chunks = [c for c in chunks if c.file_path == "big.py"]
    assert len(big_chunks) >= 3
    assert all(c.symbol_name == "big_fn" for c in big_chunks)
    assert big_chunks[0].start_line == 1
    assert big_chunks[1].start_line <= big_chunks[0].end_line  # overlap preserved

    broken_chunks = [c for c in chunks if c.file_path == "broken.py"]
    assert len(broken_chunks) == 1
    assert broken_chunks[0].symbol_type == "file_window"

    md_chunks = [c for c in chunks if c.file_path == "README.md"]
    assert len(md_chunks) >= 1
    assert md_chunks[0].language == "Markdown"
    assert md_chunks[0].symbol_type == "file_window"


def test_chunker_enforces_security_and_chunk_limits(tmp_path: Path) -> None:
    """Rejects traversal paths, skips secrets/binaries, and enforces max_chunks_per_repo."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    (repo_root / "ok.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    (repo_root / ".env").write_text("SECRET=123\n", encoding="utf-8")
    (repo_root / "bin.py").write_bytes(b"abc\x00def")

    with pytest.raises(RepositorySecurityError):
        build_repository_chunks(
            repo_root,
            [_repo_file("../outside.py")],
            symbols_by_file={},
            parse_status_by_file={},
            max_single_file_size_bytes=1_048_576,
        )

    chunks = build_repository_chunks(
        repo_root,
        [_repo_file(".env", language=None), _repo_file("bin.py"), _repo_file("ok.py")],
        symbols_by_file={},
        parse_status_by_file={"ok.py": "parsed"},
        max_single_file_size_bytes=1_048_576,
    )
    assert [c.file_path for c in chunks] == ["ok.py"]

    with pytest.raises(RepositoryLimitExceededError):
        build_repository_chunks(
            repo_root,
            [_repo_file("ok.py")],
            symbols_by_file={},
            parse_status_by_file={"ok.py": "parsed"},
            max_single_file_size_bytes=1_048_576,
            chunk_fallback_lines=1,
            chunk_overlap_lines=0,
            max_chunks_per_repo=2,
        )


def test_chunker_rejects_symlink_escape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Symlink pointing outside repo_root is rejected with RepositorySecurityError."""
    outside_secret = tmp_path / "outside_secret.py"
    outside_secret.write_text("SECRET = 'top-secret'\n", encoding="utf-8")

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    escape_link = repo_root / "escape.py"

    try:
        escape_link.symlink_to(outside_secret)
    except OSError:
        escape_link.write_text("placeholder\n", encoding="utf-8")
        orig_is_symlink = Path.is_symlink
        orig_resolve = Path.resolve

        def fake_is_symlink(self: Path) -> bool:
            return True if self.name == "escape.py" else orig_is_symlink(self)

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "escape.py":
                return outside_secret.resolve()
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
        monkeypatch.setattr(Path, "resolve", fake_resolve)

    with pytest.raises(RepositorySecurityError, match="Symlink/junction escape"):
        build_repository_chunks(
            repo_root,
            [_repo_file("escape.py")],
            symbols_by_file={},
            parse_status_by_file={"escape.py": "syntax_error"},
            max_single_file_size_bytes=1_048_576,
        )
