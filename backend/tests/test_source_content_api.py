"""Regression tests for M7.2 Phase 1 secure read-only source file content API."""

import errno
import hashlib
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.models.repository import Repository, RepositoryFile
from app.services.file_scanner import is_secret_file


def _create_app_and_client(test_settings: Settings) -> tuple[object, TestClient]:
    app = create_app(settings=test_settings)
    return app, TestClient(app)


def _seed_repository(
    app: object,
    *,
    repo_id: str,
    local_path: str | None,
    status: str = "completed",
) -> None:
    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    with session_factory() as db:
        repo = Repository(
            id=repo_id,
            url=f"https://github.com/octocat/{repo_id}",
            owner="octocat",
            name=repo_id,
            default_branch="main",
            status=status,
            local_path=local_path,
            total_files=0,
            total_size_bytes=0,
            total_lines=0,
            excluded_files_count=0,
            languages_json="{}",
            important_files_json="[]",
            excluded_reasons_json="{}",
            structure_json="{}",
        )
        db.add(repo)
        db.commit()


def _write_and_register_file(
    app: object,
    repo_root: Path,
    repo_id: str,
    rel_path: str,
    content: str | bytes,
    *,
    language: str | None = "Python",
    recorded_size_bytes: int | None = None,
    recorded_sha256: str | None = None,
) -> RepositoryFile:
    dest = repo_root / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = content.encode("utf-8") if isinstance(content, str) else content
    dest.write_bytes(raw)

    sha256 = recorded_sha256 or hashlib.sha256(raw).hexdigest()
    size_bytes = len(raw) if recorded_size_bytes is None else recorded_size_bytes
    line_count = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)

    rf = RepositoryFile(
        repository_id=repo_id,
        path=rel_path,
        name=Path(rel_path).name,
        extension=Path(rel_path).suffix,
        language=language,
        size_bytes=size_bytes,
        line_count=line_count,
        is_important=False,
        sha256=sha256,
    )
    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    with session_factory() as db:
        db.add(rf)
        db.commit()
        db.refresh(rf)
    return rf


def _assert_no_local_path_leak(response_text: str, settings: Settings, tmp_path: Path) -> None:
    assert str(tmp_path) not in response_text
    assert str(settings.data_dir) not in response_text
    assert str(settings.repos_dir) not in response_text


