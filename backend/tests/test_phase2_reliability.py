"""Reliability, lease-fencing, concurrency, and fault-injection tests (M8.2 Phase 2)."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import delete, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.core.exceptions import (
    IndexCorruptError,
    IndexingConflictError,
    IndexStaleError,
    RepositoryConflictError,
    RepositoryNetworkError,
    RepositorySecurityError,
    ServiceBusyError,
)
from app.database.session import create_db_engine, create_session_factory, init_db
from app.embeddings.vector_store import FaissVectorStore
from app.main import RequestHardeningMiddleware, create_app
from app.models.embeddings import CodeChunk, IndexGeneration
from app.models.repository import Repository, RepositoryFile
from app.services.github_client import RemoteRepoMetadata
from app.services.indexing_service import (
    SemanticIndexingService,
    recover_interrupted_index_generations,
)
from app.services.ingestion_service import (
    RepositoryIngestionService,
    recover_interrupted_repositories,
    safe_rmtree,
)
from app.services.parsing_service import CodeParsingService
from app.services.url_validator import ParsedGitHubRepo


async def _send_raw_asgi(
    app: Any,
    *,
    method: str = "POST",
    path: str = "/api/repositories/analyze",
    headers: list[tuple[bytes, bytes]] | None = None,
    chunks: list[bytes] | None = None,
) -> tuple[int, dict[bytes, bytes], bytes, list[dict[str, Any]]]:
    """Drive raw ASGI exchange returning status, lowercase headers, body bytes, and all events."""
    sent_messages: list[dict[str, Any]] = []
    body_chunks = chunks if chunks is not None else [b""]
    read_calls = 0

    async def receive() -> dict[str, Any]:
        nonlocal read_calls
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

    start_events = [m for m in sent_messages if m["type"] == "http.response.start"]
    assert (
        len(start_events) == 1
    ), f"Expected exactly 1 response.start event, got {len(start_events)}"
    resp_headers = {name.lower(): val for name, val in start_events[0].get("headers", ())}
    resp_body = b"".join(
        m.get("body", b"") for m in sent_messages if m["type"] == "http.response.body"
    )
    return int(start_events[0]["status"]), resp_headers, resp_body, sent_messages


class _FakeEmbedder:
    model_name = "fake/all-MiniLM-L6-v2"
    dimension = 4

    def embed_texts(self, texts, *, batch_size=None):
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]


class _StaticFetcher:
    def __init__(self, files: dict[str, str], *, barrier: threading.Event | None = None) -> None:
        self.files = files
        self.barrier = barrier
        self.entered = threading.Event()

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="Synthetic test repository",
            size_kb=10,
            is_private=False,
        )

    def clone_repository(
        self,
        clone_url: str,
        target_dir: Path,
        *,
        branch: str | None = None,
    ) -> None:
        self.entered.set()
        if self.barrier is not None:
            self.barrier.wait(timeout=5.0)
        target_dir.mkdir(parents=True, exist_ok=True)
        for rel_path, content in self.files.items():
            full = target_dir / rel_path
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# Priority A — Request hardening & Settings bounds edge cases
# ---------------------------------------------------------------------------


def test_request_hardening_framing_500_headers_and_streaming_guard(tmp_path: Path) -> None:
    """Verify framing truncation, >4300-digit Content-Length, 500 headers, and stream guard."""
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    app = create_app(settings=settings)

    @app.get("/api/_test_boom")
    def boom_endpoint() -> dict[str, str]:
        raise RuntimeError("boom secret detail C:\\Users\\leak")

    # 1. Content-Length greater than actual bytes sent (truncated upload) -> 400
    status, headers, body, _ = asyncio.run(
        _send_raw_asgi(
            app,
            headers=[
                (b"content-type", b"application/json"),
                (b"content-length", b"100"),
            ],
            chunks=[b'{"url":"https://github.com/a/b"}'],
        )
    )
    assert status == 400
    assert json.loads(body)["error_code"] == "invalid_content_length"
    assert headers[b"x-content-type-options"] == b"nosniff"

    # 2. >4300-digit Content-Length does NOT raise Python int() ValueError -> returns 413
    giant_length = ("9" * 4500).encode("ascii")
    status, _, body, _ = asyncio.run(
        _send_raw_asgi(
            app,
            headers=[
                (b"content-type", b"application/json"),
                (b"content-length", giant_length),
            ],
            chunks=[b"{}"],
        )
    )
    assert status == 413
    assert json.loads(body)["error_code"] == "request_too_large"

    # 3. Unsupported Transfer-Encoding -> 400
    status, _, body, _ = asyncio.run(
        _send_raw_asgi(
            app,
            headers=[
                (b"content-type", b"application/json"),
                (b"transfer-encoding", b"gzip"),
            ],
            chunks=[b"{}"],
        )
    )
    assert status == 400
    assert json.loads(body)["error_code"] == "invalid_content_length"

    # 4. Unhandled 500 includes CORS headers (for allowed Origin) AND security headers
    status, headers, body, _ = asyncio.run(
        _send_raw_asgi(
            app,
            method="GET",
            path="/api/_test_boom",
            headers=[(b"origin", b"http://localhost:5173")],
        )
    )
    assert status == 500
    payload = json.loads(body)
    assert payload["error_code"] == "internal_server_error"
    assert "leak" not in payload["detail"]
    assert headers[b"access-control-allow-origin"] == b"http://localhost:5173"
    assert headers[b"x-content-type-options"] == b"nosniff"
    assert headers[b"x-frame-options"] == b"DENY"

    # 5. Response-started guard avoids sending duplicate http.response.start on stream error
    sent_events: list[dict[str, Any]] = []

    async def crashing_after_start_asgi(scope, receive, send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b'{"partial":true}', "more_body": True})
        raise RuntimeError("crash after headers already sent")

    hardened_app = RequestHardeningMiddleware(crashing_after_start_asgi, max_body_bytes=1024)

    async def _run_stream_crash() -> None:
        async def _recv() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def _send(msg: dict[str, Any]) -> None:
            sent_events.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/stream",
            "headers": [],
        }
        await hardened_app(scope, _recv, _send)

    with pytest.raises(RuntimeError, match="crash after headers already sent"):
        asyncio.run(_run_stream_crash())
    assert sum(1 for evt in sent_events if evt["type"] == "http.response.start") == 1
    app.state.db_engine.dispose()


def test_settings_hardening_bounds_validation(tmp_path: Path) -> None:
    """Reject out-of-range operational limits cleanly via Pydantic ValidationError."""
    base = {"environment": "test", "data_dir": tmp_path / "data"}
    with pytest.raises(ValidationError):
        Settings(**base, max_request_body_bytes=0)
    with pytest.raises(ValidationError):
        Settings(**base, max_request_body_bytes=10_485_761)
    with pytest.raises(ValidationError):
        Settings(**base, max_concurrent_heavy_jobs=0)
    with pytest.raises(ValidationError):
        Settings(**base, max_concurrent_heavy_jobs=17)
    with pytest.raises(ValidationError):
        Settings(**base, git_clone_timeout_seconds=0)
    with pytest.raises(ValidationError):
        Settings(**base, git_clone_timeout_seconds=601)


# ---------------------------------------------------------------------------
# Priority B — Schema migration, lease recovery fencing, and idempotency
# ---------------------------------------------------------------------------


def test_legacy_sqlite_migration_cleans_duplicate_inflight_rows_safely(tmp_path: Path) -> None:
    """Old DBs missing lease columns and with duplicate in-flight rows migrate cleanly."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_file = data_dir / "repomind.db"

    conn = sqlite3.connect(db_file)
    try:
        conn.execute(
            """
            CREATE TABLE repositories (
                id VARCHAR(36) PRIMARY KEY,
                owner VARCHAR(100) NOT NULL,
                name VARCHAR(100) NOT NULL,
                url VARCHAR(500) NOT NULL,
                default_branch VARCHAR(120),
                description TEXT,
                local_path VARCHAR(1000),
                status VARCHAR(30) NOT NULL DEFAULT 'pending',
                total_files INTEGER NOT NULL DEFAULT 0,
                total_size_bytes INTEGER NOT NULL DEFAULT 0,
                total_lines INTEGER NOT NULL DEFAULT 0,
                excluded_files_count INTEGER NOT NULL DEFAULT 0,
                languages_json TEXT NOT NULL DEFAULT '{}',
                important_files_json TEXT NOT NULL DEFAULT '[]',
                error_message TEXT,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE index_generations (
                id VARCHAR(36) PRIMARY KEY,
                repository_id VARCHAR(36) NOT NULL,
                parse_run_id VARCHAR(36),
                repo_fingerprint VARCHAR(64) NOT NULL,
                status VARCHAR(24) NOT NULL DEFAULT 'building',
                is_active BOOLEAN NOT NULL DEFAULT 0,
                embedding_model VARCHAR(120) NOT NULL,
                embedding_dimension INTEGER NOT NULL,
                chunk_count INTEGER NOT NULL DEFAULT 0,
                vector_count INTEGER NOT NULL DEFAULT 0,
                index_dir VARCHAR(1000) NOT NULL,
                index_sha256 VARCHAR(64) NOT NULL DEFAULT '',
                error_message TEXT,
                created_at DATETIME NOT NULL,
                activated_at DATETIME
            )
            """
        )
        # Completed row must be preserved intact
        conn.execute(
            "INSERT INTO repositories "
            "(id, owner, name, url, default_branch, status, created_at, updated_at) "
            "VALUES ('comp-1', 'octocat', 'done', 'https://github.com/octocat/done', "
            "'main', 'completed', '2026-01-01', '2026-01-01')"
        )
        # Duplicate in-flight rows for the same URL + branch (older and newer)
        conn.execute(
            "INSERT INTO repositories "
            "(id, owner, name, url, default_branch, status, created_at, updated_at) "
            "VALUES ('dup-old', 'octocat', 'dup', 'https://github.com/octocat/dup', "
            "'main', 'cloning', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO repositories "
            "(id, owner, name, url, default_branch, status, created_at, updated_at) "
            "VALUES ('dup-new', 'octocat', 'dup', 'https://github.com/octocat/dup', "
            "'main', 'scanning', '2026-01-02', '2026-01-02')"
        )
        conn.commit()
    finally:
        conn.close()

    settings = Settings(environment="test", log_level="WARNING", data_dir=data_dir)
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)

    try:
        with engine.connect() as sa_conn:
            repo_cols = {
                row[1]
                for row in sa_conn.execute(text("PRAGMA table_info('repositories')")).all()
            }
            gen_cols = {
                row[1]
                for row in sa_conn.execute(text("PRAGMA table_info('index_generations')")).all()
            }
            assert {"owner_token", "lease_expires_at"}.issubset(repo_cols)
            assert {"owner_token", "lease_expires_at"}.issubset(gen_cols)

            rows = dict(
                sa_conn.execute(text("SELECT id, status FROM repositories")).all()
            )
            assert rows["comp-1"] == "completed"
            assert rows["dup-old"] == "failed"
            assert rows["dup-new"] == "scanning"

            idx = sa_conn.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='index' AND name='ix_one_inflight_repo_per_url_branch'"
                )
            ).scalar_one_or_none()
            assert idx == "ix_one_inflight_repo_per_url_branch"
    finally:
        engine.dispose()


