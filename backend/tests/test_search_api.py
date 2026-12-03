"""Integration tests for Milestone 4 indexing and semantic search API endpoints."""

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("faiss")

from app.core.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.github_client import RemoteRepoMetadata  # noqa: E402
from app.services.ingestion_service import RepositoryIngestionService  # noqa: E402
from app.services.url_validator import ParsedGitHubRepo  # noqa: E402


class ApiFakeEmbedder:
    """Deterministic 384-dim embedder for API integration tests without model downloads."""

    model_name = "fake/all-MiniLM-L6-v2"
    dimension = 384

    def embed_texts(self, texts, *, batch_size=None):
        vectors = []
        for text in texts:
            vec = [0.0] * self.dimension
            for raw_tok in text.lower().replace("(", " ").replace(":", " ").split():
                tok = raw_tok.strip(".,'\"[]{}")
                if not tok:
                    continue
                idx = sum(ord(ch) * (pos + 1) for pos, ch in enumerate(tok)) % self.dimension
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class StubSearchApiFetcher:
    """Offline stub fetcher populating a multi-language repository."""

    def __init__(self, files: dict[str, str] | None = None) -> None:
        self.files = (
            files
            if files is not None
            else {
                "src/auth.py": (
                    "def authenticate_jwt(token: str) -> bool:\n"
                    '    """Validate bearer JWT authentication token."""\n'
                    "    return token.startswith('jwt_')\n"
                ),
                "src/billing.py": (
                    "class InvoiceCalculator:\n"
                    "    def compute_tax(self, subtotal: float) -> float:\n"
                    "        return subtotal * 0.18\n"
                ),
                "web/client.ts": (
                    "export function authenticateFrontend(token: string): boolean {\n"
                    "  return token.length > 0;\n"
                    "}\n"
                ),
                ".env": "JWT_SECRET=super_secret_must_never_index\n",
            }
        )

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="Sample semantic search repo",
            size_kb=30,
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


def test_index_status_and_filtered_semantic_search_api(test_settings: Settings) -> None:
    """Full API workflow: parse -> index -> status -> filtered search -> stale re-parse."""
    ingest_service = RepositoryIngestionService(
        settings=test_settings,
        fetcher=StubSearchApiFetcher(),
    )
    app = create_app(
        settings=test_settings,
        ingestion_service=ingest_service,
        embedding_provider=ApiFakeEmbedder(),
    )

    with TestClient(app) as client:
        analyze_resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/search-demo"},
        )
        assert analyze_resp.status_code == 201
        repo_id = analyze_resp.json()["id"]

        # Unparsed Python repo returns 409 on POST /index and 409 on POST /search
        assert client.post(f"/api/repositories/{repo_id}/index").status_code == 409
        assert (
            client.post(
                f"/api/repositories/{repo_id}/search",
                json={"query": "authenticate"},
            ).status_code
            == 409
        )

        # Parse first (M3), check status is not_indexed, then index
        assert client.post(f"/api/repositories/{repo_id}/parse").status_code == 200
        status_pre = client.get(f"/api/repositories/{repo_id}/index/status")
        assert status_pre.status_code == 200
        assert status_pre.json()["status"] == "not_indexed"

        index_resp = client.post(f"/api/repositories/{repo_id}/index")
        assert index_resp.status_code == 200
        idx_data = index_resp.json()
        assert idx_data["status"] == "active"
        assert idx_data["embedding_dimension"] == 384
        assert idx_data["chunk_count"] >= 3
        assert idx_data["parse_run_id"] is not None

        status_post = client.get(f"/api/repositories/{repo_id}/index/status")
        assert status_post.status_code == 200
        assert status_post.json()["status"] == "completed"
        assert status_post.json()["is_stale"] is False

        # Unfiltered semantic search ranks src/auth.py authenticate_jwt first
        search_resp = client.post(
            f"/api/repositories/{repo_id}/search",
            json={"query": "authenticate_jwt bearer token", "top_k": 5},
        )
        assert search_resp.status_code == 200
        search_data = search_resp.json()
        assert search_data["total_results"] >= 1
        top_hit = search_data["results"][0]
        assert top_hit["file_path"] == "src/auth.py"
        assert top_hit["symbol_name"] == "authenticate_jwt"
        assert top_hit["start_line"] == 1
        assert top_hit["end_line"] == 3
        assert all(item["file_path"] != ".env" for item in search_data["results"])

        # Filtered search: file_path_prefix + language + symbol_type
        ts_filtered = client.post(
            f"/api/repositories/{repo_id}/search",
            json={
                "query": "authenticate",
                "top_k": 5,
                "file_path_prefix": "web/",
                "language": "TypeScript",
                "symbol_type": "file_window",
            },
        )
        assert ts_filtered.status_code == 200
        assert ts_filtered.json()["total_results"] == 1
        assert ts_filtered.json()["results"][0]["file_path"] == "web/client.ts"

        py_method_filtered = client.post(
            f"/api/repositories/{repo_id}/search",
            json={
                "query": "compute tax invoice",
                "top_k": 5,
                "language": "Python",
                "symbol_type": "method",
            },
        )
        assert py_method_filtered.status_code == 200
        assert py_method_filtered.json()["total_results"] == 1
        assert (
            py_method_filtered.json()["results"][0]["symbol_name"]
            == "InvoiceCalculator.compute_tax"
        )

        # Invalid filter (path traversal) -> 400; invalid top_k/blank query -> 422
        assert (
            client.post(
                f"/api/repositories/{repo_id}/search",
                json={"query": "auth", "file_path_prefix": "../secrets"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/repositories/{repo_id}/search",
                json={"query": "   ", "top_k": 5},
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"/api/repositories/{repo_id}/search",
                json={"query": "auth", "top_k": 100},
            ).status_code
            == 422
        )

        # Force reparse makes active index stale -> /search returns 409 index_stale
        assert (
            client.post(
                f"/api/repositories/{repo_id}/parse",
                json={"force_reparse": True},
            ).status_code
            == 200
        )
        stale_search = client.post(
            f"/api/repositories/{repo_id}/search",
            json={"query": "auth"},
        )
        assert stale_search.status_code == 409
        assert stale_search.json()["error_code"] == "index_stale"


def test_search_and_index_endpoints_404_and_empty_repo(test_settings: Settings) -> None:
    """Unknown repo IDs return 404; empty repo indexes and searches cleanly with 0 hits."""
    ingest_service = RepositoryIngestionService(
        settings=test_settings,
        fetcher=StubSearchApiFetcher(files={}),
    )
    app = create_app(
        settings=test_settings,
        ingestion_service=ingest_service,
        embedding_provider=ApiFakeEmbedder(),
    )
    with TestClient(app) as client:
        assert client.post("/api/repositories/missing/index").status_code == 404
        assert client.get("/api/repositories/missing/index/status").status_code == 404
        assert (
            client.post("/api/repositories/missing/search", json={"query": "test"}).status_code
            == 404
        )

        repo_id = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/empty-search"},
        ).json()["id"]

        idx_resp = client.post(f"/api/repositories/{repo_id}/index")
        assert idx_resp.status_code == 200
        assert idx_resp.json()["parse_run_id"] is None
        assert idx_resp.json()["chunk_count"] == 0

        search_resp = client.post(
            f"/api/repositories/{repo_id}/search",
            json={"query": "anything"},
        )
        assert search_resp.status_code == 200
        assert search_resp.json()["results"] == []


