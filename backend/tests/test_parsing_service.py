"""Unit and integration tests for CodeParsingService, idempotency, and atomic reparse."""

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.core.exceptions import RepoMindError, RepositoryNotParsedError
from app.database.session import create_db_engine, create_session_factory, init_db
from app.models.code_analysis import CodeDependency, CodeSymbol, ParsedFile, RepositoryParseRun
from app.models.repository import Repository, RepositoryFile
from app.services.github_client import RemoteRepoMetadata
from app.services.ingestion_service import RepositoryIngestionService
from app.services.parsing_service import CodeParsingService
from app.services.url_validator import ParsedGitHubRepo


class LocalDirFetcher:
    """Copies files into the isolated repo workspace without network calls."""

    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="Synthetic parse repo",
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


def test_parsing_service_handles_bad_files_duplicate_runs_and_no_lazy_parse(
    tmp_path: Path,
) -> None:
    """Bad Python files do not abort parse; duplicate parse is idempotent; no auto-parse."""
    files = {
        "requirements.txt": "fastapi>=0.115.0\n",
        "pkg/__init__.py": "",
        "pkg/good.py": (
            "from fastapi import FastAPI\n"
            "from . import helper\n\n"
            "def create_app() -> FastAPI:\n"
            "    return FastAPI()\n"
        ),
        "pkg/helper.py": "def assist() -> int:\n    return 1\n",
        "pkg/broken.py": "def broken(:\n    pass\n",
        "README.md": "# Docs\n",
    }
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    ingest_svc = RepositoryIngestionService(settings=settings, fetcher=LocalDirFetcher(files))
    parse_svc = CodeParsingService(settings=settings)

    with session_factory() as db:
        repo = ingest_svc.ingest_repository(db, "https://github.com/octocat/parse-demo")

        # Lazy parsing is disabled by default on read endpoints
        with pytest.raises(RepositoryNotParsedError):
            parse_svc.require_parsed_run(db, repo.id)

        run1, file_rows1 = parse_svc.parse_repository(db, repo.id)
        assert run1.parsed_files_count == 3  # __init__.py, good.py, helper.py
        assert run1.failed_files_count == 1  # broken.py
        assert run1.unsupported_files_count == 2  # requirements.txt, README.md
        assert len(file_rows1) == 6

        # Duplicate parsing without force_reparse reuses run without duplicating rows
        run2, _ = parse_svc.parse_repository(db, repo.id, force_reparse=False)
        assert run2.id == run1.id
        assert db.query(CodeSymbol).count() == run1.total_symbols
        assert db.query(CodeDependency).count() == run1.total_dependencies

    engine.dispose()


