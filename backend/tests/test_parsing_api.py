"""Integration tests for Milestone 3 parsing, symbols, imports, and dependency endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.github_client import RemoteRepoMetadata
from app.services.ingestion_service import RepositoryIngestionService
from app.services.url_validator import ParsedGitHubRepo


class StubParseApiFetcher:
    """Stub fetcher creating a realistic Python + multi-file project for API testing."""

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="Sample Python API repo",
            size_kb=50,
            is_private=False,
        )

    def clone_repository(
        self,
        clone_url: str,
        target_dir: Path,
        *,
        branch: str | None = None,
    ) -> None:
        files = {
            "pyproject.toml": '[project]\nname = "demo"\ndependencies = ["fastapi>=0.115"]\n',
            "src/demo/__init__.py": "",
            "src/demo/a.py": (
                "from fastapi import FastAPI\n"
                "from . import b\n"
                "import unknown_lib\n\n"
                "APP_TITLE = 'Demo'\n\n"
                "class Controller:\n"
                "    async def handle(self, item_id: int) -> dict[str, int]:\n"
                "        return {'id': item_id}\n"
            ),
            "src/demo/b.py": (
                "from demo import a\n"
                "import json\n\n"
                "def helper() -> str:\n"
                "    return 'ok'\n"
            ),
            "src/demo/syntax_bad.py": "def broken_syntax(:\n    return 1\n",
            "README.md": "# Demo\n",
        }
        target_dir.mkdir(parents=True, exist_ok=True)
        for rel_path, content in files.items():
            full = target_dir / rel_path
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")


def test_parse_symbols_imports_and_dependencies_endpoints(test_settings: Settings) -> None:
    """End-to-end M3 API workflow: reject GET before parse (409), POST /parse, then query."""
    ingest_service = RepositoryIngestionService(
        settings=test_settings,
        fetcher=StubParseApiFetcher(),
    )
    app = create_app(settings=test_settings, ingestion_service=ingest_service)

    with TestClient(app) as client:
        analyze_resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/python-demo"},
        )
        assert analyze_resp.status_code == 201
        repo_id = analyze_resp.json()["id"]

        # GET endpoints must NOT trigger lazy parsing by default
        for endpoint in ("/symbols", "/imports", "/dependencies"):
            pre_resp = client.get(f"/api/repositories/{repo_id}{endpoint}")
            assert pre_resp.status_code == 409
            assert pre_resp.json()["error_code"] == "repository_not_parsed"

        # Trigger explicit parsing
        parse_resp = client.post(f"/api/repositories/{repo_id}/parse")
        assert parse_resp.status_code == 200
        parse_data = parse_resp.json()
        assert parse_data["status"] == "completed"
        assert parse_data["parsed_files_count"] == 3
        assert parse_data["failed_files_count"] == 1
        assert parse_data["unsupported_files_count"] == 2  # pyproject.toml, README.md
        assert parse_data["circular_cycles_count"] == 1

        # Duplicate POST /parse is idempotent
        dup_resp = client.post(
            f"/api/repositories/{repo_id}/parse",
            json={"force_reparse": False},
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["parse_run_id"] == parse_data["parse_run_id"]

        # Query symbols with filters
        sym_resp = client.get(
            f"/api/repositories/{repo_id}/symbols",
            params={"file_path": "src/demo/a.py", "kind": "async_method"},
        )
        assert sym_resp.status_code == 200
        sym_payload = sym_resp.json()
        assert sym_payload["total"] == 1
        handle_sym = sym_payload["symbols"][0]
        assert handle_sym["qualified_name"] == "Controller.handle"
        assert handle_sym["start_line"] == 8
        assert handle_sym["end_line"] == 9
        assert handle_sym["return_annotation"] == "dict[str, int]"

        # Query imports with category filter
        ext_resp = client.get(
            f"/api/repositories/{repo_id}/imports",
            params={"category": "external"},
        )
        assert ext_resp.status_code == 200
        assert [i["target_module"] for i in ext_resp.json()["imports"]] == ["fastapi"]

        unres_resp = client.get(
            f"/api/repositories/{repo_id}/imports",
            params={"resolution_status": "unresolved"},
        )
        assert unres_resp.status_code == 200
        assert [i["target_module"] for i in unres_resp.json()["imports"]] == ["unknown_lib"]

        # Query dependencies graph + cycles
        dep_resp = client.get(f"/api/repositories/{repo_id}/dependencies")
        assert dep_resp.status_code == 200
        dep_data = dep_resp.json()
        assert dep_data["external_packages"] == ["fastapi"]
        assert dep_data["stdlib_modules"] == ["json"]
        assert dep_data["unresolved_imports"] == ["unknown_lib"]
        assert dep_data["total_internal_edges"] == 2
        assert ["src/demo/a.py", "src/demo/b.py", "src/demo/a.py"] in dep_data["circular_cycles"]

        # Bounded dependency pagination and invalid filter/pagination guards
        bounded_resp = client.get(
            f"/api/repositories/{repo_id}/dependencies",
            params={"limit": 1, "offset": 0},
        )
        assert bounded_resp.status_code == 200
        bounded_data = bounded_resp.json()
        assert bounded_data["total_internal_edges"] == 2
        assert len(bounded_data["file_edges"]) == 1
        assert bounded_data["edges_truncated"] is True

        assert (
            client.get(
                f"/api/repositories/{repo_id}/symbols",
                params={"file_path": "../secret.py"},
            ).status_code
            == 400
        )
        assert (
            client.get(
                f"/api/repositories/{repo_id}/symbols",
                params={"limit": 0},
            ).status_code
            == 422
        )
        assert (
            client.get(
                f"/api/repositories/{repo_id}/dependencies",
                params={"limit": 1001},
            ).status_code
            == 422
        )

        # Force reparse creates a fresh parse_run_id cleanly
        reparse_resp = client.post(
            f"/api/repositories/{repo_id}/parse",
            json={"force_reparse": True},
        )
        assert reparse_resp.status_code == 200
        assert reparse_resp.json()["parse_run_id"] != parse_data["parse_run_id"]


def test_parse_empty_repository_succeeds_cleanly(test_settings: Settings) -> None:
    """Empty repository (0 scanned files) parses cleanly with zero symbols/edges."""
    class EmptyFetcher(StubParseApiFetcher):
        def clone_repository(
            self,
            clone_url: str,
            target_dir: Path,
            *,
            branch: str | None = None,
        ) -> None:
            target_dir.mkdir(parents=True, exist_ok=True)

    ingest_service = RepositoryIngestionService(settings=test_settings, fetcher=EmptyFetcher())
    app = create_app(settings=test_settings, ingestion_service=ingest_service)
    with TestClient(app) as client:
        analyze_resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/empty-repo"},
        )
        assert analyze_resp.status_code == 201
        repo_id = analyze_resp.json()["id"]

        parse_resp = client.post(f"/api/repositories/{repo_id}/parse")
        assert parse_resp.status_code == 200
        payload = parse_resp.json()
        assert payload["parsed_files_count"] == 0
        assert payload["total_symbols"] == 0
        assert payload["total_dependencies"] == 0

        dep_resp = client.get(f"/api/repositories/{repo_id}/dependencies")
        assert dep_resp.status_code == 200
        assert dep_resp.json()["file_edges"] == []
        assert dep_resp.json()["circular_cycles"] == []


def test_parse_endpoints_return_404_for_unknown_repository(test_settings: Settings) -> None:
    """Unknown repository IDs return 404 across all M3 parsing endpoints."""
    app = create_app(settings=test_settings)
    with TestClient(app) as client:
        assert client.post("/api/repositories/missing/parse").status_code == 404
        assert client.get("/api/repositories/missing/parse/status").status_code == 404
        assert client.get("/api/repositories/missing/symbols").status_code == 404
        assert client.get("/api/repositories/missing/imports").status_code == 404
        assert client.get("/api/repositories/missing/dependencies").status_code == 404


def test_parse_status_reports_not_parsed_completed_and_failed_without_mutating(
    tmp_path: Path,
) -> None:
    """GET /parse/status never triggers lazy parsing and reflects persisted parse runs."""
    from app.models.code_analysis import RepositoryParseRun

    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        auto_parse_on_read=True,
    )
    ingest_service = RepositoryIngestionService(
        settings=settings,
        fetcher=StubParseApiFetcher(),
    )
    app = create_app(settings=settings, ingestion_service=ingest_service)

    with TestClient(app) as client:
        analyze_resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/python-status-demo"},
        )
        assert analyze_resp.status_code == 201
        repo_id = analyze_resp.json()["id"]

        # Read-only status must stay not_parsed even when auto_parse_on_read=True
        pre_status = client.get(f"/api/repositories/{repo_id}/parse/status")
        assert pre_status.status_code == 200
        pre_data = pre_status.json()
        assert pre_data["status"] == "not_parsed"
        assert pre_data["parse_run_id"] is None
        assert pre_data["total_symbols"] == 0

        # Explicit POST /parse transitions status to completed
        parse_resp = client.post(f"/api/repositories/{repo_id}/parse")
        assert parse_resp.status_code == 200
        parse_data = parse_resp.json()

        completed_status = client.get(f"/api/repositories/{repo_id}/parse/status")
        assert completed_status.status_code == 200
        comp_data = completed_status.json()
        assert comp_data["status"] == "completed"
        assert comp_data["parse_run_id"] == parse_data["parse_run_id"]
        assert comp_data["parsed_files_count"] == parse_data["parsed_files_count"]
        assert comp_data["total_symbols"] == parse_data["total_symbols"]
        assert comp_data["circular_cycles_count"] == parse_data["circular_cycles_count"]
        assert comp_data["parsed_at"] is not None

        # Persisted failed parse run surfaces failed state cleanly
        with app.state.session_factory() as db:
            run = db.get(RepositoryParseRun, parse_data["parse_run_id"])
            assert run is not None
            run.status = "failed"
            run.error_message = "Synthetic parse failure"
            db.commit()

        failed_status = client.get(f"/api/repositories/{repo_id}/parse/status")
        assert failed_status.status_code == 200
        assert failed_status.json()["status"] == "failed"
        assert failed_status.json()["error_message"] == "Synthetic parse failure"
