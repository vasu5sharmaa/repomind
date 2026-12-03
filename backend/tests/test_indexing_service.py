"""Integration tests for SemanticIndexingService generation safety, recovery, and isolation."""

import math
from pathlib import Path

import pytest
from sqlalchemy import select, text

pytest.importorskip("faiss")

from app.core.config import Settings  # noqa: E402
from app.core.exceptions import (  # noqa: E402
    IndexCorruptError,
    IndexingConflictError,
    IndexStaleError,
    RepositoryNotParsedError,
)
from app.database.session import create_db_engine, create_session_factory, init_db  # noqa: E402
from app.models.embeddings import CodeChunk, IndexGeneration  # noqa: E402
from app.models.repository import Repository, RepositoryFile  # noqa: E402
from app.services.github_client import RemoteRepoMetadata  # noqa: E402
from app.services.indexing_service import (  # noqa: E402
    SemanticIndexingService,
    recover_interrupted_index_generations,
)
from app.services.ingestion_service import RepositoryIngestionService  # noqa: E402
from app.services.parsing_service import CodeParsingService  # noqa: E402
from app.services.url_validator import ParsedGitHubRepo  # noqa: E402


class FakeKeywordEmbedder:
    """Deterministic 384-dim embedder assigning orthogonal dimensions to code keywords."""

    model_name = "fake/all-MiniLM-L6-v2"
    dimension = 384

    def embed_texts(self, texts, *, batch_size=None):
        vectors = []
        for item in texts:
            vec = [0.0] * self.dimension
            for raw_tok in item.lower().replace("(", " ").replace(":", " ").split():
                tok = raw_tok.strip(".,'\"[]{}")
                if not tok:
                    continue
                idx = sum(ord(ch) * (pos + 1) for pos, ch in enumerate(tok)) % self.dimension
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class StaticRepoFetcher:
    """Offline stub fetcher populating a synthetic workspace."""

    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="Test repo",
            size_kb=20,
            is_private=False,
        )

    def clone_repository(
        self,
        clone_url: str,
        target_dir: Path,
        *,
        branch: str | None = None,
    ) -> None:
        target_dir.mkdir(parents=True, exist_ok=True)
        for rel_path, content in self.files.items():
            full = target_dir / rel_path
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")


def _ingest_and_optional_parse(
    settings: Settings,
    db,
    url: str,
    files: dict[str, str],
    *,
    parse: bool = True,
) -> str:
    ingest = RepositoryIngestionService(settings=settings, fetcher=StaticRepoFetcher(files))
    repo = ingest.ingest_repository(db, url)
    if parse:
        CodeParsingService(settings=settings).parse_repository(db, repo.id)
    return repo.id


def test_mandatory_m3_parse_for_python_and_null_parse_run_for_non_python_and_empty(
    tmp_path: Path,
) -> None:
    """Python repos require M3 parse (409); non-Python and empty repos have parse_run_id=None."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    svc = SemanticIndexingService(settings=settings, embedder=FakeKeywordEmbedder())

    with sf() as db:
        py_id = _ingest_and_optional_parse(
            settings,
            db,
            "https://github.com/octocat/py-unparsed",
            {"app.py": "def run():\n    return 1\n"},
            parse=False,
        )
        with pytest.raises(RepositoryNotParsedError):
            svc.index_repository(db, py_id)

        non_py_id = _ingest_and_optional_parse(
            settings,
            db,
            "https://github.com/octocat/docs-only",
            {"README.md": "# Documentation\nAuthentication uses JWT tokens.\n"},
            parse=False,
        )
        gen_non_py = svc.index_repository(db, non_py_id)
        assert gen_non_py.parse_run_id is None
        assert gen_non_py.chunk_count == 1

        empty_id = _ingest_and_optional_parse(
            settings,
            db,
            "https://github.com/octocat/empty-repo",
            {},
            parse=False,
        )
        gen_empty = svc.index_repository(db, empty_id)
        assert gen_empty.parse_run_id is None
        assert gen_empty.chunk_count == 0
        assert gen_empty.vector_count == 0
        _, empty_hits = svc.search_repository(db, empty_id, query="anything")
        assert empty_hits == []

    engine.dispose()


def test_duplicate_indexing_force_rebuild_and_failed_rebuild_preserves_old_active(
    tmp_path: Path,
) -> None:
    """Repeat index reuses generation; failed force_rebuild preserves prior active generation."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    svc = SemanticIndexingService(settings=settings, embedder=FakeKeywordEmbedder())

    with sf() as db:
        repo_id = _ingest_and_optional_parse(
            settings,
            db,
            "https://github.com/octocat/rebuild-demo",
            {"auth.py": "def verify_jwt_signature(token: str) -> bool:\n    return True\n"},
            parse=True,
        )
        gen1 = svc.index_repository(db, repo_id)
        gen1_reuse = svc.index_repository(db, repo_id, force_rebuild=False)
        assert gen1_reuse.id == gen1.id

        # Force rebuild creates gen2 and removes gen1 directory cleanly
        gen2 = svc.index_repository(db, repo_id, force_rebuild=True)
        assert gen2.id != gen1.id
        assert gen2.is_active is True
        assert not Path(gen1.index_dir).exists()
        assert Path(gen2.index_dir).is_dir()

        # Simulate failure during a third force_rebuild (SQLite trigger aborting chunk insert)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TRIGGER abort_rebuild BEFORE INSERT ON code_chunks "
                    "BEGIN SELECT RAISE(ABORT, 'simulated rebuild failure'); END;"
                )
            )

        with pytest.raises(Exception):  # noqa: B017
            svc.index_repository(db, repo_id, force_rebuild=True)

        # Previous active generation gen2 and its FAISS index MUST remain active and searchable
        active_after = db.scalar(
            select(IndexGeneration).where(
                IndexGeneration.repository_id == repo_id,
                IndexGeneration.is_active.is_(True),
            )
        )
        assert active_after is not None
        assert active_after.id == gen2.id
        assert Path(gen2.index_dir, "index.faiss").is_file()
        _, hits = svc.search_repository(db, repo_id, query="verify_jwt_signature")
        assert len(hits) == 1
        assert hits[0][0].file_path == "auth.py"

    engine.dispose()