def test_corrupt_manifest_status_escaped_like_filters_and_force_refresh_invalidation(
    test_settings: Settings,
) -> None:
    """Detects corrupt manifests via status/search, escapes SQL LIKE chars, and clears cache."""
    files = {
        "src/auth.py": "def verify_token(token: str) -> bool:\n    return bool(token)\n",
        "src_extra/other.py": "def verify_token_extra(token: str) -> bool:\n    return True\n",
        "src%/pct.py": "def verify_token_pct(token: str) -> bool:\n    return True\n",
    }
    ingest_service = RepositoryIngestionService(
        settings=test_settings,
        fetcher=StubSearchApiFetcher(files=files),
    )
    app = create_app(
        settings=test_settings,
        ingestion_service=ingest_service,
        embedding_provider=ApiFakeEmbedder(),
    )

    with TestClient(app) as client:
        repo_id = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/hardening-demo"},
        ).json()["id"]
        assert client.post(f"/api/repositories/{repo_id}/parse").status_code == 200
        idx_data = client.post(f"/api/repositories/{repo_id}/index").json()
        gen_id = idx_data["generation_id"]

        # Warm FAISS cache via search
        warm_resp = client.post(
            f"/api/repositories/{repo_id}/search",
            json={"query": "verify_token", "top_k": 5},
        )
        assert warm_resp.status_code == 200
        assert warm_resp.json()["total_results"] == 3
        assert len(app.state.vector_store._index_cache) == 1

        # Escaped SQL LIKE prefix matching: '_' and '%' must match literally, not as wildcards
        underscore_resp = client.post(
            f"/api/repositories/{repo_id}/search",
            json={"query": "verify_token", "file_path_prefix": "src_"},
        )
        assert underscore_resp.status_code == 200
        assert [r["file_path"] for r in underscore_resp.json()["results"]] == [
            "src_extra/other.py"
        ]

        percent_resp = client.post(
            f"/api/repositories/{repo_id}/search",
            json={"query": "verify_token", "file_path_prefix": "src%"},
        )
        assert percent_resp.status_code == 200
        assert [r["file_path"] for r in percent_resp.json()["results"]] == ["src%/pct.py"]

        # Corrupt manifest.json while FAISS index IS in cache -> status='corrupt', search=409
        manifest_path = (
            test_settings.indexes_dir / repo_id / "generations" / gen_id / "manifest.json"
        )
        original_manifest = manifest_path.read_text(encoding="utf-8")
        manifest_path.write_text("{corrupt-json", encoding="utf-8")

        corrupt_status = client.get(f"/api/repositories/{repo_id}/index/status")
        assert corrupt_status.status_code == 200
        assert corrupt_status.json()["status"] == "corrupt"

        corrupt_search = client.post(
            f"/api/repositories/{repo_id}/search",
            json={"query": "verify_token"},
        )
        assert corrupt_search.status_code == 409
        assert corrupt_search.json()["error_code"] == "index_corrupt"
        assert len(app.state.vector_store._index_cache) == 0

        # Restore valid manifest & re-warm cache, then test force_refresh cache eviction
        manifest_path.write_text(original_manifest, encoding="utf-8")
        assert json.loads(original_manifest)["generation_id"] == gen_id
        assert (
            client.post(
                f"/api/repositories/{repo_id}/search",
                json={"query": "verify_token"},
            ).status_code
            == 200
        )
        assert len(app.state.vector_store._index_cache) == 1

        refresh_resp = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/hardening-demo", "force_refresh": True},
        )
        assert refresh_resp.status_code == 201
        assert refresh_resp.json()["id"] != repo_id
        assert len(app.state.vector_store._index_cache) == 0
        assert not (test_settings.indexes_dir / repo_id).exists()
