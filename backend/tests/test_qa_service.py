"""Phase 4 unit and service tests for RepositoryQaService grounding, history, and atomicity."""

import hashlib
import logging
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.core.config import Settings
from app.core.exceptions import (
    QaSessionConflictError,
    QaSessionNotFoundError,
    RagRetrievalError,
)
from app.database.session import create_db_engine, create_session_factory, init_db
from app.models.embeddings import CodeChunk, IndexGeneration
from app.models.rag import QaMessage, QaSession
from app.models.repository import Repository
from app.rag.context_builder import BuiltRagContext, build_rag_context
from app.rag.llm_provider import LlmGenerationResult, OllamaStatus
from app.rag.retriever import RagRetrievalResult
from app.services.qa_service import RepositoryQaService


def _make_chunk(
    *,
    repo_id: str = "repo-1",
    gen_id: str = "gen-1",
    vector_id: int = 1,
    file_path: str = "src/auth.py",
    symbol_name: str | None = "verify_jwt",
    start_line: int = 10,
    end_line: int = 13,
    content: str = (
        "def verify_jwt(token: str) -> bool:\n"
        "    if not token.startswith('jwt_'):\n"
        "        return False\n"
        "    return True\n"
    ),
) -> CodeChunk:
    return CodeChunk(
        repository_id=repo_id,
        generation_id=gen_id,
        vector_id=vector_id,
        file_path=file_path,
        language="Python",
        symbol_name=symbol_name,
        symbol_type="function",
        start_line=start_line,
        end_line=end_line,
        content=content,
        content_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
    )


class _FakeRetriever:
    def __init__(self, settings: Settings, hits_by_query=None) -> None:
        self.settings = settings
        self.hits_by_query = hits_by_query
        self.recorded_queries: list[str] = []

    def retrieve(
        self,
        _db,
        repository_id: str,
        *,
        query: str,
        top_k: int | None = None,
        file_path_prefix: str | None = None,
        language: str | None = None,
        symbol_type: str | None = None,
    ) -> RagRetrievalResult:
        self.recorded_queries.append(query)
        raw_hits = (
            self.hits_by_query(query, repository_id)
            if callable(self.hits_by_query)
            else self.hits_by_query
        )
        raw_tuple = tuple(raw_hits)
        gen_id = raw_tuple[0][0].generation_id if raw_tuple else "gen-1"
        ctx = build_rag_context(
            raw_tuple,
            settings=self.settings,
            expected_repository_id=repository_id,
            expected_generation_id=gen_id,
        )
        qualified = tuple((c, s) for c, s in raw_tuple if s >= self.settings.rag_min_score)
        return RagRetrievalResult(
            repository_id=repository_id,
            generation_id=gen_id,
            parse_run_id="parse-1",
            raw_hits=raw_tuple,
            hits=qualified,
            context=ctx,
        )


class _SpyLlmProvider:
    def __init__(
        self,
        *,
        status: OllamaStatus | None = None,
        result: LlmGenerationResult | None = None,
    ) -> None:
        self.status = status or OllamaStatus(
            enabled=True,
            available=True,
            base_url="http://127.0.0.1:11434",
            model="qwen2.5-coder:1.5b",
            model_present=True,
            reason=None,
        )
        self.result = result or LlmGenerationResult(
            success=True,
            answer_text="Function `verify_jwt` checks the `'jwt_'` prefix in `src/auth.py` [E1].",
            referenced_evidence_ids=("E1",),
            model_name="qwen2.5-coder:1.5b",
        )
        self.availability_calls = 0
        self.generate_calls = 0
        self.seen_histories: list[list[dict[str, str]]] = []

    def check_availability(self) -> OllamaStatus:
        self.availability_calls += 1
        return self.status

    def generate_answer(
        self,
        *,
        question: str,
        context: BuiltRagContext,
        history_messages=(),
    ) -> LlmGenerationResult:
        self.generate_calls += 1
        self.seen_histories.append(list(history_messages))
        return self.result


def _seed_repos(settings: Settings) -> tuple[object, object]:
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    with sf() as db:
        db.add_all(
            [
                Repository(
                    id="repo-1",
                    url="https://github.com/octocat/repo-1",
                    owner="octocat",
                    name="repo-1",
                    status="completed",
                ),
                Repository(
                    id="repo-2",
                    url="https://github.com/octocat/repo-2",
                    owner="octocat",
                    name="repo-2",
                    status="completed",
                ),
            ]
        )
        db.flush()
        db.add(
            IndexGeneration(
                id="gen-1",
                repository_id="repo-1",
                parse_run_id="parse-1",
                repo_fingerprint="fp-1",
                status="active",
                is_active=True,
                embedding_model="sentence-transformers/all-MiniLM-L6-v2",
                embedding_dimension=384,
                chunk_count=1,
                vector_count=1,
                index_dir="data/indexes/repo-1/generations/gen-1",
                index_sha256="a" * 64,
            )
        )
        db.commit()
    return engine, sf


