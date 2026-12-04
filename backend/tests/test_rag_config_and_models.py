"""Phase 1 tests for M5 configuration validation, local-only Ollama rules, and RAG ORM models."""

import sys
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings, validate_local_ollama_url
from app.core.exceptions import InvalidLlmEndpointError, QaSessionNotFoundError
from app.database.session import create_db_engine, create_session_factory, init_db
from app.main import create_app
from app.models.rag import QaMessage, QaSession, get_qa_session_for_repository
from app.models.repository import Repository, RepositoryFile


def test_m5_defaults_and_no_non_local_flag(tmp_path: Path) -> None:
    """Defaults match M5 specification and disallow non-local Ollama toggle."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    assert settings.ollama_enabled is True
    assert settings.ollama_base_url == "http://127.0.0.1:11434"
    assert settings.ollama_model == "qwen2.5-coder:1.5b"
    assert settings.ollama_follow_redirects is False
    assert settings.ollama_allowed_ports == [11434]
    assert settings.rag_min_score == 0.25
    assert "ollama_allow_non_local" not in Settings.model_fields


@pytest.mark.parametrize(
    ("raw_url", "allowed_ports", "expected"),
    [
        ("http://127.0.0.1:11434", (11434,), "http://127.0.0.1:11434"),
        ("http://localhost:11434/", (11434,), "http://localhost:11434"),
        ("https://[::1]:11434", (11434,), "https://[::1]:11434"),
        ("http://127.0.0.1:11435", (11435,), "http://127.0.0.1:11435"),
    ],
)
def test_validate_local_ollama_url_accepts_loopback(
    raw_url: str,
    allowed_ports: tuple[int, ...],
    expected: str,
) -> None:
    """Loopback hosts on explicitly allowed ports normalize cleanly."""
    assert validate_local_ollama_url(raw_url, allowed_ports=allowed_ports) == expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "https://api.openai.com:11434",
        "http://example.com:11434",
        "http://192.168.1.50:11434",
        "http://0.0.0.0:11434",
        "http://169.254.169.254:11434",
        "http://127.0.0.2:11434",
        "file://localhost:11434",
        "ftp://127.0.0.1:11434",
        "http://user:pass@127.0.0.1:11434",
        "http://secret_token@localhost:11434",
        "http://127.0.0.1:8080",
        "http://localhost",
        "http://127.0.0.1:11434/api/chat",
        "http://localhost:11434?next=https://evil.com",
        "http://127.0.0.1:11434#frag",
        "http://127.0.0.1:99999",
    ],
)
def test_validate_local_ollama_url_rejects_unsafe_urls(
    bad_url: str,
    tmp_path: Path,
) -> None:
    """Non-loopback hosts, credentials, unexpected ports, paths, and schemes fail validation."""
    with pytest.raises(InvalidLlmEndpointError):
        validate_local_ollama_url(bad_url)

    with pytest.raises(ValidationError):
        Settings(environment="test", data_dir=tmp_path / "data", ollama_base_url=bad_url)


def test_settings_rejects_invalid_rag_and_ollama_bounds(tmp_path: Path) -> None:
    """Invalid RAG thresholds, chunk/context limits, ports, or redirect flags fail."""
    data_dir = tmp_path / "data"
    with pytest.raises(ValidationError):
        Settings(environment="test", data_dir=data_dir, rag_min_score=-0.01)
    with pytest.raises(ValidationError):
        Settings(environment="test", data_dir=data_dir, rag_min_score=1.5)
    with pytest.raises(ValidationError):
        Settings(environment="test", data_dir=data_dir, rag_top_k=0)
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=data_dir,
            rag_max_context_chars=1000,
            rag_max_chunk_chars=1500,
        )
    with pytest.raises(ValidationError):
        Settings(environment="test", data_dir=data_dir, ollama_follow_redirects=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Settings(environment="test", data_dir=data_dir, ollama_allowed_ports=[0])
    with pytest.raises(ValidationError):
        Settings(environment="test", data_dir=data_dir, ollama_model="   ")

    custom_port_settings = Settings(
        environment="test",
        data_dir=data_dir,
        ollama_allowed_ports=[11434, 11435],
        ollama_base_url="http://localhost:11435/",
    )
    assert custom_port_settings.ollama_base_url == "http://localhost:11435"


def test_create_app_performs_zero_ollama_network_calls_and_lazy_ml(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """App initialization never calls Ollama over HTTP or triggers ML imports on startup."""
    def forbid_network(*_args, **_kwargs):
        raise AssertionError(
            "Startup must never initiate HTTP requests to Ollama or external URLs."
        )

    monkeypatch.setattr(httpx, "get", forbid_network)
    monkeypatch.setattr(httpx, "post", forbid_network)
    monkeypatch.setattr(httpx.Client, "request", forbid_network)
    monkeypatch.setattr(httpx.Client, "get", forbid_network)
    monkeypatch.setattr(httpx.Client, "post", forbid_network)

    before_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    app = create_app(settings=settings)
    assert app.state.settings.ollama_model == "qwen2.5-coder:1.5b"
    after_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    assert after_ml == before_ml


def test_rag_models_additive_init_isolation_and_cascades(tmp_path: Path) -> None:
    """qa_sessions/qa_messages init cleanly, enforce repo isolation, and cascade on delete."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)

    table_names = set(inspect(engine).get_table_names())
    assert {
        "repositories",
        "repository_files",
        "repository_parse_runs",
        "index_generations",
        "code_chunks",
        "qa_sessions",
        "qa_messages",
    }.issubset(table_names)

    sf = create_session_factory(engine)
    with sf() as db:
        repo_a = Repository(
            id="repo-a",
            url="https://github.com/octocat/repo-a",
            owner="octocat",
            name="repo-a",
            status="completed",
        )
        repo_b = Repository(
            id="repo-b",
            url="https://github.com/octocat/repo-b",
            owner="octocat",
            name="repo-b",
            status="completed",
        )
        db.add_all([repo_a, repo_b])
        db.add(
            RepositoryFile(
                repository_id="repo-a",
                path="main.py",
                name="main.py",
                extension=".py",
                language="Python",
                size_bytes=20,
                line_count=1,
                is_important=True,
                sha256="a" * 64,
            )
        )
        db.commit()

        # Re-running additive init_db() preserves existing records cleanly
        init_db(engine)
        assert db.get(Repository, "repo-a") is not None

        session_a = QaSession(id="sess-a", repository_id="repo-a", title="Auth flow")
        session_b = QaSession(id="sess-b", repository_id="repo-b", title="Billing flow")
        db.add_all([session_a, session_b])
        db.flush()

        db.add_all(
            [
                QaMessage(
                    session_id="sess-a",
                    repository_id="repo-a",
                    turn_index=0,
                    role="user",
                    content="Where is auth handled?",
                ),
                QaMessage(
                    session_id="sess-a",
                    repository_id="repo-a",
                    turn_index=1,
                    role="assistant",
                    content="Handled in main.py [E1].",
                    answer_mode="extractive",
                    used_llm=False,
                    citations_json='[{"file_path": "main.py", "start_line": 1, "end_line": 1}]',
                ),
                QaMessage(
                    session_id="sess-b",
                    repository_id="repo-b",
                    turn_index=0,
                    role="user",
                    content="How is tax computed?",
                ),
            ]
        )
        db.commit()

        # Cross-repository session access must raise QaSessionNotFoundError (404)
        loaded_a = get_qa_session_for_repository(
            db,
            repository_id="repo-a",
            session_id="sess-a",
        )
        assert [m.turn_index for m in loaded_a.messages] == [0, 1]

        with pytest.raises(QaSessionNotFoundError):
            get_qa_session_for_repository(db, repository_id="repo-b", session_id="sess-a")

        # Database composite FK forbids inserting message for session_a under repo-b
        cross_repo_msg = QaMessage(
            session_id="sess-a",
            repository_id="repo-b",
            turn_index=2,
            role="user",
            content="cross-repo attempt",
        )
        db.add(cross_repo_msg)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Check constraints reject invalid role and answer_mode
        bad_role_msg = QaMessage(
            session_id="sess-a",
            repository_id="repo-a",
            turn_index=2,
            role="system",
            content="invalid role",
        )
        db.add(bad_role_msg)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Deleting repo-a cascades to its QA sessions and messages without touching repo-b
        db.delete(db.get(Repository, "repo-a"))
        db.commit()
        assert db.get(QaSession, "sess-a") is None
        assert db.scalars(select(QaMessage).where(QaMessage.repository_id == "repo-a")).all() == []
        assert db.get(QaSession, "sess-b") is not None
        remaining_b = db.scalars(
            select(QaMessage).where(QaMessage.repository_id == "repo-b")
        ).all()
        assert len(remaining_b) == 1

    engine.dispose()