def test_lease_fenced_startup_recovery_preserves_active_workers_and_recovers_stale(
    tmp_path: Path,
) -> None:
    """Startup recovery leaves unexpired active jobs untouched and recovers only stale/unleased."""
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    SessionLocal = create_session_factory(engine)
    now = datetime.now(UTC)

    active_repo_dir = settings.repos_dir / "repo-active-ingest"
    stale_repo_dir = settings.repos_dir / "repo-stale-ingest"
    active_gen_dir = settings.indexes_dir / "repo-done" / "generations" / "gen-active-build"
    stale_gen_dir = settings.indexes_dir / "repo-done" / "generations" / "gen-stale-build"
    orphan_gen_dir = settings.indexes_dir / "repo-done" / "generations" / "gen-orphan-dir"
    for path in (active_repo_dir, stale_repo_dir, active_gen_dir, stale_gen_dir, orphan_gen_dir):
        path.mkdir(parents=True, exist_ok=True)
        (path / "marker.txt").write_text("keep-or-clean", encoding="utf-8")

    try:
        with SessionLocal() as db:
            db.add_all(
                [
                    Repository(
                        id="repo-active-ingest",
                        owner="octocat",
                        name="active",
                        url="https://github.com/octocat/active",
                        default_branch="main",
                        status="cloning",
                        local_path=str(active_repo_dir),
                        owner_token="tok-active",
                        lease_expires_at=now + timedelta(minutes=5),
                    ),
                    Repository(
                        id="repo-stale-ingest",
                        owner="octocat",
                        name="stale",
                        url="https://github.com/octocat/stale",
                        default_branch="main",
                        status="scanning",
                        local_path=str(stale_repo_dir),
                        owner_token="tok-stale",
                        lease_expires_at=now - timedelta(seconds=10),
                    ),
                    Repository(
                        id="repo-done",
                        owner="octocat",
                        name="done",
                        url="https://github.com/octocat/done",
                        default_branch="main",
                        status="completed",
                        local_path=str(settings.repos_dir / "repo-done"),
                    ),
                    Repository(
                        id="repo-other",
                        owner="octocat",
                        name="other",
                        url="https://github.com/octocat/other",
                        default_branch="main",
                        status="completed",
                        local_path=str(settings.repos_dir / "repo-other"),
                    ),
                ]
            )
            db.flush()
            db.add_all(
                [
                    IndexGeneration(
                        id="gen-active-build",
                        repository_id="repo-done",
                        repo_fingerprint="fp1",
                        status="building",
                        is_active=False,
                        embedding_model="fake",
                        embedding_dimension=4,
                        index_dir=str(active_gen_dir),
                        index_sha256="",
                        owner_token="idx-active",
                        lease_expires_at=now + timedelta(minutes=5),
                    ),
                    IndexGeneration(
                        id="gen-stale-build",
                        repository_id="repo-other",
                        repo_fingerprint="fp2",
                        status="building",
                        is_active=False,
                        embedding_model="fake",
                        embedding_dimension=4,
                        index_dir=str(stale_gen_dir),
                        index_sha256="",
                        owner_token=None,
                        lease_expires_at=None,
                    ),
                ]
            )
            db.flush()
            db.add(
                CodeChunk(
                    generation_id="gen-stale-build",
                    repository_id="repo-other",
                    vector_id=0,
                    file_path="app.py",
                    language="Python",
                    symbol_name=None,
                    symbol_type=None,
                    start_line=1,
                    end_line=1,
                    content="x = 1",
                    content_sha256="a" * 64,
                )
            )
            db.commit()

        with SessionLocal() as db:
            repo_recovered = recover_interrupted_repositories(db, settings)
            idx_recovered = recover_interrupted_index_generations(db, settings, now=now)
            # Second recovery call is idempotent
            assert recover_interrupted_repositories(db, settings) == 0
            assert recover_interrupted_index_generations(db, settings, now=now) == 0

            assert repo_recovered == 1
            assert idx_recovered == 1

            active_repo = db.get(Repository, "repo-active-ingest")
            stale_repo = db.get(Repository, "repo-stale-ingest")
            assert active_repo is not None and active_repo.status == "cloning"
            assert stale_repo is not None and stale_repo.status == "failed"

            active_gen = db.get(IndexGeneration, "gen-active-build")
            stale_gen = db.get(IndexGeneration, "gen-stale-build")
            assert active_gen is not None and active_gen.status == "building"
            assert stale_gen is not None and stale_gen.status == "failed"
            assert (
                db.scalar(select(CodeChunk).where(CodeChunk.generation_id == "gen-stale-build"))
                is None
            )

        # Active directories must survive; stale and orphan directories must be removed
        assert active_repo_dir.exists()
        assert active_gen_dir.exists()
        assert not stale_repo_dir.exists()
        assert not stale_gen_dir.exists()
        assert not orphan_gen_dir.exists()
    finally:
        engine.dispose()