def test_qa_sessions_follow_up_history_bounds_and_isolation(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Tests new/reused sessions, follow-up contextualization, bounds, isolation, and logs."""
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        rag_min_score=0.25,
        rag_max_history_turns=2,
        rag_max_history_chars=120,
    )
    engine, sf = _seed_repos(settings)
    auth_chunk = _make_chunk()
    retriever = _FakeRetriever(settings, [(auth_chunk, 0.89)])
    llm = _SpyLlmProvider()
    qa_svc = RepositoryQaService(settings, retriever=retriever, llm_provider=llm)

    with caplog.at_level(logging.INFO, logger="app.services.qa_service"):
        with sf() as db:
            # Turn 1 creates a new session
            r1 = qa_svc.ask_question(db, "repo-1", question="How does JWT authentication work?")
            assert r1.answer_mode == "ollama"
            assert r1.used_llm is True
            assert r1.turn_index == 1
            assert r1.citations[0].file_path == "src/auth.py"
            assert (r1.citations[0].start_line, r1.citations[0].end_line) == (10, 13)

            # Turn 2 referential follow-up incorporates bounded prior keywords cleanly
            r2 = qa_svc.ask_question(
                db,
                "repo-1",
                question="What does it return when invalid?",
                session_id=r1.session_id,
            )
            assert r2.session_id == r1.session_id
            assert r2.turn_index == 3
            assert retriever.recorded_queries[1].startswith("What does it return when invalid?")
            assert "jwt" in retriever.recorded_queries[1].lower()
            assert len(llm.seen_histories[1]) <= 2
            assert sum(len(m["content"]) for m in llm.seen_histories[1]) <= 120

            # Turn 3 unrelated long question must NOT inject prior JWT context
            qa_svc.ask_question(
                db,
                "repo-1",
                question="Where are invoice database migrations configured across modules?",
                session_id=r1.session_id,
            )
            assert (
                retriever.recorded_queries[2]
                == "Where are invoice database migrations configured across modules?"
            )

            # Cross-repository session reuse must return QaSessionNotFoundError (404)
            with pytest.raises(QaSessionNotFoundError):
                qa_svc.ask_question(
                    db,
                    "repo-2",
                    question="How does auth work?",
                    session_id=r1.session_id,
                )

            # Cascade delete cleans up sessions and messages
            db.delete(db.get(Repository, "repo-1"))
            db.commit()
            assert db.query(QaSession).filter_by(repository_id="repo-1").count() == 0
            assert db.query(QaMessage).filter_by(repository_id="repo-1").count() == 0

    # Privacy check: logs must never contain raw prompt/question/code/answer prose
    all_logs = "\n".join(caplog.messages)
    assert "How does JWT authentication work?" not in all_logs
    assert "verify_jwt" not in all_logs
    assert "checks the `'jwt_'` prefix" not in all_logs

    engine.dispose()


def test_qa_use_llm_false_grounding_rejections_and_safe_fallbacks(tmp_path: Path) -> None:
    """Enforces zero Ollama probes when use_llm=False, grounding verification, and safe reasons."""
    settings = Settings(environment="test", data_dir=tmp_path / "data", rag_min_score=0.25)
    engine, sf = _seed_repos(settings)
    auth_chunk = _make_chunk()
    retriever = _FakeRetriever(settings, [(auth_chunk, 0.88)])

    with sf() as db:
        # 1. use_llm=False skips check_availability() and generate_answer() completely
        spy = _SpyLlmProvider()
        svc = RepositoryQaService(settings, retriever=retriever, llm_provider=spy)
        res_no_llm = svc.ask_question(db, "repo-1", question="How is JWT verified?", use_llm=False)
        assert res_no_llm.answer_mode == "extractive"
        assert res_no_llm.used_llm is False
        assert res_no_llm.fallback_reason == "llm_disabled_by_request"
        assert spy.availability_calls == 0
        assert spy.generate_calls == 0

        # 2. Unsupported LLM claims (unretrieved file, invented symbol, uncited, unrelated) fallback
        ungrounded_outputs = [
            LlmGenerationResult(
                success=True,
                answer_text="Authentication validates tokens cleanly.",
                referenced_evidence_ids=(),
                model_name="qwen2.5-coder:1.5b",
            ),
            LlmGenerationResult(
                success=True,
                answer_text="See `src/fake_secret.py` for `verify_jwt` checks [E1].",
                referenced_evidence_ids=("E1",),
                model_name="qwen2.5-coder:1.5b",
            ),
            LlmGenerationResult(
                success=True,
                answer_text="It calls `invented_admin_bypass` inside `verify_jwt` [E1].",
                referenced_evidence_ids=("E1",),
                model_name="qwen2.5-coder:1.5b",
            ),
            LlmGenerationResult(
                success=True,
                answer_text="Kubernetes pods replicate Raft shards automatically [E1].",
                referenced_evidence_ids=("E1",),
                model_name="qwen2.5-coder:1.5b",
            ),
        ]
        for bad_res in ungrounded_outputs:
            bad_spy = _SpyLlmProvider(result=bad_res)
            bad_svc = RepositoryQaService(settings, retriever=retriever, llm_provider=bad_spy)
            out = bad_svc.ask_question(db, "repo-1", question="How is JWT verified?")
            assert out.answer_mode == "extractive"
            assert out.used_llm is False
            assert out.fallback_reason == "ollama_ungrounded_response"
            assert out.citations[0].file_path == "src/auth.py"

        # 3. Missing model / timeout / unavailable never leak raw error strings
        timeout_spy = _SpyLlmProvider(
            result=LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name="qwen2.5-coder:1.5b",
                failure_category="ollama_timeout",
                error_detail="RAW INTERNAL http://127.0.0.1:11434 STACK TRACE",
            )
        )
        t_svc = RepositoryQaService(settings, retriever=retriever, llm_provider=timeout_spy)
        t_out = t_svc.ask_question(db, "repo-1", question="How is JWT verified?")
        assert t_out.answer_mode == "extractive"
        assert t_out.fallback_reason == "ollama_timeout"
        assert "STACK TRACE" not in (t_out.fallback_reason or "")
        assert "11434" not in (t_out.fallback_reason or "")

        # 4. Insufficient evidence never calls Ollama
        low_ret = _FakeRetriever(settings, [(auth_chunk, 0.05)])
        low_spy = _SpyLlmProvider()
        low_svc = RepositoryQaService(settings, retriever=low_ret, llm_provider=low_spy)
        insuff = low_svc.ask_question(db, "repo-1", question="unrelated query")
        assert insuff.answer_mode == "insufficient_evidence"
        assert insuff.insufficient_evidence is True
        assert insuff.used_llm is False
        assert insuff.citations == []
        assert low_spy.availability_calls == 0
        assert low_spy.generate_calls == 0

    engine.dispose()


def test_qa_atomic_concurrent_turn_conflict_and_cross_gen_citation_guard(tmp_path: Path) -> None:
    """Concurrent turn collision returns 409 qa_session_conflict with zero partial writes."""
    settings = Settings(environment="test", data_dir=tmp_path / "data", rag_min_score=0.25)
    engine, sf = _seed_repos(settings)
    chunk = _make_chunk(gen_id="gen-1")
    retriever = _FakeRetriever(settings, [(chunk, 0.90)])
    svc = RepositoryQaService(settings, retriever=retriever, llm_provider=_SpyLlmProvider())

    with sf() as db:
        first = svc.ask_question(db, "repo-1", question="Initial question?")
        session_id = first.session_id

        # Simulate concurrent insert conflict on unique (session_id, turn_index)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TRIGGER force_turn_collision BEFORE INSERT ON qa_messages "
                    "WHEN NEW.turn_index >= 2 "
                    "BEGIN SELECT RAISE(ABORT, 'simulated concurrent turn'); END;"
                )
            )
        with pytest.raises(QaSessionConflictError):
            svc.ask_question(db, "repo-1", question="Concurrent follow-up?", session_id=session_id)

        # Verify rollback left ZERO partial user/assistant messages beyond turn 1
        persisted_msgs = list(
            db.scalars(
                select(QaMessage)
                .where(QaMessage.session_id == session_id)
                .order_by(QaMessage.turn_index.asc())
            ).all()
        )
        assert [m.turn_index for m in persisted_msgs] == [0, 1]

        with engine.begin() as conn:
            conn.execute(text("DROP TRIGGER force_turn_collision;"))

        # Forged cross-generation chunk returned by buggy retriever is rejected
        class _BadGenRetriever(_FakeRetriever):
            def retrieve(self, _db, repository_id: str, *, query: str, **_kwargs):
                res = super().retrieve(_db, repository_id, query=query)
                wrong_ctx = build_rag_context(
                    [(_make_chunk(repo_id=repository_id, gen_id="gen-stale"), 0.9)],
                    settings=self.settings,
                )
                return RagRetrievalResult(
                    repository_id=repository_id,
                    generation_id="gen-active",
                    parse_run_id="parse-1",
                    raw_hits=res.raw_hits,
                    hits=res.hits,
                    context=wrong_ctx,
                )

        bad_svc = RepositoryQaService(
            settings,
            retriever=_BadGenRetriever(settings, [(chunk, 0.9)]),
            llm_provider=_SpyLlmProvider(),
        )
        with pytest.raises(RagRetrievalError):
            bad_svc.ask_question(db, "repo-1", question="Test cross-gen guard?")

    engine.dispose()
