"""Phase 4 integration tests for Milestone 5 repository QA endpoints and safeguards."""

import hashlib
import math
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.models.embeddings import CodeChunk, IndexGeneration
from app.rag.context_builder import build_rag_context
from app.rag.llm_provider import OllamaLlmProvider
from app.rag.retriever import RagRetrievalResult
from app.services.github_client import RemoteRepoMetadata
from app.services.ingestion_service import RepositoryIngestionService
from app.services.url_validator import ParsedGitHubRepo


class _StubRepoFetcher:
    def __init__(self, files: dict[str, str] | None = None) -> None:
        self.files = (
            files
            if files is not None
            else {
                "src/auth.py": (
                    "def verify_jwt(token: str) -> bool:\n"
                    '    """Validate JWT prefix and signature length."""\n'
                    "    return token.startswith('jwt_') and len(token) > 10\n"
                ),
                "src/billing.py": (
                    "def compute_invoice_total(amount: float, tax: float) -> float:\n"
                    "    return amount + tax\n"
                ),
            }
        )

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch="main",
            description="QA test repository",
            size_kb=20,
            is_private=False,
        )

    def clone_repository(self, _url: str, target_dir: Path, *, branch: str | None = None) -> None:
        target_dir.mkdir(parents=True, exist_ok=True)
        for rel_path, content in self.files.items():
            full = target_dir / rel_path
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")