def test_read_valid_utf8_and_nested_file_content(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Valid UTF-8 files (root & nested) return typed JSON content without HTML execution."""
    app, client = _create_app_and_client(test_settings)
    with client:
        repo_root = test_settings.repos_dir / "repo-1"
        repo_root.mkdir(parents=True, exist_ok=True)
        _seed_repository(app, repo_id="repo-1", local_path=str(repo_root))

        root_code = "def greet() -> str:\n    return 'hello'\n"
        nested_code = "export const title = '<h1>Safe JSON Text</h1>';\n"
        html_source = "<html><script>window.pwned=true;</script></html>\n"

        rf_root = _write_and_register_file(app, repo_root, "repo-1", "main.py", root_code)
        rf_nested = _write_and_register_file(
            app,
            repo_root,
            "repo-1",
            "src/ui/widget.ts",
            nested_code,
            language="TypeScript",
        )
        _write_and_register_file(
            app,
            repo_root,
            "repo-1",
            "public/index.html",
            html_source,
            language="HTML",
        )

        resp_root = client.get("/api/repositories/repo-1/content", params={"path": "main.py"})
        assert resp_root.status_code == 200
        assert resp_root.headers["content-type"].startswith("application/json")
        payload_root = resp_root.json()
        assert payload_root == {
            "repository_id": "repo-1",
            "file_path": "main.py",
            "language": "Python",
            "size_bytes": rf_root.size_bytes,
            "line_count": rf_root.line_count,
            "sha256": rf_root.sha256,
            "content": root_code,
            "truncated": False,
        }

        resp_nested = client.get(
            "/api/repositories/repo-1/content",
            params={"path": "src/ui/widget.ts"},
        )
        assert resp_nested.status_code == 200
        payload_nested = resp_nested.json()
        assert payload_nested["file_path"] == "src/ui/widget.ts"
        assert payload_nested["sha256"] == rf_nested.sha256
        assert payload_nested["content"] == nested_code
        assert payload_nested["truncated"] is False

        resp_html = client.get(
            "/api/repositories/repo-1/content",
            params={"path": "public/index.html"},
        )
        assert resp_html.status_code == 200
        assert resp_html.headers["content-type"].startswith("application/json")
        assert resp_html.json()["content"] == html_source


@pytest.mark.parametrize(
    ("raw_path", "expected_statuses"),
    [
        ("", {422}),
        ("   ", {400}),
        ("/etc/passwd", {400}),
        ("/main.py", {400}),
        ("../secret.txt", {400}),
        ("src/../../secret.txt", {400}),
        ("./main.py", {400}),
        ("C:/Windows/win.ini", {400}),
        ("C:main.py", {400}),
        ("src\\main.py", {400}),
        ("src//main.py", {400}),
        ("src/", {400}),
        ("main.py\x00.txt", {400}),
        ("main.py:$DATA", {400}),
        ("src/file:stream", {400}),
        ("CON", {400}),
        ("NUL", {400}),
        ("src/COM1", {400}),
        ("lpt9", {400}),
        ("aux.py", {400}),
        ("nul.py", {400}),
        ("CON.txt", {400}),
        ("PRN.json", {400}),
        ("COM1.txt", {400}),
        ("LPT9.py", {400}),
        ("src/AUX.py", {400}),
        ("COM¹.txt", {400}),
        ("LPT².txt", {400}),
        ("CON .txt", {400}),
        ("dir./main.py", {400}),
        ("dir /main.py", {400}),
        ("main.py.", {400}),
    ],
)
def test_rejects_invalid_and_unsafe_paths(
    test_settings: Settings,
    tmp_path: Path,
    raw_path: str,
    expected_statuses: set[int],
) -> None:
    """Empty, whitespace, absolute, drive, backslash, traversal, and NUL paths are rejected."""
    app, client = _create_app_and_client(test_settings)
    with client:
        repo_root = test_settings.repos_dir / "repo-paths"
        repo_root.mkdir(parents=True, exist_ok=True)
        _seed_repository(app, repo_id="repo-paths", local_path=str(repo_root))
        _write_and_register_file(app, repo_root, "repo-paths", "main.py", "x = 1\n")

        resp = client.get("/api/repositories/repo-paths/content", params={"path": raw_path})
        assert resp.status_code in expected_statuses
        _assert_no_local_path_leak(resp.text, test_settings, tmp_path)


def test_rejects_unscanned_cross_repo_secret_and_missing_files(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Unscanned, cross-repo, excluded secret, and missing files never disclose content."""
    app, client = _create_app_and_client(test_settings)
    with client:
        root_a = test_settings.repos_dir / "repo-a"
        root_b = test_settings.repos_dir / "repo-b"
        root_a.mkdir(parents=True, exist_ok=True)
        root_b.mkdir(parents=True, exist_ok=True)
        _seed_repository(app, repo_id="repo-a", local_path=str(root_a))
        _seed_repository(app, repo_id="repo-b", local_path=str(root_b))

        _write_and_register_file(app, root_a, "repo-a", "a.py", "a = 1\n")
        _write_and_register_file(app, root_b, "repo-b", "b_only.py", "SECRET_B = 'top'\n")

        # Unscanned file on disk inside repo-a
        (root_a / "unscanned.py").write_text("UNSCANNED = 'secret'\n", encoding="utf-8")
        # Excluded secret & .git files on disk
        (root_a / ".env").write_text("API_SECRET=leaked\n", encoding="utf-8")
        (root_a / ".git").mkdir(exist_ok=True)
        (root_a / ".git" / "config").write_text("[core]\n", encoding="utf-8")
        # Tampered DB row attempting to register .env directly
        assert is_secret_file(".env", ".env")
        _write_and_register_file(
            app, root_a, "repo-a", ".env", "API_SECRET=leaked\n", language=None
        )
        # Missing on disk despite DB row
        _write_and_register_file(app, root_a, "repo-a", "deleted.py", "x = 1\n")
        (root_a / "deleted.py").unlink()

        # Nonexistent repository -> 404
        r_no_repo = client.get("/api/repositories/missing-repo/content", params={"path": "a.py"})
        assert r_no_repo.status_code == 404

        # Unscanned file -> 404
        r_unscanned = client.get(
            "/api/repositories/repo-a/content",
            params={"path": "unscanned.py"},
        )
        assert r_unscanned.status_code == 404
        assert "UNSCANNED" not in r_unscanned.text

        # Cross-repository access -> 404
        r_cross = client.get("/api/repositories/repo-a/content", params={"path": "b_only.py"})
        assert r_cross.status_code == 404
        assert "SECRET_B" not in r_cross.text

        # Excluded .git/config -> 404
        r_git = client.get("/api/repositories/repo-a/content", params={"path": ".git/config"})
        assert r_git.status_code == 404

        # Excluded secret file even if forged in DB -> 400 security error & never leaks secret
        r_env = client.get("/api/repositories/repo-a/content", params={"path": ".env"})
        assert r_env.status_code == 400
        assert r_env.json()["error_code"] == "repository_security_violation"
        assert "API_SECRET" not in r_env.text

        # Missing file on disk -> 404
        r_missing = client.get("/api/repositories/repo-a/content", params={"path": "deleted.py"})
        assert r_missing.status_code == 404
        _assert_no_local_path_leak(r_missing.text, test_settings, tmp_path)


def test_rejects_incomplete_repository_and_unavailable_workspace(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Repositories not in completed status or missing workspace dirs return 409."""
    app, client = _create_app_and_client(test_settings)
    with client:
        _seed_repository(app, repo_id="repo-pending", local_path=None, status="scanning")
        r_pending = client.get("/api/repositories/repo-pending/content", params={"path": "main.py"})
        assert r_pending.status_code == 409
        assert r_pending.json()["error_code"] == "repository_not_ready"

        missing_ws = test_settings.repos_dir / "repo-gone"
        _seed_repository(app, repo_id="repo-gone", local_path=str(missing_ws), status="completed")
        missing_ws.mkdir(parents=True, exist_ok=True)
        _write_and_register_file(app, missing_ws, "repo-gone", "main.py", "x = 1\n")
        missing_ws.joinpath("main.py").unlink()
        missing_ws.rmdir()

        r_gone = client.get("/api/repositories/repo-gone/content", params={"path": "main.py"})
        assert r_gone.status_code == 409
        assert r_gone.json()["error_code"] == "workspace_unavailable"
        _assert_no_local_path_leak(r_gone.text, test_settings, tmp_path)


def test_rejects_oversized_binary_invalid_utf8_and_stale_sha_files(
    tmp_path: Path,
) -> None:
    """Enforces 413 size limit, 422 binary/UTF-8 rejections, and 409 stale SHA-256 detection."""
    settings = Settings(
        environment="test",
        log_level="WARNING",
        data_dir=tmp_path / "data",
        max_source_content_bytes=1024,
    )
    app, client = _create_app_and_client(settings)
    with client:
        repo_root = settings.repos_dir / "repo-checks"
        repo_root.mkdir(parents=True, exist_ok=True)
        _seed_repository(app, repo_id="repo-checks", local_path=str(repo_root))

        # 1. File size exceeds max_source_content_bytes -> 413
        big_text = "x = 1\n" * 300  # 1800 bytes > 1024 cap
        _write_and_register_file(app, repo_root, "repo-checks", "big.py", big_text)
        # Also test disk expansion bypassing DB size check
        _write_and_register_file(
            app,
            repo_root,
            "repo-checks",
            "grew.py",
            big_text,
            recorded_size_bytes=100,
        )

        # 2. Binary NUL bytes -> 422
        _write_and_register_file(
            app, repo_root, "repo-checks", "embedded_null.py", b"a = 1\x00b = 2\n"
        )

        # 3. Invalid UTF-8 bytes -> 422
        _write_and_register_file(app, repo_root, "repo-checks", "bad_utf8.py", b"\xff\xfe\xfd\n")

        # 4. Modified file causing SHA-256 mismatch -> 409
        _write_and_register_file(app, repo_root, "repo-checks", "modified.py", "v = 1\n")
        (repo_root / "modified.py").write_text("v = 2\n", encoding="utf-8")

        r_big = client.get("/api/repositories/repo-checks/content", params={"path": "big.py"})
        assert r_big.status_code == 413
        assert r_big.json()["error_code"] == "repository_limit_exceeded"
        _assert_no_local_path_leak(r_big.text, settings, tmp_path)

        r_grew = client.get("/api/repositories/repo-checks/content", params={"path": "grew.py"})
        assert r_grew.status_code == 413

        r_nul = client.get(
            "/api/repositories/repo-checks/content",
            params={"path": "embedded_null.py"},
        )
        assert r_nul.status_code == 422
        assert r_nul.json()["error_code"] == "unsupported_source_file"

        r_utf8 = client.get("/api/repositories/repo-checks/content", params={"path": "bad_utf8.py"})
        assert r_utf8.status_code == 422
        assert r_utf8.json()["error_code"] == "unsupported_source_file"

        r_stale = client.get(
            "/api/repositories/repo-checks/content",
            params={"path": "modified.py"},
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["error_code"] == "source_file_stale"
        assert "v = 2" not in r_stale.text
        _assert_no_local_path_leak(r_stale.text, settings, tmp_path)


def test_rejects_symlink_file_escape(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Symlink file targeting outside workspace is rejected cleanly."""
    app, client = _create_app_and_client(test_settings)
    with client:
        repo_root = test_settings.repos_dir / "repo-sym-file"
        repo_root.mkdir(parents=True, exist_ok=True)
        _seed_repository(app, repo_id="repo-sym-file", local_path=str(repo_root))

        outside = tmp_path / "outside_secret.txt"
        outside.write_text("OUTSIDE_SECRET_CONTENT\n", encoding="utf-8")

        link_path = repo_root / "escape.py"
        try:
            link_path.symlink_to(outside)
        except OSError as exc:
            pytest.skip(f"Platform permissions do not permit file symlink creation: {exc}")

        raw = outside.read_bytes()
        _write_and_register_file(
            app,
            repo_root,
            "repo-sym-file",
            "escape.py",
            "placeholder\n",
            recorded_size_bytes=len(raw),
            recorded_sha256=hashlib.sha256(raw).hexdigest(),
        )
        # Re-point link after _write_and_register_file wrote placeholder
        link_path.unlink()
        link_path.symlink_to(outside)

        resp = client.get("/api/repositories/repo-sym-file/content", params={"path": "escape.py"})
        assert resp.status_code == 400
        assert resp.json()["error_code"] == "repository_security_violation"
        assert "OUTSIDE_SECRET_CONTENT" not in resp.text
        _assert_no_local_path_leak(resp.text, test_settings, tmp_path)


def test_rejects_symlinked_ancestor_escape(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Symlinked ancestor directory targeting outside workspace is rejected cleanly."""
    app, client = _create_app_and_client(test_settings)
    with client:
        repo_root = test_settings.repos_dir / "repo-sym-dir"
        repo_root.mkdir(parents=True, exist_ok=True)
        _seed_repository(app, repo_id="repo-sym-dir", local_path=str(repo_root))

        outside_dir = tmp_path / "outside_dir"
        outside_dir.mkdir()
        outside_file = outside_dir / "leak.py"
        outside_file.write_text("DIR_ESCAPE_SECRET\n", encoding="utf-8")

        link_dir = repo_root / "linked"
        try:
            link_dir.symlink_to(outside_dir, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"Platform permissions do not permit directory symlink creation: {exc}")

        raw = outside_file.read_bytes()
        session_factory = app.state.session_factory  # type: ignore[attr-defined]
        with session_factory() as db:
            db.add(
                RepositoryFile(
                    repository_id="repo-sym-dir",
                    path="linked/leak.py",
                    name="leak.py",
                    extension=".py",
                    language="Python",
                    size_bytes=len(raw),
                    line_count=1,
                    is_important=False,
                    sha256=hashlib.sha256(raw).hexdigest(),
                )
            )
            db.commit()

        resp = client.get(
            "/api/repositories/repo-sym-dir/content",
            params={"path": "linked/leak.py"},
        )
        assert resp.status_code == 400
        assert resp.json()["error_code"] == "repository_security_violation"
        assert "DIR_ESCAPE_SECRET" not in resp.text
        _assert_no_local_path_leak(resp.text, test_settings, tmp_path)


def test_rejects_windows_junction_reparse_escape(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Windows directory junction pointing outside workspace is rejected cleanly."""
    if os.name != "nt":
        pytest.skip("Windows junction test runs only on Windows.")

    try:
        import _winapi
    except ImportError as exc:
        pytest.skip(f"_winapi unavailable for junction fixture: {exc}")

    create_junction = getattr(_winapi, "CreateJunction", None)
    if create_junction is None:
        pytest.skip("_winapi.CreateJunction unavailable on this Python build.")

    app, client = _create_app_and_client(test_settings)
    with client:
        repo_root = test_settings.repos_dir / "repo-junction"
        repo_root.mkdir(parents=True, exist_ok=True)
        _seed_repository(app, repo_id="repo-junction", local_path=str(repo_root))

        outside_dir = tmp_path / "outside_junction_target"
        outside_dir.mkdir()
        outside_file = outside_dir / "secret.py"
        outside_file.write_text("JUNCTION_SECRET\n", encoding="utf-8")

        junction_dir = repo_root / "junc"
        try:
            create_junction(str(outside_dir), str(junction_dir))
        except OSError as exc:
            pytest.skip(f"Windows junction creation not permitted in environment: {exc}")

        raw = outside_file.read_bytes()
        session_factory = app.state.session_factory  # type: ignore[attr-defined]
        with session_factory() as db:
            db.add(
                RepositoryFile(
                    repository_id="repo-junction",
                    path="junc/secret.py",
                    name="secret.py",
                    extension=".py",
                    language="Python",
                    size_bytes=len(raw),
                    line_count=1,
                    is_important=False,
                    sha256=hashlib.sha256(raw).hexdigest(),
                )
            )
            db.commit()

        resp = client.get(
            "/api/repositories/repo-junction/content",
            params={"path": "junc/secret.py"},
        )
        assert resp.status_code == 400
        assert resp.json()["error_code"] == "repository_security_violation"
        assert "JUNCTION_SECRET" not in resp.text
        _assert_no_local_path_leak(resp.text, test_settings, tmp_path)


def test_race_safe_open_and_zero_code_execution(
    test_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uses O_NOFOLLOW/ELOOP protection on open and never executes side-effecting Python files."""
    app, client = _create_app_and_client(test_settings)
    with client:
        repo_root = test_settings.repos_dir / "repo-race"
        repo_root.mkdir(parents=True, exist_ok=True)
        _seed_repository(app, repo_id="repo-race", local_path=str(repo_root))

        sentinel = tmp_path / "executed_sentinel.txt"
        payload_code = f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('pwn')\n"
        _write_and_register_file(app, repo_root, "repo-race", "evil.py", payload_code)

        # Normal read must return exact text without executing module code
        ok_resp = client.get("/api/repositories/repo-race/content", params={"path": "evil.py"})
        assert ok_resp.status_code == 200
        assert not sentinel.exists()
        assert ok_resp.json()["content"] == payload_code

        # Simulate OS symlink swap between lstat and os.open (ELOOP via O_NOFOLLOW)
        real_open = os.open

        def _eloop_open(path, flags, *args, **kwargs):  # type: ignore[no-untyped-def]
            if Path(path).name == "evil.py":
                if os.name != "nt":
                    assert flags & os.O_NOFOLLOW
                raise OSError(errno.ELOOP, "Too many levels of symbolic links")
            return real_open(path, flags, *args, **kwargs)

        monkeypatch.setattr(os, "open", _eloop_open)
        eloop_resp = client.get("/api/repositories/repo-race/content", params={"path": "evil.py"})
        assert eloop_resp.status_code == 400
        assert eloop_resp.json()["error_code"] == "repository_security_violation"
        _assert_no_local_path_leak(eloop_resp.text, test_settings, tmp_path)