def test_retry_after_failed_ingestion_and_url_normalization(tmp_path: Path) -> None:
    """Failed ingestion cleans lock so normalized URL variants can be retried cleanly."""
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    SessionLocal = create_session_factory(engine)

    class _FailCloneFetcher(_StaticFetcher):
        def clone_repository(self, clone_url: str, target_dir: Path, *, branch=None) -> None:
            raise RepositoryNetworkError("simulated network/disk error")

    try:
        with SessionLocal() as db:
            failing_service = RepositoryIngestionService(
                settings=settings,
                fetcher=_FailCloneFetcher({"a.py": "x = 1\n"}),
            )
            with pytest.raises(RepositoryNetworkError):
                failing_service.ingest_repository(db, "https://github.com/octocat/RetryRepo.git")

            failed_row = db.scalar(select(Repository))
            assert failed_row is not None and failed_row.status == "failed"

            ok_service = RepositoryIngestionService(
                settings=settings,
                fetcher=_StaticFetcher({"a.py": "x = 1\n"}),
            )
            recovered = ok_service.ingest_repository(
                db,
                "https://github.com/OCTOCAT/RetryRepo/",
            )
            assert recovered.status == "completed"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Priority C — Cross-operation concurrency & independent repository parallelism
# ---------------------------------------------------------------------------


