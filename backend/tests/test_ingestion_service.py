"""Unit and integration tests for RepositoryIngestionService and GitPython cloning."""

import shutil
from pathlib import Path

import pytest
from git import Repo

from app.core.config import Settings
from app.core.exceptions import (
    RepositoryConflictError,
    RepositoryLimitExceededError,
    RepositoryNetworkError,
    RepositoryNotFoundOrPrivateError,
)
from app.database.session import create_db_engine, create_session_factory, init_db
from app.models.repository import Repository, RepositoryFile
from app.services.github_client import RemoteRepoMetadata
from app.services.ingestion_service import RepositoryIngestionService, safe_rmtree
from app.services.url_validator import ParsedGitHubRepo


class FakeFetcher:
    """Deterministic fetcher copying a local synthetic git repo into target_dir."""

    def __init__(
        self,
        source_repo_dir: Path | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.source_repo_dir = source_repo_dir
        self.error = error

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        if self.error is not None:
            raise self.error
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="Synthetic test repository",
            size_kb=12,
            is_private=False,
        )

    def clone_repository(
        self,
        clone_url: str,
        target_dir: Path,
        *,
        branch: str | None = None,
    ) -> None:
        assert self.source_repo_dir is not None
        shutil.copytree(self.source_repo_dir, target_dir)


def _create_local_git_repo(repo_dir: Path) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    repo = Repo.init(repo_dir)
    try:
        (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
        (repo_dir / "app.py").write_text("def run():\n    return True\n", encoding="utf-8")
        (repo_dir / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        repo.index.add(["README.md", "app.py", ".env"])
        repo.index.commit("initial commit")
    finally:
        repo.close()
    return repo_dir


def test_ingestion_service_clones_scans_and_persists(tmp_path: Path) -> None:
    """Ingesting a synthetic repo via GitPython persists Repository and file rows."""
    source_repo = _create_local_git_repo(tmp_path / "upstream_repo")
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    service = RepositoryIngestionService(settings=settings, fetcher=FakeFetcher(source_repo))

    with session_factory() as db:
        repo_record = service.ingest_repository(db, "https://github.com/octocat/demo-app")
        assert repo_record.status == "completed"
        assert repo_record.owner == "octocat"
        assert repo_record.name == "demo-app"
        assert repo_record.total_files == 2
        assert repo_record.excluded_files_count >= 1  # .env excluded (.git dir pruned)

        files, total = service.list_repository_files(db, repo_record.id)
        assert total == 2
        assert [f.path for f in files] == ["README.md", "app.py"]

    engine.dispose()
    safe_rmtree(source_repo)


@pytest.mark.parametrize(
    "raised_exc",
    [
        RepositoryNotFoundOrPrivateError("Repository is private."),
        RepositoryNetworkError("Connection timed out."),
        RepositoryLimitExceededError("Repository exceeds 50 MB limit."),
    ],
)
def test_ingestion_service_cleans_up_and_marks_failed_on_error(
    tmp_path: Path,
    raised_exc: Exception,
) -> None:
    """Failures during cloning/scanning clean up workspace and persist failure status."""
    source_repo = _create_local_git_repo(tmp_path / "upstream_repo")
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        max_file_count=1 if isinstance(raised_exc, RepositoryLimitExceededError) else 2000,
    )
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    # For pre-clone metadata failures, metadata step raises before DB row creation.
    # For limit exceeded during scan, DB row is created and marked 'failed' with cleanup.
    fetcher = (
        FakeFetcher(source_repo)
        if isinstance(raised_exc, RepositoryLimitExceededError)
        else FakeFetcher(error=raised_exc)
    )
    service = RepositoryIngestionService(settings=settings, fetcher=fetcher)

    with session_factory() as db:
        with pytest.raises(type(raised_exc)):
            service.ingest_repository(db, "https://github.com/octocat/failing-repo")

        if isinstance(raised_exc, RepositoryLimitExceededError):
            persisted = db.query(Repository).one()
            assert persisted.status == "failed"
            assert persisted.local_path is None
            assert db.query(RepositoryFile).count() == 0

    # Ensure no leftover cloned directory remains on disk
    if settings.repos_dir.exists():
        assert list(settings.repos_dir.iterdir()) == []

    engine.dispose()
    safe_rmtree(source_repo)


def test_duplicate_repository_reuses_completed_and_rejects_in_progress(
    tmp_path: Path,
) -> None:
    """Duplicate URL reuses completed analysis; force_refresh replaces; in-progress conflicts."""
    source_repo = _create_local_git_repo(tmp_path / "upstream_repo")
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    clone_counter = {"count": 0}

    class CountingFetcher(FakeFetcher):
        def clone_repository(
            self,
            clone_url: str,
            target_dir: Path,
            *,
            branch: str | None = None,
        ) -> None:
            clone_counter["count"] += 1
            super().clone_repository(clone_url, target_dir, branch=branch)

    service = RepositoryIngestionService(settings=settings, fetcher=CountingFetcher(source_repo))

    with session_factory() as db:
        first = service.ingest_repository(db, "https://github.com/octocat/demo-app")
        reused = service.ingest_repository(db, "https://github.com/octocat/demo-app.git")
        assert reused.id == first.id
        assert clone_counter["count"] == 1

        refreshed = service.ingest_repository(
            db,
            "https://github.com/octocat/demo-app",
            force_refresh=True,
        )
        assert refreshed.id != first.id
        assert clone_counter["count"] == 2
        assert db.query(Repository).count() == 1
        assert db.get(Repository, first.id) is None
        assert not (settings.repos_dir / first.id).exists()

        refreshed.status = "scanning"
        db.commit()
        with pytest.raises(RepositoryConflictError):
            service.ingest_repository(db, "https://github.com/octocat/demo-app")

    engine.dispose()
    safe_rmtree(source_repo)


def test_failed_ingestion_cleanup_survives_rmtree_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disk cleanup OSError does not prevent DB failure persistence or mask root error."""
    source_repo = _create_local_git_repo(tmp_path / "upstream_repo")
    settings = Settings(environment="test", data_dir=tmp_path / "data", max_file_count=1)
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    monkeypatch.setattr(
        "app.services.ingestion_service.safe_rmtree",
        lambda _path: (_ for _ in ()).throw(PermissionError("locked")),
    )
    service = RepositoryIngestionService(settings=settings, fetcher=FakeFetcher(source_repo))

    with session_factory() as db:
        with pytest.raises(RepositoryLimitExceededError):
            service.ingest_repository(db, "https://github.com/octocat/locked-cleanup")

        persisted = db.query(Repository).one()
        assert persisted.status == "failed"
        assert persisted.local_path is None
        assert db.query(RepositoryFile).count() == 0

    engine.dispose()
    safe_rmtree(source_repo)
