"""Integration tests for repository ingestion and exploration API endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import (
    RepositoryConflictError,
    RepositoryLimitExceededError,
    RepositoryNetworkError,
    RepositoryNotFoundOrPrivateError,
)
from app.main import create_app
from app.services.github_client import RemoteRepoMetadata
from app.services.ingestion_service import RepositoryIngestionService
from app.services.url_validator import ParsedGitHubRepo


class StubApiFetcher:
    """In-memory stub fetcher populating a synthetic repo directory without network I/O."""

    def __init__(
        self,
        files: dict[str, str] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.files = files or {
            "README.md": "# FastAPI Demo\n",
            "src/api.py": "from fastapi import APIRouter\nrouter = APIRouter()\n",
            "src/utils.py": "def add(a: int, b: int) -> int:\n    return a + b\n",
            "web/app.ts": "export const appName = 'RepoMind';\n",
            ".env": "SECRET_KEY=should_not_appear\n",
        }
        self.error = error

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        if self.error is not None:
            raise self.error
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="Sample API repository",
            size_kb=100,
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
            file_path = target_dir / rel_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")


def _build_client(test_settings: Settings, fetcher: StubApiFetcher) -> TestClient:
    service = RepositoryIngestionService(settings=test_settings, fetcher=fetcher)
    app = create_app(settings=test_settings, ingestion_service=service)
    return TestClient(app)


def test_analyze_and_query_repository_endpoints(test_settings: Settings) -> None:
    """Full flow: POST /analyze -> GET summary, filtered /files, and /structure."""
    with _build_client(test_settings, StubApiFetcher()) as client:
        analyze_resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/sample-project"},
        )
        assert analyze_resp.status_code == 201
        data = analyze_resp.json()
        repo_id = data["id"]
        assert data["status"] == "completed"
        assert data["owner"] == "octocat"
        assert data["name"] == "sample-project"
        assert data["total_files"] == 4
        assert data["excluded_reasons"]["secret_or_env"] == 1
        assert "Python" in data["languages"]
        assert "TypeScript" in data["languages"]

        summary_resp = client.get(f"/api/repositories/{repo_id}")
        assert summary_resp.status_code == 200
        assert summary_resp.json()["id"] == repo_id

        files_resp = client.get(f"/api/repositories/{repo_id}/files")
        assert files_resp.status_code == 200
        files_payload = files_resp.json()
        assert files_payload["total"] == 4
        assert all(item["path"] != ".env" for item in files_payload["files"])

        py_files_resp = client.get(
            f"/api/repositories/{repo_id}/files",
            params={"language": "Python", "path_prefix": "src/"},
        )
        assert py_files_resp.status_code == 200
        py_payload = py_files_resp.json()
        assert py_payload["total"] == 2
        assert [item["path"] for item in py_payload["files"]] == ["src/api.py", "src/utils.py"]

        struct_resp = client.get(f"/api/repositories/{repo_id}/structure")
        assert struct_resp.status_code == 200
        struct_payload = struct_resp.json()
        assert struct_payload["name"] == "sample-project"
        assert struct_payload["structure"]["type"] == "directory"
        child_names = [child["name"] for child in struct_payload["structure"]["children"]]
        assert "src" in child_names
        assert "README.md" in child_names


def test_analyze_rejects_invalid_url_with_422(test_settings: Settings) -> None:
    """Malformed or unsupported URLs return HTTP 422 with structured error_code."""
    with _build_client(test_settings, StubApiFetcher()) as client:
        resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://gitlab.com/user/repo"},
        )
        assert resp.status_code == 422
        assert resp.json()["error_code"] == "invalid_repository_url"


def test_analyze_handles_private_oversized_and_network_errors(test_settings: Settings) -> None:
    """Private repo (404), oversized repo (413), and network failures (502) map cleanly."""
    with _build_client(
        test_settings,
        StubApiFetcher(error=RepositoryNotFoundOrPrivateError("Private repository")),
    ) as client:
        resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/private-repo"},
        )
        assert resp.status_code == 404
        assert resp.json()["error_code"] == "repository_not_accessible"

    with _build_client(
        test_settings,
        StubApiFetcher(error=RepositoryLimitExceededError("Too big")),
    ) as client:
        resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/huge-repo"},
        )
        assert resp.status_code == 413
        assert resp.json()["error_code"] == "repository_limit_exceeded"

    with _build_client(
        test_settings,
        StubApiFetcher(error=RepositoryNetworkError("Network unreachable")),
    ) as client:
        resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/offline-repo"},
        )
        assert resp.status_code == 502
        assert resp.json()["error_code"] == "repository_network_error"

    with _build_client(
        test_settings,
        StubApiFetcher(error=RepositoryConflictError("Already running")),
    ) as client:
        resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/conflict-repo"},
        )
        assert resp.status_code == 409
        assert resp.json()["error_code"] == "repository_already_in_progress"


def test_unknown_repository_id_returns_404(test_settings: Settings) -> None:
    """Fetching metadata, files, or structure for an unknown repository ID returns 404."""
    with _build_client(test_settings, StubApiFetcher()) as client:
        for suffix in ("", "/files", "/structure"):
            resp = client.get(f"/api/repositories/nonexistent-id{suffix}")
            assert resp.status_code == 404
            assert resp.json()["error_code"] == "repository_not_found"


def test_oversized_request_body_returns_413(test_settings: Settings) -> None:
    """Requests exceeding max_request_body_bytes are rejected before parsing."""
    small_limit_settings = Settings(
        environment="test",
        data_dir=test_settings.data_dir,
        max_request_body_bytes=64,
    )
    with _build_client(small_limit_settings, StubApiFetcher()) as client:
        resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/" + ("a" * 100)},
        )
        assert resp.status_code == 413
        assert resp.json()["error_code"] == "request_too_large"