def test_cross_operation_refresh_blocked_by_active_index_and_index_abort_on_repo_change(
    tmp_path: Path,
) -> None:
    """force_refresh blocks on building index; indexing aborts cleanly if repo state mutates."""
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    SessionLocal = create_session_factory(engine)

    try:
        ingest = RepositoryIngestionService(
            settings=settings,
            fetcher=_StaticFetcher({"app.py": "def ok():\n    return 1\n"}),
        )
        with SessionLocal() as db:
            repo = ingest.ingest_repository(db, "https://github.com/octocat/cross-op")
            CodeParsingService(settings=settings).parse_repository(db, repo.id)
            repo_id = repo.id

        # Seed a building IndexGeneration and confirm force_refresh raises 409 Conflict
        with SessionLocal() as db:
            db.add(
                IndexGeneration(
                    id="gen-lock-1",
                    repository_id=repo_id,
                    repo_fingerprint="fp",
                    status="building",
                    is_active=False,
                    embedding_model="fake",
                    embedding_dimension=4,
                    index_dir=str(settings.indexes_dir / repo_id / "generations" / "gen-lock-1"),
                    index_sha256="",
                )
            )
            db.commit()

            with pytest.raises(RepositoryConflictError, match="indexing is in progress"):
                ingest.ingest_repository(
                    db,
                    "https://github.com/octocat/cross-op",
                    force_refresh=True,
                )

            db.execute(delete(IndexGeneration).where(IndexGeneration.id == "gen-lock-1"))
            db.commit()

        # Simulate concurrent state mutation mid-indexing -> must roll back & preserve safety
        class _MutatingVectorStore(FaissVectorStore):
            def build_and_validate_generation(self, **kwargs):
                gen_dir = self.generation_dir_for(kwargs["repository_id"], kwargs["generation_id"])
                gen_dir.mkdir(parents=True, exist_ok=True)
                with SessionLocal() as other_db:
                    other_repo = other_db.get(Repository, kwargs["repository_id"])
                    assert other_repo is not None
                    other_repo.status = "cloning"
                    other_db.commit()
                from app.embeddings.vector_store import BuiltGenerationArtifacts

                return BuiltGenerationArtifacts(
                    generation_dir=gen_dir,
                    index_file=gen_dir / "index.faiss",
                    manifest_file=gen_dir / "manifest.json",
                    dimension=kwargs["dimension"],
                    index_sha256="0" * 64,
                    vector_count=len(kwargs["vectors"]),
                )

        with SessionLocal() as db:
            idx_svc = SemanticIndexingService(
                settings=settings,
                embedder=_FakeEmbedder(),
                vector_store=_MutatingVectorStore(indexes_dir=settings.indexes_dir),
            )
            with pytest.raises(IndexingConflictError, match="changed state"):
                idx_svc.index_repository(db, repo_id)
            gens = list(
                db.scalars(
                    select(IndexGeneration).where(IndexGeneration.repository_id == repo_id)
                ).all()
            )
            assert all(not g.is_active and g.status == "failed" for g in gens)
    finally:
        engine.dispose()