def test_interrupted_build_recovery_orphan_cleanup_and_concurrent_lock(tmp_path: Path) -> None:
    """Startup recovery preserves active generation, cleans orphans, and DB blocks concurrency."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    svc = SemanticIndexingService(settings=settings, embedder=FakeKeywordEmbedder())

    with sf() as db:
        repo_id = _ingest_and_optional_parse(
            settings,
            db,
            "https://github.com/octocat/recovery-demo",
            {"main.py": "def start_server():\n    return 'started'\n"},
            parse=True,
        )
        active_gen = svc.index_repository(db, repo_id)

        # Create simulated orphan directory and interrupted 'building' DB row
        orphan_dir = settings.indexes_dir / repo_id / "generations" / "orphan-gen-123"
        orphan_dir.mkdir(parents=True, exist_ok=True)
        (orphan_dir / "index.faiss").write_bytes(b"partial")

        interrupted_row = IndexGeneration(
            id="interrupted-gen-456",
            repository_id=repo_id,
            parse_run_id=active_gen.parse_run_id,
            repo_fingerprint=active_gen.repo_fingerprint,
            status="building",
            is_active=False,
            embedding_model=active_gen.embedding_model,
            embedding_dimension=active_gen.embedding_dimension,
            index_dir=str(orphan_dir),
            index_sha256="",
        )
        db.add(interrupted_row)
        db.commit()

        # Database-level unique partial index must reject a second 'building' row
        with pytest.raises(IndexingConflictError):
            svc.index_repository(db, repo_id, force_rebuild=True)

        # Startup recovery marks interrupted row failed, deletes orphan, preserves active_gen
        recover_interrupted_index_generations(db, settings)
        recovered = db.get(IndexGeneration, "interrupted-gen-456")
        assert recovered is not None
        assert recovered.status == "failed"
        assert not orphan_dir.exists()
        assert Path(active_gen.index_dir, "index.faiss").is_file()

        # Indexing now works cleanly again after recovery cleared the building lock
        rebuilt = svc.index_repository(db, repo_id, force_rebuild=True)
        assert rebuilt.is_active is True

    engine.dispose()


def test_staleness_after_reparse_repo_isolation_corrupt_index_and_cascade(tmp_path: Path) -> None:
    """Detects stale parse_run_id, isolates repositories, detects corruption, and cascades."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    svc = SemanticIndexingService(settings=settings, embedder=FakeKeywordEmbedder())

    with sf() as db:
        repo_a = _ingest_and_optional_parse(
            settings,
            db,
            "https://github.com/octocat/repo-a",
            {"alpha.py": "def alpha_payment_gateway():\n    return 'alpha'\n"},
            parse=True,
        )
        repo_b = _ingest_and_optional_parse(
            settings,
            db,
            "https://github.com/octocat/repo-b",
            {"beta.py": "def beta_secret_analytics():\n    return 'beta'\n"},
            parse=True,
        )
        gen_a = svc.index_repository(db, repo_a)
        svc.index_repository(db, repo_b)

        # Repository isolation: searching repo_a must never return repo_b files
        _, hits_a = svc.search_repository(db, repo_a, query="beta_secret_analytics")
        assert all(chunk.repository_id == repo_a for chunk, _ in hits_a)
        assert all(chunk.file_path != "beta.py" for chunk, _ in hits_a)

        # Re-parsing repo_a creates a new parse_run_id -> active index becomes stale
        CodeParsingService(settings=settings).parse_repository(db, repo_a, force_reparse=True)
        status_a = svc.get_index_status(db, repo_a)
        assert status_a["status"] == "stale"
        assert status_a["is_stale"] is True
        with pytest.raises(IndexStaleError):
            svc.search_repository(db, repo_a, query="alpha_payment_gateway")

        # Re-indexing resolves staleness
        gen_a2 = svc.index_repository(db, repo_a, force_rebuild=False)
        assert gen_a2.id != gen_a.id
        assert svc.get_index_status(db, repo_a)["status"] == "completed"

        # Corrupt index detection
        Path(gen_a2.index_dir, "index.faiss").write_bytes(b"tampered")
        assert svc.get_index_status(db, repo_a)["status"] == "corrupt"
        with pytest.raises(IndexCorruptError):
            svc.search_repository(db, repo_a, query="alpha_payment_gateway")

        # Cascade delete removes generations and chunks when repository is deleted
        repo_obj = db.get(Repository, repo_a)
        assert repo_obj is not None
        db.delete(repo_obj)
        db.commit()
        assert db.query(IndexGeneration).filter_by(repository_id=repo_a).count() == 0
        assert db.query(CodeChunk).filter_by(repository_id=repo_a).count() == 0

    engine.dispose()


