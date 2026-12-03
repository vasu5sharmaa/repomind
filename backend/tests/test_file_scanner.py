"""Unit tests for safe repository file scanning, exclusions, limits, and symlink guards."""

from pathlib import Path

import pytest

from app.core.exceptions import RepositoryLimitExceededError, RepositorySecurityError
from app.services.file_scanner import scan_repository


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_scanner_excludes_sensitive_binary_and_build_artifacts(tmp_path: Path) -> None:
    """Scanner excludes .git, node_modules, .venv, __pycache__, binaries, and secrets."""
    repo_dir = tmp_path / "sample-repo"
    _write_text(repo_dir / "README.md", "# Sample Repo\n")
    _write_text(repo_dir / "src" / "main.py", "def hello():\n    return 'world'\n")
    _write_text(repo_dir / "web" / "index.ts", "export const x: number = 1;\n")
    _write_text(repo_dir / "web" / "styles.css", "body { color: #fff; }\n")

    # Excluded directories
    _write_text(repo_dir / ".git" / "config", "[core]\n")
    _write_text(repo_dir / "node_modules" / "pkg" / "index.js", "module.exports = {};\n")
    _write_text(repo_dir / ".venv" / "lib" / "site.py", "# venv\n")
    _write_text(repo_dir / "__pycache__" / "main.cpython-312.pyc", "bytecode")
    _write_text(repo_dir / "dist" / "bundle.js", "console.log(1);\n")
    _write_text(repo_dir / "build" / "out.txt", "artifact\n")

    # Secret / env / private-key files
    _write_text(repo_dir / ".env", "SECRET=12345\n")
    _write_text(repo_dir / ".env.production", "API_KEY=xyz\n")
    _write_text(repo_dir / "certs" / "private.pem", "-----BEGIN PRIVATE KEY-----\n")
    _write_text(repo_dir / "secrets.json", '{"token": "abc"}\n')
    _write_text(repo_dir / ".aws" / "credentials", "[default]\naws_secret_access_key=abc\n")
    _write_text(repo_dir / "keys" / "deploy.ppk", "PuTTY-User-Key-File-2\n")
    _write_text(repo_dir / "infra" / "terraform.tfvars", 'db_pass = "secret"\n')

    # Binary files (extension and null-byte sniff)
    (repo_dir / "assets").mkdir(parents=True, exist_ok=True)
    (repo_dir / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    (repo_dir / "assets" / "raw.dat").write_bytes(b"hello\x00binary\x01\x02")

    result = scan_repository(
        repo_dir,
        "sample-repo",
        max_repo_size_bytes=50 * 1024 * 1024,
        max_file_count=2000,
        max_single_file_size_bytes=1_048_576,
    )

    included_paths = [item.path for item in result.files]
    assert included_paths == [
        "README.md",
        "src/main.py",
        "web/index.ts",
        "web/styles.css",
    ]
    assert result.total_files == 4
    assert "README.md" in result.important_files
    assert "src/main.py" in result.important_files
    assert "Python" in result.languages
    assert "TypeScript" in result.languages
    assert "CSS" in result.languages
    assert result.excluded_reasons["secret_or_env"] == 7
    assert result.excluded_reasons["binary_file"] == 2
    assert result.excluded_reasons["excluded_directory"] == 6
    assert result.structure["name"] == "sample-repo"
    assert result.structure["type"] == "directory"


def test_scanner_skips_single_file_exceeding_individual_limit(tmp_path: Path) -> None:
    """Individual files larger than max_single_file_size_bytes are excluded without failing."""
    repo_dir = tmp_path / "repo"
    _write_text(repo_dir / "app.py", "print('ok')\n")
    (repo_dir / "large.txt").write_bytes(b"a" * 2048)

    result = scan_repository(
        repo_dir,
        "repo",
        max_repo_size_bytes=50 * 1024 * 1024,
        max_file_count=2000,
        max_single_file_size_bytes=1024,
    )

    assert [f.path for f in result.files] == ["app.py"]
    assert result.excluded_reasons["file_too_large"] == 1


def test_scanner_rejects_oversized_repository(tmp_path: Path) -> None:
    """Repository exceeding cumulative max_repo_size_bytes raises RepositoryLimitExceededError."""
    repo_dir = tmp_path / "oversized"
    _write_text(repo_dir / "a.py", "x" * 600)
    _write_text(repo_dir / "b.py", "y" * 600)

    with pytest.raises(RepositoryLimitExceededError):
        scan_repository(
            repo_dir,
            "oversized",
            max_repo_size_bytes=1024,
            max_file_count=2000,
            max_single_file_size_bytes=1_048_576,
        )


def test_scanner_rejects_excessive_file_count(tmp_path: Path) -> None:
    """Repository exceeding max_file_count raises RepositoryLimitExceededError."""
    repo_dir = tmp_path / "many-files"
    for index in range(6):
        _write_text(repo_dir / f"file_{index}.py", f"x = {index}\n")

    with pytest.raises(RepositoryLimitExceededError):
        scan_repository(
            repo_dir,
            "many-files",
            max_repo_size_bytes=50 * 1024 * 1024,
            max_file_count=5,
            max_single_file_size_bytes=1_048_576,
        )


def test_scanner_blocks_symlink_escape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Symlinks pointing outside the repository root raise RepositorySecurityError."""
    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")

    repo_dir = tmp_path / "malicious-repo"
    _write_text(repo_dir / "main.py", "print('hello')\n")
    escape_link = repo_dir / "escape.txt"

    try:
        escape_link.symlink_to(outside_secret)
    except OSError:
        # Windows without Developer Mode may forbid creating real symlinks; simulate one safely.
        _write_text(escape_link, "placeholder")
        original_is_symlink = Path.is_symlink
        original_resolve = Path.resolve

        def fake_is_symlink(self: Path) -> bool:
            if self.name == "escape.txt":
                return True
            return original_is_symlink(self)

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "escape.txt":
                return outside_secret.resolve()
            return original_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
        monkeypatch.setattr(Path, "resolve", fake_resolve)

    with pytest.raises(RepositorySecurityError, match="Symlink/junction escape"):
        scan_repository(
            repo_dir,
            "malicious-repo",
            max_repo_size_bytes=50 * 1024 * 1024,
            max_file_count=2000,
            max_single_file_size_bytes=1_048_576,
        )


def test_scanner_rejects_oversized_excluded_directory_and_junction_escape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Excluded directories count toward total extracted size; junctions are blocked."""
    repo_dir = tmp_path / "excluded-heavy"
    _write_text(repo_dir / "app.py", "print('ok')\n")
    (repo_dir / "node_modules" / "huge").mkdir(parents=True, exist_ok=True)
    (repo_dir / "node_modules" / "huge" / "payload.bin").write_bytes(b"x" * 2048)

    with pytest.raises(RepositoryLimitExceededError):
        scan_repository(
            repo_dir,
            "excluded-heavy",
            max_repo_size_bytes=1024,
            max_file_count=2000,
            max_single_file_size_bytes=1_048_576,
        )

    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    _write_text(outside_dir / "secret.txt", "SENSITIVE")
    j_repo = tmp_path / "junction-repo"
    _write_text(j_repo / "main.py", "x = 1\n")
    junction_sub = j_repo / "linked_dir"
    junction_sub.mkdir()
    _write_text(junction_sub / "a.py", "y = 2\n")

    import os

    original_isjunction = getattr(os.path, "isjunction", None)
    original_resolve = Path.resolve

    def fake_isjunction(path: Path) -> bool:
        if Path(path).name == "linked_dir":
            return True
        return bool(original_isjunction(path)) if original_isjunction else False

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "linked_dir":
            return outside_dir.resolve()
        return original_resolve(self, strict=strict)

    if original_isjunction is not None:
        monkeypatch.setattr(os.path, "isjunction", fake_isjunction)
    else:
        monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == "linked_dir")
    monkeypatch.setattr(Path, "resolve", fake_resolve)

    with pytest.raises(RepositorySecurityError, match="escape"):
        scan_repository(
            j_repo,
            "junction-repo",
            max_repo_size_bytes=50 * 1024 * 1024,
            max_file_count=2000,
            max_single_file_size_bytes=1_048_576,
        )