def test_independent_repositories_execute_concurrently_without_starvation(tmp_path: Path) -> None:
    """Two distinct repositories complete parsing concurrently against shared SQLite WAL DB."""
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    SessionLocal = create_session_factory(engine)

    try:
        ingest = RepositoryIngestionService(
            settings=settings,
            fetcher=_StaticFetcher({"mod.py": "def fn(x):\n    return x + 1\n"}),
        )
        with SessionLocal() as db:
            r1 = ingest.ingest_repository(db, "https://github.com/octocat/par-1")
            r2 = ingest.ingest_repository(db, "https://github.com/octocat/par-2")
            r1_id, r2_id = r1.id, r2.id

        parser = CodeParsingService(settings=settings)

        def _run_parse(rid: str) -> str:
            with SessionLocal() as thread_db:
                run, _ = parser.parse_repository(thread_db, rid)
                return run.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_run_parse, r1_id)
            f2 = pool.submit(_run_parse, r2_id)
            assert f1.result(timeout=10.0) == "completed"
            assert f2.result(timeout=10.0) == "completed"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Priority D — Path traversal and symlink containment in vector store & safe_rmtree
# ---------------------------------------------------------------------------


def test_vector_store_and_safe_rmtree_reject_traversal_and_escape(tmp_path: Path) -> None:
    """Vector store blocks traversal; safe_rmtree enforces containment and symlink safety."""
    indexes_dir = tmp_path / "indexes"
    store = FaissVectorStore(indexes_dir=indexes_dir)

    for bad_repo in ("repo-a/../repo-b", "..", ".", "a\\b", "repo\x00x", " repo "):
        with pytest.raises(RepositorySecurityError):
            store.generation_dir_for(bad_repo, "gen-1")
        with pytest.raises(RepositorySecurityError):
            store.repo_indexes_dir(bad_repo)

    for bad_gen in ("../other", "..", ".", "g/1", ""):
        with pytest.raises(RepositorySecurityError):
            store.generation_dir_for("repo-1", bad_gen)

    # Containment enforcement prevents deleting sibling dir outside expected_parent
    repos_root = tmp_path / "repos"
    repos_root.mkdir()
    outside = tmp_path / "outside_victim"
    outside.mkdir()
    (outside / "important.txt").write_text("safe", encoding="utf-8")

    with pytest.raises(RepositorySecurityError):
        safe_rmtree(outside, expected_parent=repos_root)
    assert (outside / "important.txt").exists()

    # Symlink handling: if host OS allows creating symlinks without elevation, verify safe_rmtree
    # unlinks the symlink without deleting the external directory target.
    link_path = repos_root / "evil-link"
    try:
        os.symlink(outside, link_path, target_is_directory=True)
    except OSError:
        pytest.skip("Host OS privilege does not allow unprivileged symlink creation.")
    safe_rmtree(link_path, expected_parent=repos_root)
    assert not link_path.exists()
    assert not link_path.is_symlink()
    assert (outside / "important.txt").exists()


# ---------------------------------------------------------------------------
# Priority F — HeavyJobLimiter saturation, non-blocking reads, and release on error
# ---------------------------------------------------------------------------


def test_heavy_job_limiter_returns_503_when_saturated_without_blocking_reads(
    tmp_path: Path,
) -> None:
    """Saturating max_concurrent_heavy_jobs returns 503 for new heavy jobs while reads stay 200."""
    settings = Settings(
        environment="test",
        log_level="WARNING",
        data_dir=tmp_path / "data",
        max_concurrent_heavy_jobs=1,
    )
    release_first = threading.Event()
    blocker_fetcher = _StaticFetcher({"a.py": "x = 1\n"}, barrier=None)
    ingest_service = RepositoryIngestionService(settings=settings, fetcher=blocker_fetcher)
    app: FastAPI = create_app(settings=settings, ingestion_service=ingest_service)

    async def _scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ready_resp = await client.post(
                "/api/repositories/analyze",
                json={"url": "https://github.com/octocat/ready-read"},
            )
            assert ready_resp.status_code in (200, 201)
            ready_id = ready_resp.json()["id"]

            blocker_fetcher.entered.clear()
            blocker_fetcher.barrier = release_first

            first_task = asyncio.create_task(
                client.post(
                    "/api/repositories/analyze",
                    json={"url": "https://github.com/octocat/heavy-one"},
                )
            )
            entered = await asyncio.to_thread(blocker_fetcher.entered.wait, 5.0)
            assert entered is True

            busy_resp = await client.post(
                "/api/repositories/analyze",
                json={"url": "https://github.com/octocat/heavy-two"},
            )
            assert busy_resp.status_code == 503, busy_resp.text
            assert busy_resp.json()["error_code"] == "server_busy"

            # Read-only endpoints MUST continue responding immediately with 200
            assert (await client.get("/api/health")).status_code == 200
            assert (await client.get(f"/api/repositories/{ready_id}")).status_code == 200

            # Duplicate in-flight repo still prioritizes 409 Conflict over 503 busy
            conflict_resp = await client.post(
                "/api/repositories/analyze",
                json={"url": "https://github.com/octocat/heavy-one"},
            )
            assert conflict_resp.status_code == 409

            release_first.set()
            first_resp = await first_task
            assert first_resp.status_code in (200, 201)

            # Slot cleanly released -> next heavy job succeeds
            blocker_fetcher.barrier = None
            second_resp = await client.post(
                "/api/repositories/analyze",
                json={"url": "https://github.com/octocat/heavy-after"},
            )
            assert second_resp.status_code in (200, 201)

    try:
        asyncio.run(_scenario())
    finally:
        release_first.set()
        app.state.db_engine.dispose()