def test_fingerprint_staleness_validation_failure_preserves_active_and_sanitizes_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Covers fingerprint-only staleness, failed validation rollback, and error sanitization."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    svc = SemanticIndexingService(settings=settings, embedder=FakeKeywordEmbedder())

    with sf() as db:
        repo_id = _ingest_and_optional_parse(
            settings,
            db,
            "https://github.com/octocat/fp-stale-demo",
            {"service.py": "def verify_session():\n    return True\n"},
            parse=True,
        )
        gen1 = svc.index_repository(db, repo_id)
        assert svc.get_index_status(db, repo_id)["status"] == "completed"

        # Validation failure during rebuild must preserve gen1 and sanitize secrets/paths
        def broken_validate(*_args, **_kwargs):
            raise IndexCorruptError(
                f"Download via https://user:secret_tok@proxy.corp:8080 failed at "
                f"{settings.indexes_dir} with hf_secretToken12345"
            )

        monkeypatch.setattr(svc.vector_store, "_validate_files_on_disk", broken_validate)
        with pytest.raises(IndexCorruptError):
            svc.index_repository(db, repo_id, force_rebuild=True)

        monkeypatch.undo()
        active_after = db.scalar(
            select(IndexGeneration).where(
                IndexGeneration.repository_id == repo_id,
                IndexGeneration.is_active.is_(True),
            )
        )
        assert active_after is not None
        assert active_after.id == gen1.id
        _, hits = svc.search_repository(db, repo_id, query="verify_session")
        assert len(hits) == 1

        failed_rows = list(
            db.scalars(
                select(IndexGeneration).where(
                    IndexGeneration.repository_id == repo_id,
                    IndexGeneration.status == "failed",
                )
            ).all()
        )
        assert len(failed_rows) == 1
        err_msg = failed_rows[0].error_message or ""
        assert "secret_tok" not in err_msg
        assert "hf_secretToken12345" not in err_msg
        assert "proxy.corp" not in err_msg
        assert str(settings.indexes_dir) not in err_msg

        # Missing DB index_sha256 must be reported corrupt and rejected on search
        original_sha = active_after.index_sha256
        active_after.index_sha256 = ""
        db.commit()
        assert svc.get_index_status(db, repo_id)["status"] == "corrupt"
        with pytest.raises(IndexCorruptError):
            svc.search_repository(db, repo_id, query="verify_session")
        active_after.index_sha256 = original_sha
        db.commit()
        assert svc.get_index_status(db, repo_id)["status"] == "completed"

        # Fingerprint-only change (without changing parse_run_id) triggers stale detection
        repo_file = db.scalar(
            select(RepositoryFile).where(
                RepositoryFile.repository_id == repo_id,
                RepositoryFile.path == "service.py",
            )
        )
        assert repo_file is not None
        repo_file.sha256 = "f" * 64
        db.commit()

        stale_status = svc.get_index_status(db, repo_id)
        assert stale_status["status"] == "stale"
        assert stale_status["is_stale"] is True
        with pytest.raises(IndexStaleError):
            svc.search_repository(db, repo_id, query="verify_session")

    engine.dispose()
