"""Deterministic tests for M8.2 Phase 1 API security, request-body limits, and concurrency."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from git import Repo
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import RepositoryConflictError
from app.database.session import create_db_engine, create_session_factory, init_db
from app.main import create_app
from app.models.architecture import RepositoryAnalysisRun
from app.models.embeddings import IndexGeneration
from app.models.repository import Repository, RepositoryFile
from app.services.github_client import RemoteRepoMetadata, sanitize_error_message
from app.services.ingestion_service import (
    RepositoryIngestionService,
    recover_interrupted_repositories,
    safe_rmtree,
)
from app.services.parsing_service import _PARSE_LOCKS, CodeParsingService
from app.services.url_validator import ParsedGitHubRepo


async def _send_asgi_request(
    app: Any,
    *,
    method: str = "POST",
    path: str = "/api/repositories/analyze",
    headers: list[tuple[bytes, bytes]] | None = None,
    chunks: list[bytes] | None = None,
    disconnect_immediately: bool = False,
) -> tuple[int, dict[bytes, bytes], bytes, int]:
    """Drive a raw ASGI HTTP exchange with exact control over headers, chunks, and disconnects."""
    sent_messages: list[dict[str, Any]] = []
    body_chunks = chunks if chunks is not None else [b""]
    read_calls = 0

    async def receive() -> dict[str, Any]:
        nonlocal read_calls
        if disconnect_immediately:
            read_calls += 1
            return {"type": "http.disconnect"}
        if read_calls < len(body_chunks):
            chunk = body_chunks[read_calls]
            read_calls += 1
            return {
                "type": "http.request",
                "body": chunk,
                "more_body": read_calls < len(body_chunks),
            }
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent_messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers or [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8000),
    }
    await app(scope, receive, send)

    start = next(m for m in sent_messages if m["type"] == "http.response.start")
    resp_headers = {name.lower(): val for name, val in start.get("headers", ())}
    resp_body = b"".join(
        m.get("body", b"") for m in sent_messages if m["type"] == "http.response.body"
    )
    return int(start["status"]), resp_headers, resp_body, read_calls


class _StubFetcher:
    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="Test repo",
            size_kb=4,
            is_private=False,
        )

    def clone_repository(
        self,
        clone_url: str,
        target_dir: Path,
        *,
        branch: str | None = None,
    ) -> None:
        _ = (clone_url, branch)
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")


def _make_app(tmp_path: Path, *, max_body_bytes: int = 80) -> Any:
    settings = Settings(
        environment="test",
        log_level="WARNING",
        data_dir=tmp_path / "data",
        max_request_body_bytes=max_body_bytes,
    )
    service = RepositoryIngestionService(settings=settings, fetcher=_StubFetcher())
    return create_app(settings=settings, ingestion_service=service)


def test_asgi_request_size_limit_with_and_without_content_length(tmp_path: Path) -> None:
    """Enforces max_request_body_bytes identically for Content-Length and chunked streams."""
    app = _make_app(tmp_path, max_body_bytes=80)
    try:
        exact_payload = b'{"url":"https://gitlab.com/u/' + (b"x" * 49) + b'"}'
        assert len(exact_payload) == 80
        over_payload = b'{"url":"https://gitlab.com/u/' + (b"x" * 50) + b'"}'
        assert len(over_payload) == 81

        # Exact limit accepted with Content-Length (reaches route validation -> 422, not 413)
        status, headers, body, _ = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(exact_payload)).encode("ascii")),
                ],
                chunks=[exact_payload],
            )
        )
        assert status == 422
        assert headers[b"x-content-type-options"] == b"nosniff"
        assert headers[b"x-frame-options"] == b"DENY"

        # Exact limit accepted across multiple chunks without Content-Length
        status, _, _, _ = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"transfer-encoding", b"chunked"),
                ],
                chunks=[exact_payload[:30], exact_payload[30:60], exact_payload[60:]],
            )
        )
        assert status == 422

        # One byte over limit with Content-Length rejected with 413 without reading stream
        status, headers, body, reads = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(over_payload)).encode("ascii")),
                ],
                chunks=[over_payload],
            )
        )
        assert status == 413
        assert json.loads(body)["error_code"] == "request_too_large"
        assert reads == 0
        assert headers[b"x-content-type-options"] == b"nosniff"

        # One byte over limit without Content-Length rejected cleanly without draining tail
        tail_chunks = [b'{"url":"https://gitlab.com/u/', b"x" * 52, b"tail_should_not_be_read" * 10]
        status, _, body, reads = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"transfer-encoding", b"chunked"),
                ],
                chunks=tail_chunks,
            )
        )
        assert status == 413
        assert json.loads(body)["error_code"] == "request_too_large"
        assert reads == 2  # Stopped immediately on overflow chunk 2, skipping chunk 3
    finally:
        app.state.db_engine.dispose()


def test_asgi_framing_anomalies_and_misleading_content_length(tmp_path: Path) -> None:
    """Rejects negative, conflicting, duplicate, and misleading Content-Length headers."""
    app = _make_app(tmp_path, max_body_bytes=64)
    try:
        small_body = b'{"url":"https://github.com/octocat/hi"}'
        oversized_body = b'{"url":"https://github.com/octocat/' + (b"a" * 100) + b'"}'

        # 1. Negative Content-Length
        status, _, body, reads = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", b"-5"),
                ],
                chunks=[small_body],
            )
        )
        assert status == 400
        assert json.loads(body)["error_code"] == "invalid_content_length"
        assert reads == 0

        # 2. Duplicate/conflicting Content-Length headers
        status, _, body, reads = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", b"10"),
                    (b"content-length", b"9999"),
                ],
                chunks=[small_body],
            )
        )
        assert status == 400
        assert json.loads(body)["error_code"] == "invalid_content_length"
        assert reads == 0

        # 3. Conflicting Content-Length + Transfer-Encoding: chunked
        status, _, body, reads = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", b"39"),
                    (b"transfer-encoding", b"chunked"),
                ],
                chunks=[small_body],
            )
        )
        assert status == 400
        assert json.loads(body)["error_code"] == "invalid_content_length"
        assert reads == 0

        # 4. Misleading small Content-Length with stream exceeding max_body_bytes -> 413
        status, _, body, _ = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", b"10"),
                ],
                chunks=[oversized_body],
            )
        )
        assert status == 413
        assert json.loads(body)["error_code"] == "request_too_large"

        # 5. Misleading Content-Length where stream > declared length while <= max_body_bytes -> 400
        status, _, body, _ = asyncio.run(
            _send_asgi_request(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", b"5"),
                ],
                chunks=[small_body],
            )
        )
        assert status == 400
        assert json.loads(body)["error_code"] == "invalid_content_length"
    finally:
        app.state.db_engine.dispose()


def test_client_disconnect_content_types_query_bounds_and_sanitized_500(
    tmp_path: Path,
) -> None:
    """Handles disconnects, non-JSON/multipart limits, query caps, and sanitized 500 responses."""
    app = _make_app(tmp_path, max_body_bytes=256)

    @app.get("/api/test-boom")
    def _boom_route() -> dict[str, str]:
        raise RuntimeError(f"DB leaked {tmp_path} Bearer secret_token ghp_secret123456")

    # Client disconnect does not hang
    status, _, _, _ = asyncio.run(
        _send_asgi_request(
            app,
            headers=[(b"content-type", b"application/json")],
            disconnect_immediately=True,
        )
    )
    assert status in {400, 422}

    # Oversized multipart/form-data rejected at 413 even without Content-Length
    status, _, body, _ = asyncio.run(
        _send_asgi_request(
            app,
            headers=[
                (b"content-type", b"multipart/form-data; boundary=abc"),
                (b"transfer-encoding", b"chunked"),
            ],
            chunks=[b"--abc\r\n" + (b"Z" * 300)],
        )
    )
    assert status == 413
    assert json.loads(body)["error_code"] == "request_too_large"

    with TestClient(app, raise_server_exceptions=False) as client:
        # Unsupported small text/plain body returns 422 cleanly
        non_json = client.post(
            "/api/repositories/analyze",
            content="plain text payload",
            headers={"Content-Type": "text/plain"},
        )
        assert non_json.status_code == 422

        # Repeated requests continue working normally after 413/400/422 rejections
        health = client.get("/api/health", headers={"Origin": "http://127.0.0.1:5173"})
        assert health.status_code == 200
        assert health.headers["x-content-type-options"] == "nosniff"
        assert health.headers["x-frame-options"] == "DENY"
        assert health.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"

        # Unhandled internal errors return sanitized JSON 500 without leaking host paths/tokens
        boom = client.get("/api/test-boom")
        assert boom.status_code == 500
        assert boom.json() == {
            "detail": "Internal server error.",
            "error_code": "internal_server_error",
        }
        assert str(tmp_path) not in boom.text
        assert "ghp_secret" not in boom.text

        # Oversized query filters are rejected cleanly with 422
        assert (
            client.get(
                "/api/repositories/any-id/files",
                params={"language": "Python" * 30},
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/repositories/any-id/analysis/findings",
                params={"severity": "high" * 40},
            ).status_code
            == 422
        )


def _create_upstream_repo(repo_dir: Path) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    repo = Repo.init(repo_dir)
    try:
        (repo_dir / "README.md").write_text("# Race Test\n", encoding="utf-8")
        (repo_dir / "app.py").write_text("def run():\n    return 42\n", encoding="utf-8")
        repo.index.add(["README.md", "app.py"])
        repo.index.commit("initial")
    finally:
        repo.close()
    return repo_dir


def test_concurrent_duplicate_ingest_conflicts_while_independent_repos_proceed(
    tmp_path: Path,
) -> None:
    """Simultaneous ingestion of same URL/branch raises 409; distinct repos run concurrently."""
    upstream_a = _create_upstream_repo(tmp_path / "upstream_a")
    upstream_b = _create_upstream_repo(tmp_path / "upstream_b")
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    entered_clone = threading.Event()
    release_clone = threading.Event()
    parallel_barrier = threading.Barrier(2)
    clone_calls: list[str] = []

    class CoordinatedFetcher:
        def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
            return RemoteRepoMetadata(
                owner=parsed.owner,
                name=parsed.name,
                default_branch="main",
                description="Coordinated",
                size_kb=2,
                is_private=False,
            )

        def clone_repository(
            self,
            clone_url: str,
            target_dir: Path,
            *,
            branch: str | None = None,
        ) -> None:
            _ = branch
            clone_calls.append(clone_url)
            if "same-repo" in clone_url:
                entered_clone.set()
                assert release_clone.wait(timeout=5)
                src = upstream_a
            elif "indep-a" in clone_url:
                parallel_barrier.wait(timeout=5)
                src = upstream_a
            else:
                parallel_barrier.wait(timeout=5)
                src = upstream_b
            target_dir.mkdir(parents=True, exist_ok=True)
            for fname in ("README.md", "app.py"):
                (target_dir / fname).write_text((src / fname).read_text(encoding="utf-8"))

    service = RepositoryIngestionService(settings=settings, fetcher=CoordinatedFetcher())

    try:
        # 1. Duplicate simultaneous same-repo ingestion -> 1 clone, 1 RepositoryConflictError
        outcomes: list[tuple[str, str]] = []

        def same_worker(is_leader: bool) -> None:
            with session_factory() as db:
                if not is_leader:
                    assert entered_clone.wait(timeout=5)
                try:
                    repo = service.ingest_repository(db, "https://github.com/octocat/same-repo")
                    outcomes.append(("ok", repo.id))
                except RepositoryConflictError as exc:
                    outcomes.append(("conflict", exc.error_code))

        t1 = threading.Thread(target=same_worker, args=(True,))
        t2 = threading.Thread(target=same_worker, args=(False,))
        t1.start()
        t2.start()
        t2.join(timeout=5)
        release_clone.set()
        t1.join(timeout=5)

        assert sorted(outcomes, key=lambda item: item[0]) == [
            ("conflict", "repository_already_in_progress"),
            ("ok", outcomes[0][1] if outcomes[0][0] == "ok" else outcomes[1][1]),
        ]
        assert clone_calls.count("https://github.com/octocat/same-repo.git") == 1

        # 2. Two independent repositories run concurrently (both reach Barrier(2) together)
        indep_results: list[str] = []

        def indep_worker(url: str) -> None:
            with session_factory() as db:
                repo = service.ingest_repository(db, url)
                indep_results.append(repo.name)

        ta = threading.Thread(target=indep_worker, args=("https://github.com/octocat/indep-a",))
        tb = threading.Thread(target=indep_worker, args=("https://github.com/octocat/indep-b",))
        ta.start()
        tb.start()
        ta.join(timeout=5)
        tb.join(timeout=5)
        assert sorted(indep_results) == ["indep-a", "indep-b"]
    finally:
        engine.dispose()
        safe_rmtree(upstream_a)
        safe_rmtree(upstream_b)


def test_force_refresh_blocked_by_active_index_or_analysis_and_crash_recovery(
    tmp_path: Path,
) -> None:
    """force_refresh refuses deleting active workspaces; crash recovery cleans stale runs."""
    upstream = _create_upstream_repo(tmp_path / "upstream")
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    class SimpleFetcher:
        def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
            return RemoteRepoMetadata(
                owner=parsed.owner,
                name=parsed.name,
                default_branch="main",
                description="Demo",
                size_kb=2,
                is_private=False,
            )

        def clone_repository(
            self,
            clone_url: str,
            target_dir: Path,
            *,
            branch: str | None = None,
        ) -> None:
            _ = (clone_url, branch)
            target_dir.mkdir(parents=True, exist_ok=True)
            (target_dir / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")

    service = RepositoryIngestionService(settings=settings, fetcher=SimpleFetcher())

    try:
        with session_factory() as db:
            repo = service.ingest_repository(db, "https://github.com/octocat/active-guard")
            repo_id = repo.id

            # Active index generation blocks force_refresh
            gen = IndexGeneration(
                id="gen-building-1",
                repository_id=repo_id,
                parse_run_id=None,
                repo_fingerprint="fp",
                status="building",
                is_active=False,
                embedding_model="all-MiniLM-L6-v2",
                embedding_dimension=384,
                chunk_count=0,
                vector_count=0,
                index_dir=str(settings.indexes_dir / repo_id / "generations" / "gen-building-1"),
                index_sha256="",
            )
            db.add(gen)
            db.commit()

            with pytest.raises(RepositoryConflictError):
                service.ingest_repository(
                    db,
                    "https://github.com/octocat/active-guard",
                    force_refresh=True,
                )

            db.delete(gen)
            db.commit()

            # Unexpired active analysis run blocks force_refresh
            run = RepositoryAnalysisRun(
                id="run-inflight-1",
                repository_id=repo_id,
                repo_fingerprint="fp",
                analyzer_version="1.0.0",
                config_fingerprint="cfg",
                status="running",
                is_active=False,
                owner_token="tok-1",
                lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
            )
            db.add(run)
            db.commit()

            with pytest.raises(RepositoryConflictError):
                service.ingest_repository(
                    db,
                    "https://github.com/octocat/active-guard",
                    force_refresh=True,
                )

            # Seed interrupted 'cloning' row + orphan dir -> recovered cleanly on boot
            crashed_repo = Repository(
                id="repo-crashed-1",
                url="https://github.com/octocat/crashed-repo",
                owner="octocat",
                name="crashed-repo",
                default_branch="main",
                status="cloning",
                local_path=str(settings.repos_dir / "repo-crashed-1"),
            )
            db.add(crashed_repo)
            db.add(
                RepositoryFile(
                    repository_id="repo-crashed-1",
                    path="partial.py",
                    name="partial.py",
                    extension=".py",
                    language="Python",
                    size_bytes=5,
                    line_count=1,
                    is_important=False,
                    sha256="0" * 64,
                )
            )
            db.commit()

            orphan_dir = settings.repos_dir / "orphan-dir-never-tracked"
            orphan_dir.mkdir(parents=True, exist_ok=True)
            (orphan_dir / "temp.txt").write_text("stale", encoding="utf-8")

            recovered_count = recover_interrupted_repositories(db, settings)
            assert recovered_count == 1
            reloaded = db.get(Repository, "repo-crashed-1")
            assert reloaded is not None
            assert reloaded.status == "failed"
            assert reloaded.local_path is None
            assert db.get(Repository, repo_id).status == "completed"  # type: ignore[union-attr]
            assert not orphan_dir.exists()
    finally:
        engine.dispose()
        safe_rmtree(upstream)


def test_concurrent_parse_repository_serializes_per_repo_and_cleans_locks(
    tmp_path: Path,
) -> None:
    """Parallel parse requests for same repo serialize safely; lock registry empties afterwards."""
    upstream = _create_upstream_repo(tmp_path / "upstream")
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    class CopyFetcher:
        def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
            return RemoteRepoMetadata(
                owner=parsed.owner,
                name=parsed.name,
                default_branch="main",
                description="Parse test",
                size_kb=2,
                is_private=False,
            )

        def clone_repository(
            self,
            clone_url: str,
            target_dir: Path,
            *,
            branch: str | None = None,
        ) -> None:
            _ = (clone_url, branch)
            target_dir.mkdir(parents=True, exist_ok=True)
            (target_dir / "app.py").write_text("def run():\n    return 42\n", encoding="utf-8")

    try:
        with session_factory() as db:
            repo = RepositoryIngestionService(
                settings=settings, fetcher=CopyFetcher()
            ).ingest_repository(db, "https://github.com/octocat/parse-conc")
            repo_id = repo.id

        parse_service = CodeParsingService(settings=settings)
        run_ids: list[str] = []
        errors: list[Exception] = []

        def parse_worker(force: bool) -> None:
            with session_factory() as db:
                try:
                    run, _ = parse_service.parse_repository(db, repo_id, force_reparse=force)
                    run_ids.append(run.id)
                except Exception as exc:
                    errors.append(exc)

        t1 = threading.Thread(target=parse_worker, args=(False,))
        t2 = threading.Thread(target=parse_worker, args=(False,))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert errors == []
        assert len(run_ids) == 2
        assert run_ids[0] == run_ids[1]  # Second serialized caller reused first run
        assert len(_PARSE_LOCKS) == 0
    finally:
        engine.dispose()
        safe_rmtree(upstream)


def test_local_boundary_settings_and_error_path_redaction(tmp_path: Path) -> None:
    """Verifies strict loopback defaults, LLM validation, and host path redaction."""
    defaults = Settings(environment="test", data_dir=tmp_path / "data")
    assert defaults.host == "127.0.0.1"
    assert all(
        origin.startswith(("http://localhost:", "http://127.0.0.1:"))
        for origin in defaults.cors_origins
    )
    assert defaults.ollama_follow_redirects is False

    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=tmp_path / "data",
            ollama_base_url="http://169.254.169.254:11434",
        )

    sensitive = tmp_path / "data" / "repos" / "abc"
    cleaned = sanitize_error_message(
        f"fatal at {sensitive} for https://user:ghp_secretToken99@github.com/a/b Bearer abc.def",
        sensitive,
    )
    assert str(sensitive) not in cleaned
    assert "ghp_secretToken99" not in cleaned
    assert "Bearer abc.def" not in cleaned
    assert "user:" not in cleaned