def test_heavy_job_limiter_releases_slot_on_exception() -> None:
    """Failed heavy operation still releases semaphore capacity in finally."""
    from app.core.concurrency import HeavyJobLimiter

    limiter = HeavyJobLimiter(max_concurrent=1)
    with pytest.raises(RuntimeError):
        with limiter.acquire_slot(operation="test"):
            with pytest.raises(ServiceBusyError):
                with limiter.acquire_slot(operation="nested"):
                    pass
            raise RuntimeError("job crashed")

    # Capacity must now be free again
    with limiter.acquire_slot(operation="recovery"):
        pass


# ---------------------------------------------------------------------------
# Priority G — FAISS & SQLite fault injection and preservation of active state
# ---------------------------------------------------------------------------


def test_fault_injection_preserves_prior_active_index_on_db_commit_failure(
    tmp_path: Path,
) -> None:
    """Activation DB failure preserves prior valid generation and deletes staged build dir."""
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    SessionLocal = create_session_factory(engine)

    try:
        ingest = RepositoryIngestionService(
            settings=settings,
            fetcher=_StaticFetcher({"app.py": "def run():\n    return 42\n"}),
        )
        with SessionLocal() as db:
            repo = ingest.ingest_repository(db, "https://github.com/octocat/fault-repo")
            CodeParsingService(settings=settings).parse_repository(db, repo.id)
            repo_id = repo.id

            # Seed known-good active generation G1 directly on disk + DB
            g1_dir = settings.indexes_dir / repo_id / "generations" / "gen-g1"
            g1_dir.mkdir(parents=True, exist_ok=True)
            (g1_dir / "index.faiss").write_bytes(b"valid-stub-index")
            (g1_dir / "manifest.json").write_text('{"schema_version":1}', encoding="utf-8")

            g1 = IndexGeneration(
                id="gen-g1",
                repository_id=repo_id,
                repo_fingerprint="fp",
                status="active",
                is_active=True,
                embedding_model="fake/all-MiniLM-L6-v2",
                embedding_dimension=4,
                chunk_count=1,
                vector_count=1,
                index_dir=str(g1_dir),
                index_sha256="a" * 64,
            )
            db.add(g1)
            db.commit()

            class _StubBuiltVectorStore(FaissVectorStore):
                def build_and_validate_generation(self, **kwargs):
                    staged_dir = self.generation_dir_for(
                        kwargs["repository_id"], kwargs["generation_id"]
                    )
                    staged_dir.mkdir(parents=True, exist_ok=True)
                    (staged_dir / "index.faiss").write_bytes(b"new-bytes")
                    (staged_dir / "manifest.json").write_text("{}", encoding="utf-8")
                    from app.embeddings.vector_store import BuiltGenerationArtifacts

                    return BuiltGenerationArtifacts(
                        generation_dir=staged_dir,
                        index_file=staged_dir / "index.faiss",
                        manifest_file=staged_dir / "manifest.json",
                        dimension=kwargs["dimension"],
                        index_sha256="b" * 64,
                        vector_count=len(kwargs["vectors"]),
                    )

            svc = SemanticIndexingService(
                settings=settings,
                embedder=_FakeEmbedder(),
                vector_store=_StubBuiltVectorStore(indexes_dir=settings.indexes_dir),
            )

            # Fail specifically on the final activation commit after reservation already succeeded
            original_commit = db.commit
            commit_calls = {"count": 0}

            def failing_activation_commit():
                commit_calls["count"] += 1
                if commit_calls["count"] == 2:
                    raise SQLAlchemyError("simulated disk-full on activation commit")
                return original_commit()

            db.commit = failing_activation_commit  # type: ignore[method-assign]
            try:
                with pytest.raises(SQLAlchemyError, match="simulated disk-full"):
                    svc.index_repository(db, repo_id, force_rebuild=True)
            finally:
                db.commit = original_commit  # type: ignore[method-assign]

            db.expire_all()
            preserved_g1 = db.get(IndexGeneration, "gen-g1")
            assert preserved_g1 is not None
            assert preserved_g1.is_active is True
            assert preserved_g1.status == "active"
            assert g1_dir.exists()

            # Failed G2 generation dir was deleted and G2 is not active
            gens_parent = settings.indexes_dir / repo_id / "generations"
            assert [p.name for p in gens_parent.iterdir()] == ["gen-g1"]
    finally:
        engine.dispose()


