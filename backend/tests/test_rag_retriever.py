"""Phase 3 tests for FaissRagRetriever isolation, metadata preservation, and M4 errors."""

import hashlib
import math
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.exceptions import (
    IndexCorruptError,
    IndexStaleError,
    RagRetrievalError,
)
from app.models.embeddings import CodeChunk, IndexGeneration
from app.rag.retriever import FaissRagRetriever


class _StubIndexingService:
    """Lightweight stub SemanticIndexingService for cross-platform retriever unit tests."""

    def __init__(self, generation: IndexGeneration, results: list[tuple[CodeChunk, float]]) -> None:
        self.generation = generation
        self.results = results
        self.calls: list[dict[str, object]] = []

    def search_repository(
        self,
        _db,
        repository_id: str,
        *,
        query: str,
        top_k: int = 10,
        file_path_prefix: str | None = None,
        language: str | None = None,
        symbol_type: str | None = None,
    ):
        self.calls.append(
            {
                "repository_id": repository_id,
                "query": query,
                "top_k": top_k,
                "file_path_prefix": file_path_prefix,
                "language": language,
                "symbol_type": symbol_type,
            }
        )
        return self.generation, self.results


def _make_gen(repo_id: str = "repo-1", gen_id: str = "gen-1") -> IndexGeneration:
    return IndexGeneration(
        id=gen_id,
        repository_id=repo_id,
        parse_run_id="parse-1",
        repo_fingerprint="fp-1",
        status="active",
        is_active=True,
        embedding_model="sentence-transformers/all-MiniLM-L6-v2",
        embedding_dimension=384,
        chunk_count=2,
        vector_count=2,
        index_dir="data/indexes/repo-1/generations/gen-1",
        index_sha256="a" * 64,
    )


def _make_chunk(
    *,
    repo_id: str = "repo-1",
    gen_id: str = "gen-1",
    vector_id: int = 0,
    file_path: str = "src/auth.py",
    content: str = "def verify_jwt():\n    return True\n",
) -> CodeChunk:
    return CodeChunk(
        repository_id=repo_id,
        generation_id=gen_id,
        vector_id=vector_id,
        file_path=file_path,
        language="Python",
        symbol_name="verify_jwt",
        symbol_type="function",
        start_line=1,
        end_line=2,
        content=content,
        content_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
    )


def test_retriever_forwards_filters_respects_bounds_and_rejects_isolation_leaks(
    tmp_path: Path,
) -> None:
    """Preserves generation/vector metadata, filters, thresholds, and repo isolation."""
    settings = Settings(environment="test", data_dir=tmp_path / "data", rag_min_score=0.30)
    gen = _make_gen("repo-1", "gen-1")
    high_chunk = _make_chunk(repo_id="repo-1", gen_id="gen-1", vector_id=2)
    low_chunk = _make_chunk(
        repo_id="repo-1",
        gen_id="gen-1",
        vector_id=5,
        file_path="src/other.py",
        content="x = 1\n",
    )

    stub = _StubIndexingService(gen, [(high_chunk, 0.88), (low_chunk, 0.12)])
    retriever = FaissRagRetriever(indexing_service=stub, settings=settings)  # type: ignore[arg-type]

    result = retriever.retrieve(
        None,  # type: ignore[arg-type]
        "repo-1",
        query="  where is JWT verified? ",
        top_k=50,  # bounded down to max 20
        file_path_prefix="src/",
        language="Python",
        symbol_type="function",
    )

    assert stub.calls[0]["top_k"] == 20
    assert stub.calls[0]["file_path_prefix"] == "src/"
    assert stub.calls[0]["language"] == "Python"
    assert stub.calls[0]["symbol_type"] == "function"
    assert result.generation_id == "gen-1"
    assert result.parse_run_id == "parse-1"
    assert len(result.raw_hits) == 2
    assert len(result.hits) == 1
    assert result.hits[0][0].vector_id == 2
    assert len(result.context.evidence_blocks) == 1
    assert result.context.filtered_low_score_count == 1

    # Blank query rejected
    with pytest.raises(RagRetrievalError):
        retriever.retrieve(None, "repo-1", query="   ")  # type: ignore[arg-type]

    # Foreign chunk rejected even if returned by buggy backend
    foreign_stub = _StubIndexingService(
        gen,
        [(_make_chunk(repo_id="repo-other", gen_id="gen-1"), 0.9)],
    )
    foreign_ret = FaissRagRetriever(indexing_service=foreign_stub, settings=settings)  # type: ignore[arg-type]
    with pytest.raises(RagRetrievalError, match="isolation"):
        foreign_ret.retrieve(None, "repo-1", query="jwt")  # type: ignore[arg-type]

    # Mismatched generation chunk rejected
    wrong_gen_stub = _StubIndexingService(
        gen,
        [(_make_chunk(repo_id="repo-1", gen_id="gen-old"), 0.9)],
    )
    wrong_gen_ret = FaissRagRetriever(indexing_service=wrong_gen_stub, settings=settings)  # type: ignore[arg-type]
    with pytest.raises(RagRetrievalError, match="isolation"):
        wrong_gen_ret.retrieve(None, "repo-1", query="jwt")  # type: ignore[arg-type]