class _StubApiRetriever:
    """Deterministic cross-platform retriever returning synthetic CodeChunks per repo."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.queries: list[str] = []

    def retrieve(
        self,
        db,
        repository_id: str,
        *,
        query: str,
        top_k: int | None = None,
        file_path_prefix: str | None = None,
        language: str | None = None,
        symbol_type: str | None = None,
    ) -> RagRetrievalResult:
        self.queries.append(query)
        gen_id = f"gen-{repository_id}"
        if db is not None and db.get(IndexGeneration, gen_id) is None:
            db.add(
                IndexGeneration(
                    id=gen_id,
                    repository_id=repository_id,
                    parse_run_id="parse-1",
                    repo_fingerprint="fp-1",
                    status="active",
                    is_active=True,
                    embedding_model="sentence-transformers/all-MiniLM-L6-v2",
                    embedding_dimension=384,
                    chunk_count=1,
                    vector_count=1,
                    index_dir=f"data/indexes/{repository_id}/generations/{gen_id}",
                    index_sha256="a" * 64,
                )
            )
            db.flush()

        snippet = (
            "def verify_jwt(token: str) -> bool:\n"
            "    return token.startswith('jwt_') and len(token) > 10\n"
        )
        chunk = CodeChunk(
            repository_id=repository_id,
            generation_id=gen_id,
            vector_id=0,
            file_path="src/auth.py",
            language="Python",
            symbol_name="verify_jwt",
            symbol_type="function",
            start_line=1,
            end_line=2,
            content=snippet,
            content_sha256=hashlib.sha256(snippet.encode("utf-8")).hexdigest(),
        )
        raw = ((chunk, 0.91),) if "unrelated_zero_hit" not in query else ()
        ctx = build_rag_context(
            raw,
            settings=self.settings,
            expected_repository_id=repository_id,
            expected_generation_id=gen_id,
        )
        return RagRetrievalResult(
            repository_id=repository_id,
            generation_id=gen_id,
            parse_run_id="parse-1",
            raw_hits=raw,
            hits=raw,
            context=ctx,
        )


def test_qa_api_sessions_ollama_fallback_pagination_and_isolation(
    test_settings: Settings,
) -> None:
    """Verifies /qa, /qa/sessions, fallback, pagination, validation, and zero startup net/ML."""
    ollama_calls: list[str] = []

    def ollama_handler(request: httpx.Request) -> httpx.Response:
        ollama_calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:1.5b"}]})
        return httpx.Response(
            200,
            json={
                "model": "qwen2.5-coder:1.5b",
                "message": {
                    "role": "assistant",
                    "content": "Function `verify_jwt` checks the `'jwt_'` prefix [E1].",
                },
            },
        )

    before_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    stub_retriever = _StubApiRetriever(test_settings)
    llm_provider = OllamaLlmProvider(
        test_settings,
        transport=httpx.MockTransport(ollama_handler),
    )
    app = create_app(
        settings=test_settings,
        ingestion_service=RepositoryIngestionService(
            settings=test_settings,
            fetcher=_StubRepoFetcher(),
        ),
        code_retriever=stub_retriever,
        llm_provider=llm_provider,
    )
    assert ollama_calls == []  # Zero network calls during create_app()
    assert {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules} == before_ml

    with TestClient(app) as client:
        r_a = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/qa-repo-a"},
        ).json()["id"]
        r_b = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/qa-repo-b"},
        ).json()["id"]

        # 1. Mocked Ollama answer creates session and persists verified citation
        qa1 = client.post(
            f"/api/repositories/{r_a}/qa",
            json={"question": "How is JWT token checked?"},
        )
        assert qa1.status_code == 200
        d1 = qa1.json()
        assert d1["answer_mode"] == "ollama"
        assert d1["used_llm"] is True
        assert d1["citations"][0]["file_path"] == "src/auth.py"
        assert d1["citations"][0]["start_line"] == 1
        session_id = d1["session_id"]

        # 2. use_llm=False triggers deterministic extractive mode with ZERO Ollama HTTP calls
        calls_before = len(ollama_calls)
        qa2 = client.post(
            f"/api/repositories/{r_a}/qa",
            json={
                "question": "Does it enforce length?",
                "session_id": session_id,
                "use_llm": False,
            },
        )
        assert qa2.status_code == 200
        assert qa2.json()["answer_mode"] == "extractive"
        assert qa2.json()["used_llm"] is False
        assert qa2.json()["fallback_reason"] == "llm_disabled_by_request"
        assert len(ollama_calls) == calls_before

        # 3. Session reuse across repositories returns 404 qa_session_not_found
        cross_repo = client.post(
            f"/api/repositories/{r_b}/qa",
            json={"question": "Does it enforce length?", "session_id": session_id},
        )
        assert cross_repo.status_code == 404
        assert cross_repo.json()["error_code"] == "qa_session_not_found"

        # 4. Paginated session list and session detail endpoints
        sess_list = client.get(f"/api/repositories/{r_a}/qa/sessions?limit=10&offset=0")
        assert sess_list.status_code == 200
        assert sess_list.json()["total"] == 1
        assert sess_list.json()["sessions"][0]["message_count"] == 4

        sess_detail = client.get(
            f"/api/repositories/{r_a}/qa/sessions/{session_id}?limit=2&offset=2"
        )
        assert sess_detail.status_code == 200
        detail_data = sess_detail.json()
        assert detail_data["total_messages"] == 4
        assert [m["turn_index"] for m in detail_data["messages"]] == [2, 3]

        # Cross-repo GET session detail also returns 404
        assert client.get(f"/api/repositories/{r_b}/qa/sessions/{session_id}").status_code == 404

        # Validation errors (422) for blank / overlong question and invalid pagination
        assert (
            client.post(f"/api/repositories/{r_a}/qa", json={"question": "   "}).status_code
            == 422
        )
        assert (
            client.post(
                f"/api/repositories/{r_a}/qa",
                json={"question": "x" * 1005},
            ).status_code
            == 422
        )
        assert client.get(f"/api/repositories/{r_a}/qa/sessions?limit=500").status_code == 422

        # Insufficient evidence response
        insuff = client.post(
            f"/api/repositories/{r_a}/qa",
            json={"question": "unrelated_zero_hit query"},
        )
        assert insuff.status_code == 200
        assert insuff.json()["answer_mode"] == "insufficient_evidence"
        assert insuff.json()["insufficient_evidence"] is True
        assert insuff.json()["citations"] == []


def test_qa_api_live_faiss_stale_corrupt_and_unavailable_fallback_e2e(
    test_settings: Settings,
) -> None:
    """Full FAISS E2E: unindexed->parse->index->QA->Ollama fallback->stale->corrupt."""
    pytest.importorskip("faiss")

    class _ApiFakeEmbedder:
        model_name = "fake/all-MiniLM-L6-v2"
        dimension = 384

        def embed_texts(self, texts, *, batch_size=None):
            vecs = []
            for text in texts:
                vec = [0.0] * self.dimension
                for raw_tok in text.lower().replace("(", " ").replace(":", " ").split():
                    tok = raw_tok.strip(".,'\"[]{}")
                    if tok:
                        idx = sum(ord(ch) * (i + 1) for i, ch in enumerate(tok)) % self.dimension
                        vec[idx] += 1.0
                norm = math.sqrt(sum(v * v for v in vec)) or 1.0
                vecs.append([v / norm for v in vec])
            return vecs

    def down_ollama(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused at http://127.0.0.1:11434")

    app = create_app(
        settings=test_settings,
        ingestion_service=RepositoryIngestionService(
            settings=test_settings,
            fetcher=_StubRepoFetcher(),
        ),
        embedding_provider=_ApiFakeEmbedder(),
        llm_provider=OllamaLlmProvider(
            test_settings,
            transport=httpx.MockTransport(down_ollama),
        ),
    )

    with TestClient(app) as client:
        repo_id = client.post(
            "/api/repositories/analyze",
            json={"url": "https://github.com/octocat/qa-faiss-e2e"},
        ).json()["id"]

        # Unindexed repository -> 409 repository_not_indexed
        unidx = client.post(f"/api/repositories/{repo_id}/qa", json={"question": "verify_jwt?"})
        assert unidx.status_code == 409
        assert unidx.json()["error_code"] == "repository_not_indexed"

        assert client.post(f"/api/repositories/{repo_id}/parse").status_code == 200
        idx = client.post(f"/api/repositories/{repo_id}/index")
        assert idx.status_code == 200
        gen_id = idx.json()["generation_id"]

        # Unsafe file_path_prefix traversal -> 400
        unsafe = client.post(
            f"/api/repositories/{repo_id}/qa",
            json={"question": "verify_jwt", "file_path_prefix": "../secrets"},
        )
        assert unsafe.status_code == 400
        assert unsafe.json()["error_code"] == "repository_security_violation"

        # Unavailable Ollama falls back seamlessly to grounded extractive answer
        qa_resp = client.post(
            f"/api/repositories/{repo_id}/qa",
            json={"question": "How does verify_jwt validate bearer tokens?"},
        )
        assert qa_resp.status_code == 200
        data = qa_resp.json()
        assert data["answer_mode"] == "extractive"
        assert data["fallback_reason"] == "ollama_unavailable"
        assert data["citations"][0]["file_path"] == "src/auth.py"
        assert "11434" not in (data["fallback_reason"] or "")

        # Reparse makes active index stale -> /qa returns 409 index_stale
        assert (
            client.post(
                f"/api/repositories/{repo_id}/parse",
                json={"force_reparse": True},
            ).status_code
            == 200
        )
        stale_qa = client.post(
            f"/api/repositories/{repo_id}/qa",
            json={"question": "verify_jwt"},
        )
        assert stale_qa.status_code == 409
        assert stale_qa.json()["error_code"] == "index_stale"

        # Re-index then corrupt manifest.json -> /qa returns 409 index_corrupt
        re_idx = client.post(f"/api/repositories/{repo_id}/index").json()
        assert re_idx["generation_id"] != gen_id
        manifest = (
            test_settings.indexes_dir
            / repo_id
            / "generations"
            / re_idx["generation_id"]
            / "manifest.json"
        )
        manifest.write_text("{corrupt", encoding="utf-8")
        corrupt_qa = client.post(
            f"/api/repositories/{repo_id}/qa",
            json={"question": "verify_jwt"},
        )
        assert corrupt_qa.status_code == 409
        assert corrupt_qa.json()["error_code"] == "index_corrupt"