def test_real_faiss_corrupt_and_stale_errors_when_faiss_available(tmp_path: Path) -> None:
    """When FAISS CPU is installed (WSL2), verify corrupt-index and stale-index domain errors."""
    pytest.importorskip("faiss")

    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    SessionLocal = create_session_factory(engine)

    try:
        ingest = RepositoryIngestionService(
            settings=settings,
            fetcher=_StaticFetcher({"main.py": "def alpha():\n    return 'alpha'\n"}),
        )
        with SessionLocal() as db:
            repo = ingest.ingest_repository(db, "https://github.com/octocat/real-faiss")
            CodeParsingService(settings=settings).parse_repository(db, repo.id)
            svc = SemanticIndexingService(settings=settings, embedder=_FakeEmbedder())
            gen = svc.index_repository(db, repo.id)

            # Corrupt disk index.faiss and confirm cache invalidation + IndexCorruptError
            index_file = Path(gen.index_dir) / "index.faiss"
            index_file.write_bytes(b"corrupted-payload")
            svc.vector_store.invalidate_generation(Path(gen.index_dir))
            with pytest.raises(IndexCorruptError):
                svc.search_repository(db, repo.id, query="alpha")

            # Mark repository file hash changed -> search reports IndexStaleError
            repo_file = db.scalar(
                select(RepositoryFile).where(RepositoryFile.repository_id == repo.id)
            )
            assert repo_file is not None
            repo_file.sha256 = "f" * 64
            db.commit()
            with pytest.raises(IndexStaleError):
                svc.search_repository(db, repo.id, query="alpha")
    finally:
        engine.dispose()


def test_phase3_gate_lease_fencing_heartbeat_and_cleanup(tmp_path: Path) -> None:
    """Expired ingest/index owners cannot finalize; heartbeat threads stop cleanly."""
    settings = Settings(
        environment="test",
        log_level="WARNING",
        data_dir=tmp_path / "data",
        analysis_lease_seconds=30,
        analysis_heartbeat_interval_seconds=2,
    )
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    SessionLocal = create_session_factory(engine)

    try:
        # 1. Ingestion lease stolen mid-clone -> stale owner fails with RepositoryConflictError
        class _StealIngestLeaseFetcher(_StaticFetcher):
            def clone_repository(self, clone_url: str, target_dir: Path, *, branch=None) -> None:
                super().clone_repository(clone_url, target_dir, branch=branch)
                with SessionLocal() as thief_db:
                    row = thief_db.scalar(
                        select(Repository).where(Repository.status == "cloning")
                    )
                    assert row is not None
                    row.owner_token = "stolen-owner-token"
                    row.lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
                    thief_db.commit()

        ingest_svc = RepositoryIngestionService(
            settings=settings,
            fetcher=_StealIngestLeaseFetcher({"a.py": "x = 1\n"}),
        )
        with SessionLocal() as db:
            with pytest.raises(RepositoryConflictError, match="lease"):
                ingest_svc.ingest_repository(db, "https://github.com/octocat/lease-ingest")

        # 2. Index lease stolen mid-build -> stale owner cannot activate or deactivate G1
        ok_ingest = RepositoryIngestionService(
            settings=settings,
            fetcher=_StaticFetcher({"a.py": "def ok():\n    return 1\n"}),
        )
        with SessionLocal() as db:
            repo = ok_ingest.ingest_repository(db, "https://github.com/octocat/lease-index")
            CodeParsingService(settings=settings).parse_repository(db, repo.id)
            repo_id = repo.id

            g1_dir = settings.indexes_dir / repo_id / "generations" / "gen-g1-owner"
            g1_dir.mkdir(parents=True, exist_ok=True)
            (g1_dir / "index.faiss").write_bytes(b"ok")
            (g1_dir / "manifest.json").write_text('{"schema_version":1}', encoding="utf-8")
            db.add(
                IndexGeneration(
                    id="gen-g1-owner",
                    repository_id=repo_id,
                    repo_fingerprint="fp",
                    status="active",
                    is_active=True,
                    embedding_model="fake/all-MiniLM-L6-v2",
                    embedding_dimension=4,
                    chunk_count=1,
                    vector_count=1,
                    index_dir=str(g1_dir),
                    index_sha256="a" * 64,
                )
            )
            db.commit()

            class _StealIndexLeaseStore(FaissVectorStore):
                def build_and_validate_generation(self, **kwargs):
                    staged_dir = self.generation_dir_for(
                        kwargs["repository_id"], kwargs["generation_id"]
                    )
                    staged_dir.mkdir(parents=True, exist_ok=True)
                    with SessionLocal() as thief_db:
                        gen_row = thief_db.get(IndexGeneration, kwargs["generation_id"])
                        assert gen_row is not None
                        gen_row.owner_token = "stolen-index-token"
                        thief_db.commit()
                    from app.embeddings.vector_store import BuiltGenerationArtifacts

                    return BuiltGenerationArtifacts(
                        generation_dir=staged_dir,
                        index_file=staged_dir / "index.faiss",
                        manifest_file=staged_dir / "manifest.json",
                        dimension=kwargs["dimension"],
                        index_sha256="b" * 64,
                        vector_count=len(kwargs["vectors"]),
                    )

            idx_svc = SemanticIndexingService(
                settings=settings,
                embedder=_FakeEmbedder(),
                vector_store=_StealIndexLeaseStore(indexes_dir=settings.indexes_dir),
            )
            with pytest.raises(IndexingConflictError, match="lost"):
                idx_svc.index_repository(db, repo_id, force_rebuild=True)

            db.expire_all()
            g1 = db.get(IndexGeneration, "gen-g1-owner")
            assert g1 is not None and g1.is_active is True
            assert g1_dir.exists()

        # Verify all heartbeat threads stopped cleanly
        import time

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            alive_hb = [
                t for t in threading.enumerate()
                if t.is_alive() and t.name.startswith(("repomind-ingest-", "repomind-index-"))
            ]
            if not alive_hb:
                break
            time.sleep(0.05)
        assert not [
            t.name for t in threading.enumerate()
            if t.is_alive() and t.name.startswith(("repomind-ingest-", "repomind-index-"))
        ]
    finally:
        engine.dispose()


