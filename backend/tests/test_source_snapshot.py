"""Tests for bounded, hash-verified, repository-isolated source snapshot collection."""

import hashlib
import os
from pathlib import Path

import pytest

from app.analyzers.source_snapshot import collect_source_snapshot
from app.core.config import Settings
from app.core.exceptions import (
    AnalysisStaleError,
    RepositoryNotFoundError,
    RepositorySecurityError,
)
from app.models.code_analysis import RepositoryParseRun
from app.models.repository import Repository, RepositoryFile


def _write_repo_file(
    repo_root: Path,
    repo_id: str,
    rel_path: str,
    content: bytes | str,
    *,
    language: str | None = "Python",
) -> RepositoryFile:
    dest = repo_root / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = content.encode("utf-8") if isinstance(content, str) else content
    dest.write_bytes(raw)
    return RepositoryFile(
        repository_id=repo_id,
        path=rel_path,
        name=Path(rel_path).name,
        extension=Path(rel_path).suffix,
        language=language,
        size_bytes=len(raw),
        line_count=raw.count(b"\n") + (1 if raw else 0),
        is_important=False,
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def _setup_repo(tmp_path: Path, repo_id: str = "repo-snap") -> tuple[Settings, Repository, Path]:
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_root = settings.repos_dir / repo_id
    repo_root.mkdir(parents=True, exist_ok=True)
    repo = Repository(
        id=repo_id,
        url=f"https://github.com/octocat/{repo_id}",
        owner="octocat",
        name=repo_id,
        status="completed",
        local_path=str(repo_root),
    )
    return settings, repo, repo_root


def test_snapshot_collects_verified_python_and_marks_secret_and_unsupported(
    tmp_path: Path,
) -> None:
    """Eligible Python is loaded; secret/excluded files skip and non-Python mark unsupported."""
    settings, repo, repo_root = _setup_repo(tmp_path)
    rf_py = _write_repo_file(repo_root, repo.id, "app/main.py", "def ok():\n    return 1\n")
    rf_secret = _write_repo_file(
        repo_root,
        repo.id,
        ".env",
        "SECRET_TOKEN=supersecret\n",
        language=None,
    )
    rf_key = _write_repo_file(
        repo_root,
        repo.id,
        "creds/cert.pem",
        "-----BEGIN PRIVATE KEY-----\n",
        language=None,
    )
    rf_md = _write_repo_file(repo_root, repo.id, "README.md", "# Docs\n", language="Markdown")
    parse_run = RepositoryParseRun(id="parse-1", repository_id=repo.id, status="completed")

    snap = collect_source_snapshot(
        repository=repo,
        parse_run=parse_run,
        repo_files=[rf_py, rf_secret, rf_key, rf_md],
        settings=settings,
    )
    assert [f.file_path for f in snap.files] == ["app/main.py"]
    assert snap.analyzed_files_count == 1
    assert snap.skipped_files_count == 2
    assert snap.unsupported_files_count == 1
    assert snap.failed_files_count == 0
    assert snap.truncated is False


def test_snapshot_rejects_cross_repo_traversal_absolute_and_workspace_escape(
    tmp_path: Path,
) -> None:
    """Enforce repository isolation, path validation, and repos_dir containment."""
    settings, repo, repo_root = _setup_repo(tmp_path)
    parse_run = RepositoryParseRun(id="parse-1", repository_id=repo.id, status="completed")

    # Cross-repo RepositoryFile rejected
    foreign = RepositoryFile(
        repository_id="other-repo",
        path="a.py",
        name="a.py",
        extension=".py",
        language="Python",
        size_bytes=5,
        line_count=1,
        sha256="a" * 64,
    )
    with pytest.raises(RepositorySecurityError):
        collect_source_snapshot(
            repository=repo,
            parse_run=parse_run,
            repo_files=[foreign],
            settings=settings,
        )

    # Path traversal and absolute path rejected
    for bad_path in ("../escape.py", "/abs/file.py", "C:\\win\\a.py"):
        bad_rf = RepositoryFile(
            repository_id=repo.id,
            path=bad_path,
            name="bad.py",
            extension=".py",
            language="Python",
            size_bytes=5,
            line_count=1,
            sha256="a" * 64,
        )
        with pytest.raises(RepositorySecurityError):
            collect_source_snapshot(
                repository=repo,
                parse_run=parse_run,
                repo_files=[bad_rf],
                settings=settings,
            )

    # Workspace outside repos_dir rejected
    outside = tmp_path / "outside_workspace"
    outside.mkdir()
    escaped_repo = Repository(
        id="escaped",
        url="https://github.com/octocat/escaped",
        owner="octocat",
        name="escaped",
        status="completed",
        local_path=str(outside),
    )
    escaped_parse = RepositoryParseRun(id="p2", repository_id="escaped", status="completed")
    with pytest.raises(RepositorySecurityError):
        collect_source_snapshot(
            repository=escaped_repo,
            parse_run=escaped_parse,
            repo_files=[],
            settings=settings,
        )

    # Uncompleted repository rejected
    pending_repo = Repository(
        id="pend",
        url="https://github.com/octocat/pend",
        owner="octocat",
        name="pend",
        status="pending",
    )
    with pytest.raises(RepositoryNotFoundError):
        collect_source_snapshot(
            repository=pending_repo,
            parse_run=RepositoryParseRun(id="p3", repository_id="pend", status="completed"),
            repo_files=[],
            settings=settings,
        )


def test_snapshot_rejects_symlinks_junctions_and_hash_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject symlinks/junctions along paths and raise AnalysisStaleError on hash drift."""
    settings, repo, repo_root = _setup_repo(tmp_path)
    parse_run = RepositoryParseRun(id="parse-1", repository_id=repo.id, status="completed")

    # 1. Hash mismatch treated as stale
    rf = _write_repo_file(repo_root, repo.id, "mod.py", "x = 1\n")
    (repo_root / "mod.py").write_text("x = 2\n", encoding="utf-8")
    with pytest.raises(AnalysisStaleError):
        collect_source_snapshot(
            repository=repo,
            parse_run=parse_run,
            repo_files=[rf],
            settings=settings,
        )

    # 2. Expected parse run mismatch treated as stale
    rf_ok = _write_repo_file(repo_root, repo.id, "ok.py", "x = 1\n")
    with pytest.raises(AnalysisStaleError):
        collect_source_snapshot(
            repository=repo,
            parse_run=parse_run,
            repo_files=[rf_ok],
            settings=settings,
            expected_parse_run_id="parse-different",
        )

    # 3. Symlink / Windows junction escape along directory component rejected
    outside = tmp_path / "outside_target"
    outside.mkdir()
    outside_py = outside / "leak.py"
    outside_py.write_text("SECRET = '123'\n", encoding="utf-8")
    linked_dir = repo_root / "linked"
    linked_dir.mkdir()
    rf_link = _write_repo_file(repo_root, repo.id, "linked/leak.py", "x = 1\n")

    original_isjunction = getattr(os.path, "isjunction", None)
    original_resolve = Path.resolve

    if original_isjunction is not None:
        monkeypatch.setattr(
            os.path,
            "isjunction",
            lambda p: Path(p).name == "linked" or bool(original_isjunction(p)),
        )
    else:
        monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == "linked")
    monkeypatch.setattr(
        Path,
        "resolve",
        lambda self, strict=False: (
            outside.resolve() if self.name == "linked" else original_resolve(self, strict=strict)
        ),
    )

    with pytest.raises(RepositorySecurityError):
        collect_source_snapshot(
            repository=repo,
            parse_run=parse_run,
            repo_files=[rf_link],
            settings=settings,
        )


def test_snapshot_handles_missing_invalid_encoding_and_budgets(tmp_path: Path) -> None:
    """Missing/binary/bad-UTF8 files record failed status cleanly; byte/file caps truncate."""
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        analysis_max_files=2,
        analysis_max_file_size_bytes=1024,
        analysis_max_total_source_bytes=4096,
    )
    repo_root = settings.repos_dir / "repo-edge"
    repo_root.mkdir(parents=True, exist_ok=True)
    repo = Repository(
        id="repo-edge",
        url="https://github.com/octocat/repo-edge",
        owner="octocat",
        name="repo-edge",
        status="completed",
        local_path=str(repo_root),
    )
    parse_run = RepositoryParseRun(id="p-edge", repository_id=repo.id, status="completed")

    rf_good1 = _write_repo_file(repo_root, repo.id, "a_good.py", "a = 1\n")
    rf_bad_utf8 = _write_repo_file(repo_root, repo.id, "b_bad.py", b"\xff\xfe\xfa\n")
    rf_binary = _write_repo_file(repo_root, repo.id, "c_bin.py", b"x = 1\x00y = 2\n")
    rf_missing = _write_repo_file(repo_root, repo.id, "d_missing.py", "x = 1\n")
    (repo_root / "d_missing.py").unlink()
    rf_good2 = _write_repo_file(repo_root, repo.id, "e_good.py", "b = 2\n")
    rf_over_file_cap = _write_repo_file(repo_root, repo.id, "f_extra.py", "c = 3\n")
    rf_oversized = _write_repo_file(repo_root, repo.id, "g_huge.py", "z = 1\n" * 300)

    snap = collect_source_snapshot(
        repository=repo,
        parse_run=parse_run,
        repo_files=[
            rf_good1,
            rf_bad_utf8,
            rf_binary,
            rf_missing,
            rf_good2,
            rf_over_file_cap,
            rf_oversized,
        ],
        settings=settings,
    )
    assert [f.file_path for f in snap.files] == ["a_good.py", "e_good.py"]
    assert snap.analyzed_files_count == 2
    assert snap.failed_files_count == 3
    assert snap.skipped_files_count == 2
    assert snap.truncated is True
    assert snap.truncation_reasons

    # Verify total-source-byte cap triggers cleanly too
    total_cap_settings = Settings(
        environment="test",
        data_dir=tmp_path / "data2",
        analysis_max_files=10,
        analysis_max_file_size_bytes=2048,
        analysis_max_total_source_bytes=4096,
    )
    cap_root = total_cap_settings.repos_dir / "repo-cap"
    cap_root.mkdir(parents=True, exist_ok=True)
    cap_repo = Repository(
        id="repo-cap",
        url="https://github.com/octocat/repo-cap",
        owner="octocat",
        name="repo-cap",
        status="completed",
        local_path=str(cap_root),
    )
    f1 = _write_repo_file(cap_root, "repo-cap", "m1.py", "a = 'x'\n" * 200)
    f2 = _write_repo_file(cap_root, "repo-cap", "m2.py", "b = 'y'\n" * 200)
    f3 = _write_repo_file(cap_root, "repo-cap", "m3.py", "c = 'z'\n" * 200)
    snap2 = collect_source_snapshot(
        repository=cap_repo,
        parse_run=RepositoryParseRun(id="p-cap", repository_id="repo-cap", status="completed"),
        repo_files=[f1, f2, f3],
        settings=total_cap_settings,
    )
    assert snap2.analyzed_files_count == 2
    assert snap2.skipped_files_count == 1
    assert snap2.truncated is True