def test_faiss_retriever_integration_and_stale_corrupt_propagation(tmp_path: Path) -> None:
    """Integrates with M4 FAISS indexing and propagates stale/corrupt index errors."""
    pytest.importorskip("faiss")

    from app.database.session import create_db_engine, create_session_factory, init_db
    from app.services.github_client import RemoteRepoMetadata
    from app.services.indexing_service import SemanticIndexingService
    from app.services.ingestion_service import RepositoryIngestionService
    from app.services.parsing_service import CodeParsingService
    from app.services.url_validator import ParsedGitHubRepo

    class _KeywordEmbedder:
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

    class _StaticFetcher:
        def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
            return RemoteRepoMetadata(
                owner=parsed.owner,
                name=parsed.name,
                default_branch="main",
                description="Retriever test",
                size_kb=10,
                is_private=False,
            )

        def clone_repository(self, _url: str, target_dir: Path, *, branch=None) -> None:
            (target_dir / "src").mkdir(parents=True, exist_ok=True)
            (target_dir / "src" / "auth.py").write_text(
                "def validate_bearer_jwt(token: str) -> bool:\n"
                "    return token.startswith('jwt_')\n",
                encoding="utf-8",
            )
            (target_dir / "src" / "math_ops.py").write_text(
                "def add_numbers(a: int, b: int) -> int:\n    return a + b\n",
                encoding="utf-8",
            )

    settings = Settings(environment="test", data_dir=tmp_path / "data", rag_min_score=0.05)
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    indexing_svc = SemanticIndexingService(settings=settings, embedder=_KeywordEmbedder())
    retriever = FaissRagRetriever(indexing_service=indexing_svc, settings=settings)

    with sf() as db:
        repo = RepositoryIngestionService(
            settings=settings,
            fetcher=_StaticFetcher(),
        ).ingest_repository(db, "https://github.com/octocat/rag-retriever-demo")
        parse_run, _ = CodeParsingService(settings=settings).parse_repository(db, repo.id)
        gen = indexing_svc.index_repository(db, repo.id)

        retrieved = retriever.retrieve(
            db,
            repo.id,
            query="validate_bearer_jwt token",
            top_k=3,
            file_path_prefix="src/auth.py",
        )
        assert retrieved.repository_id == repo.id
        assert retrieved.generation_id == gen.id
        assert retrieved.parse_run_id == parse_run.id
        assert len(retrieved.hits) == 1
        blk = retrieved.context.evidence_blocks[0]
        assert blk.file_path == "src/auth.py"
        assert blk.symbol_name == "validate_bearer_jwt"
        assert (blk.start_line, blk.end_line) == (1, 2)

        # Force reparse invalidates active generation -> IndexStaleError propagates
        CodeParsingService(settings=settings).parse_repository(db, repo.id, force_reparse=True)
        with pytest.raises(IndexStaleError):
            retriever.retrieve(db, repo.id, query="validate_bearer_jwt")

        # Rebuild index, then corrupt manifest -> IndexCorruptError propagates
        rebuilt_gen = indexing_svc.index_repository(db, repo.id, force_rebuild=False)
        Path(rebuilt_gen.index_dir, "manifest.json").write_text("{corrupt", encoding="utf-8")
        with pytest.raises(IndexCorruptError):
            retriever.retrieve(db, repo.id, query="validate_bearer_jwt")

    engine.dispose()