def test_phase3_gate_vector_store_windows_names_and_symlink_parents(tmp_path: Path) -> None:
    """Reject Windows drive-relative/ADS/reserved/dot segments and symlinked parents."""
    indexes_dir = tmp_path / "indexes"
    indexes_dir.mkdir()
    store = FaissVectorStore(indexes_dir=indexes_dir)

    for bad in ("C:repo", "foo:$DATA", "CON", "nul.txt", "COM1", "LPT9", "repo.", "repo ", "a\nb"):
        with pytest.raises(RepositorySecurityError):
            store.repo_indexes_dir(bad)
        with pytest.raises(RepositorySecurityError):
            store.generation_dir_for("valid-repo", bad)

    # Symlinked indexes_dir parent must be rejected cleanly
    target_real = tmp_path / "real_target"
    target_real.mkdir()
    symlink_root = tmp_path / "linked_indexes"
    try:
        os.symlink(target_real, symlink_root, target_is_directory=True)
    except OSError:
        pytest.skip("Host OS privilege does not allow unprivileged symlink creation.")
    linked_store = FaissVectorStore(indexes_dir=symlink_root)
    with pytest.raises(RepositorySecurityError):
        linked_store.generation_dir_for("valid-repo", "gen-1")


def test_phase3_gate_cross_op_refresh_and_parse_races(tmp_path: Path) -> None:
    """Indexing starting after refresh preflight blocks replacement; parse sees refresh."""
    settings = Settings(environment="test", log_level="WARNING", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    SessionLocal = create_session_factory(engine)

    try:
        seed_ingest = RepositoryIngestionService(
            settings=settings,
            fetcher=_StaticFetcher({"mod.py": "def v1():\n    return 1\n"}),
        )
        with SessionLocal() as db:
            repo = seed_ingest.ingest_repository(db, "https://github.com/octocat/race-repo")
            repo_id = repo.id

        # 1. Simulate index starting after force_refresh preflight -> commit step blocks refresh
        class _SpawnIndexDuringCloneFetcher(_StaticFetcher):
            def clone_repository(self, clone_url: str, target_dir: Path, *, branch=None) -> None:
                super().clone_repository(clone_url, target_dir, branch=branch)
                with SessionLocal() as other_db:
                    other_db.add(
                        IndexGeneration(
                            id="gen-mid-refresh",
                            repository_id=repo_id,
                            repo_fingerprint="fp",
                            status="building",
                            is_active=False,
                            embedding_model="fake",
                            embedding_dimension=4,
                            index_dir=str(
                                settings.indexes_dir / repo_id / "generations" / "gen-mid-refresh"
                            ),
                            index_sha256="",
                        )
                    )
                    other_db.commit()

        race_ingest = RepositoryIngestionService(
            settings=settings,
            fetcher=_SpawnIndexDuringCloneFetcher({"mod.py": "def v2():\n    return 2\n"}),
        )
        with SessionLocal() as db:
            with pytest.raises(RepositoryConflictError, match="indexing is in progress"):
                race_ingest.ingest_repository(
                    db,
                    "https://github.com/octocat/race-repo",
                    force_refresh=True,
                )
            # Original completed repo remains intact
            orig = db.get(Repository, repo_id)
            assert orig is not None and orig.status == "completed"
            db.execute(delete(IndexGeneration).where(IndexGeneration.id == "gen-mid-refresh"))
            db.commit()

        # 2. Simulate parsing during workspace replacement -> status != completed aborts swap
        class _FlipStatusParser:
            language = "Python"

            def supports(self, language: str) -> bool:
                return language == "Python"

            def parse_file(self, *args, **kwargs):
                from app.analyzers.python_parser import PythonAstParser

                with SessionLocal() as other_db:
                    r = other_db.get(Repository, repo_id)
                    assert r is not None
                    r.status = "cloning"
                    other_db.commit()
                return PythonAstParser().parse_file(*args, **kwargs)

        from app.analyzers.base import ParserRegistry

        reg = ParserRegistry()
        reg.register(_FlipStatusParser())  # type: ignore[arg-type]
        parser = CodeParsingService(settings=settings, registry=reg)
        with SessionLocal() as db:
            with pytest.raises(RepositoryConflictError, match="changed state"):
                parser.parse_repository(db, repo_id)
    finally:
        engine.dispose()