def test_atomic_force_reparse_preserves_previous_results_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failed force_reparse rolls back cleanly and preserves prior successful symbols/deps."""
    files = {
        "app.py": "import os\n\ndef initial_fn() -> int:\n    return 42\n",
    }
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    ingest_svc = RepositoryIngestionService(settings=settings, fetcher=LocalDirFetcher(files))
    parse_svc = CodeParsingService(settings=settings)

    with session_factory() as db:
        repo = ingest_svc.ingest_repository(db, "https://github.com/octocat/atomic-demo")
        initial_run, _ = parse_svc.parse_repository(db, repo.id)
        initial_run_id = initial_run.id

        # Update file on disk, then simulate DB commit failure during force_reparse
        assert repo.local_path is not None
        (Path(repo.local_path) / "app.py").write_text(
            "def modified_fn() -> int:\n    return 99\n",
            encoding="utf-8",
        )

        original_commit = db.commit

        def failing_commit() -> None:
            raise SQLAlchemyError("simulated disk full during commit")

        monkeypatch.setattr(db, "commit", failing_commit)
        with pytest.raises(RepoMindError, match="previous results preserved"):
            parse_svc.parse_repository(db, repo.id, force_reparse=True)
        monkeypatch.setattr(db, "commit", original_commit)

        # Previous successful run, parsed files, symbols, and deps MUST still be intact
        preserved_run = db.scalar(
            select(RepositoryParseRun).where(RepositoryParseRun.repository_id == repo.id)
        )
        assert preserved_run is not None
        assert preserved_run.id == initial_run_id
        symbols = list(
            db.scalars(select(CodeSymbol).where(CodeSymbol.repository_id == repo.id)).all()
        )
        assert [s.name for s in symbols] == ["initial_fn"]
        assert db.query(ParsedFile).filter_by(repository_id=repo.id).count() == 1
        assert db.query(CodeDependency).filter_by(repository_id=repo.id).count() == 1

    engine.dispose()


def test_m2_database_migration_compatibility_cascade_and_real_sqlite_rollback(
    tmp_path: Path,
) -> None:
    """init_db() preserves M2 data, enables FK cascade, and rolls back real SQLite failures."""
    db_path = tmp_path / "legacy_m2.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE repositories (
            id VARCHAR(36) PRIMARY KEY, url VARCHAR(512) NOT NULL, owner VARCHAR(100) NOT NULL,
            name VARCHAR(200) NOT NULL, default_branch VARCHAR(120), description TEXT,
            status VARCHAR(32) NOT NULL, error_message TEXT, local_path VARCHAR(1024),
            total_files INTEGER NOT NULL, total_size_bytes INTEGER NOT NULL,
            total_lines INTEGER NOT NULL, excluded_files_count INTEGER NOT NULL,
            languages_json TEXT NOT NULL, important_files_json TEXT NOT NULL,
            excluded_reasons_json TEXT NOT NULL, structure_json TEXT NOT NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE repository_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT, repository_id VARCHAR(36) NOT NULL,
            path VARCHAR(1024) NOT NULL, name VARCHAR(255) NOT NULL,
            extension VARCHAR(32) NOT NULL, language VARCHAR(64),
            size_bytes INTEGER NOT NULL, line_count INTEGER NOT NULL,
            is_important BOOLEAN NOT NULL, sha256 VARCHAR(64) NOT NULL,
            FOREIGN KEY(repository_id) REFERENCES repositories(id) ON DELETE CASCADE
        )"""
    )
    repo_dir = tmp_path / "data" / "repos" / "r1"
    repo_dir.mkdir(parents=True)
    (repo_dir / "a.py").write_text("import os\ndef initial_fn():\n    return 1\n", encoding="utf-8")
    conn.execute(
        "INSERT INTO repositories VALUES ('r1','https://github.com/o/n','o','n','main',NULL,"
        "'completed',NULL,?,1,40,3,0,'{}','[]','{}','{}','2026-01-01','2026-01-01')",
        (str(repo_dir),),
    )
    conn.execute(
        "INSERT INTO repository_files (repository_id,path,name,extension,language,"
        "size_bytes,line_count,is_important,sha256) "
        "VALUES ('r1','a.py','a.py','.py','Python',40,3,0,'abc')"
    )
    conn.commit()
    conn.close()

    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        database_url=f"sqlite:///{db_path.as_posix()}",
    )
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)
    parse_svc = CodeParsingService(settings=settings)

    with session_factory() as db:
        assert db.query(Repository).count() == 1
        assert db.query(RepositoryFile).count() == 1
        run1, _ = parse_svc.parse_repository(db, "r1")
        run1_id = run1.id

    # Trigger real SQLite IntegrityError after DELETE+flush inside force_reparse
    with engine.begin() as c:
        c.execute(
            text(
                "CREATE TRIGGER fail_new_sym BEFORE INSERT ON code_symbols "
                "WHEN NEW.name = 'new_fn' "
                "BEGIN SELECT RAISE(ABORT, 'real sqlite abort'); END;"
            )
        )

    (repo_dir / "a.py").write_text("import json\ndef new_fn():\n    return 2\n", encoding="utf-8")
    with session_factory() as db:
        with pytest.raises(RepoMindError, match="previous results preserved"):
            parse_svc.parse_repository(db, "r1", force_reparse=True)

        preserved = db.scalar(
            select(RepositoryParseRun).where(RepositoryParseRun.repository_id == "r1")
        )
        assert preserved is not None
        assert preserved.id == run1_id
        assert [s.name for s in db.query(CodeSymbol).filter_by(repository_id="r1").all()] == [
            "initial_fn"
        ]

        # Verify ON DELETE CASCADE removes all M3 child rows when Repository is deleted
        db.execute(text("DELETE FROM repositories WHERE id='r1'"))
        db.commit()
        assert db.query(RepositoryParseRun).count() == 0
        assert db.query(ParsedFile).count() == 0
        assert db.query(CodeSymbol).count() == 0
        assert db.query(CodeDependency).count() == 0

    engine.dispose()
