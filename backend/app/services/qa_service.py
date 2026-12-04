"""Repository-aware Hybrid RAG QA orchestration, grounding verification, and session history."""

import json
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    QaSessionConflictError,
    RagRetrievalError,
    RepoMindError,
    RepositoryNotFoundError,
)
from app.models.rag import QaMessage, QaSession, get_qa_session_for_repository
from app.models.repository import Repository
from app.rag.context_builder import (
    BuiltRagContext,
    EvidenceBlock,
    resolve_verified_citations,
)
from app.rag.extractive import generate_extractive_answer
from app.rag.llm_provider import LlmAnswerProvider
from app.rag.retriever import CodeRetriever
from app.schemas.rag import (
    AskQuestionResponse,
    QaCitationItem,
    QaMessageItem,
    QaSessionDetailResponse,
    QaSessionListResponse,
    QaSessionSummaryItem,
)

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_FILE_REF_RE = re.compile(
    r"\b[A-Za-z0-9_./-]+\.(?:py|pyi|js|jsx|ts|tsx|go|rs|java|md|json|ya?ml|toml|sql|sh)\b",
    re.IGNORECASE,
)
_BACKTICK_CODE_RE = re.compile(r"`([^`\n]{2,120})`")
_SNAKE_OR_DOTTED_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "with",
        "that",
        "this",
        "from",
        "how",
        "what",
        "where",
        "when",
        "which",
        "does",
        "did",
        "can",
        "could",
        "would",
        "should",
        "have",
        "has",
        "into",
        "about",
        "there",
        "their",
        "they",
        "them",
        "these",
        "those",
        "its",
        "not",
        "but",
        "you",
        "your",
        "file",
        "files",
        "code",
        "line",
        "lines",
        "function",
        "class",
        "method",
        "module",
        "evidence",
        "retrieved",
        "repository",
        "return",
        "returns",
    }
)
_REFERENTIAL_TOKENS: frozenset[str] = frozenset(
    {"it", "its", "this", "that", "they", "them", "these", "those", "there", "same", "above"}
)
_SAFE_FALLBACK_REASONS: frozenset[str] = frozenset(
    {
        "llm_disabled_by_request",
        "ollama_disabled",
        "ollama_unavailable",
        "ollama_timeout",
        "ollama_model_missing",
        "ollama_http_error",
        "ollama_invalid_response",
        "ollama_ungrounded_response",
    }
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _safe_fallback_reason(reason: str | None, default: str = "ollama_unavailable") -> str:
    if reason and reason in _SAFE_FALLBACK_REASONS:
        return reason
    return default


def _extract_content_terms(text: str) -> list[str]:
    seen: set[str] = set()
    terms: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        if raw in _STOPWORDS or raw in seen:
            continue
        seen.add(raw)
        terms.append(raw)
    return terms


def _build_contextual_retrieval_query(
    question: str,
    recent_messages: Sequence[QaMessage],
    *,
    max_question_chars: int,
) -> str:
    """Keep the current question primary while optionally adding bounded prior-question terms."""
    cleaned = question.strip()
    prior_questions = [m.content.strip() for m in recent_messages if m.role == "user" and m.content]
    if not prior_questions:
        return cleaned[:max_question_chars]

    words = [w.lower().strip("?.,!:;'\"()[]{}") for w in cleaned.split()]
    cur_terms = set(_extract_content_terms(cleaned))
    is_referential = any(w in _REFERENTIAL_TOKENS for w in words) or len(cur_terms) <= 3

    latest_prior = prior_questions[-1]
    prior_terms = [t for t in _extract_content_terms(latest_prior) if t not in cur_terms]
    has_topic_overlap = any(t in _extract_content_terms(latest_prior) for t in cur_terms)

    if not prior_terms or (not is_referential and not has_topic_overlap):
        return cleaned[:max_question_chars]

    # Add up to 6 non-duplicate keywords within a tight 120-char hint budget.
    hint_terms: list[str] = []
    hint_len = 0
    for term in prior_terms[:8]:
        addition = len(term) + (1 if hint_terms else 0)
        if hint_len + addition > 100 or len(hint_terms) >= 6:
            break
        hint_terms.append(term)
        hint_len += addition

    if not hint_terms:
        return cleaned[:max_question_chars]

    suffix = f" (context: {' '.join(hint_terms)})"
    if len(cleaned) + len(suffix) <= max_question_chars:
        return f"{cleaned}{suffix}"
    return cleaned[:max_question_chars]


def _build_bounded_history_messages(
    recent_messages: Sequence[QaMessage],
    *,
    max_turns: int,
    max_chars: int,
) -> list[dict[str, str]]:
    """Build bounded chronological user/assistant turns without exceeding history caps."""
    if max_turns <= 0 or max_chars <= 0 or not recent_messages:
        return []
    tail = list(recent_messages)[-max_turns:]
    result: list[dict[str, str]] = []
    remaining = max_chars
    for msg in tail:
        if msg.role not in {"user", "assistant"}:
            continue
        text = msg.content.strip()
        if not text:
            continue
        if len(text) > remaining:
            if remaining < 32:
                break
            text = f"{text[: remaining - 3]}..."
        result.append({"role": msg.role, "content": text})
        remaining -= len(text)
        if remaining <= 0:
            break
    return result


def _verify_llm_grounding(
    answer_text: str,
    cited_blocks: Sequence[EvidenceBlock],
    *,
    question: str,
    context: BuiltRagContext,
) -> bool:
    """Verify cited LLM prose is grounded in cited code blocks without unretrieved claims."""
    if not cited_blocks:
        return False

    evidence_corpus_parts: list[str] = []
    valid_paths: set[str] = set()
    for blk in cited_blocks:
        valid_paths.add(blk.file_path.lower())
        valid_paths.add(Path(blk.file_path).name.lower())
        evidence_corpus_parts.extend([blk.file_path, blk.symbol_name or "", blk.snippet])

    evidence_lower = "\n".join(evidence_corpus_parts).lower()
    question_lower = question.lower()
    allowed_corpus = f"{evidence_lower}\n{question_lower}"

    # 1. Reject answers referencing unretrieved source files.
    for file_match in _FILE_REF_RE.findall(answer_text):
        candidate = file_match.lower().lstrip("./")
        if candidate not in valid_paths and candidate not in question_lower:
            return False

    # 2. Reject code identifiers in backticks or snake_case prose absent from evidence & question.
    for code_span in _BACKTICK_CODE_RE.findall(answer_text):
        span_clean = code_span.strip()
        if re.fullmatch(r"E\d+", span_clean):
            continue
        for ident in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{3,}\b", span_clean.lower()):
            if ident not in _STOPWORDS and ident not in allowed_corpus:
                return False

    for ident in _SNAKE_OR_DOTTED_RE.findall(answer_text.lower()):
        if ident not in allowed_corpus:
            return False

    # 3. Require substantive lexical overlap with the cited code evidence itself.
    question_terms = set(_extract_content_terms(question))
    answer_terms = [
        t for t in _extract_content_terms(answer_text) if t not in question_terms
    ]
    evidence_terms = set(_extract_content_terms(evidence_lower))
    if not answer_terms:
        # Answer only echoes question words; allow if at least one question term hits evidence.
        q_terms = set(_extract_content_terms(question_lower))
        return bool(q_terms & evidence_terms) if q_terms else True

    overlap_count = sum(1 for t in answer_terms if t in evidence_terms)
    return overlap_count >= 1


def _block_to_citation_item(block: EvidenceBlock) -> QaCitationItem:
    return QaCitationItem(
        evidence_id=block.evidence_id,
        vector_id=block.vector_id,
        generation_id=block.generation_id,
        file_path=block.file_path,
        language=block.language,
        symbol_name=block.symbol_name,
        symbol_type=block.symbol_type,
        start_line=block.start_line,
        end_line=block.end_line,
        score=round(block.score, 6),
        snippet=block.snippet,
    )


@dataclass(frozen=True, slots=True)
class _AnswerDraft:
    answer: str
    answer_mode: str
    used_llm: bool
    model_name: str | None
    fallback_reason: str | None
    insufficient_evidence: bool
    citations: tuple[EvidenceBlock, ...]


class RepositoryQaService:
    """Orchestrates grounded repository QA with FAISS retrieval, optional Ollama, and fallback."""

    def __init__(
        self,
        settings: Settings,
        *,
        retriever: CodeRetriever,
        llm_provider: LlmAnswerProvider,
    ) -> None:
        self.settings = settings
        self.retriever = retriever
        self.llm_provider = llm_provider

    def _require_completed_repository(self, db: Session, repository_id: str) -> Repository:
        repository = db.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")
        if repository.status != "completed":
            raise RepoMindError(
                f"Repository '{repository_id}' is not ready for QA "
                f"(status='{repository.status}').",
                status_code=409,
                error_code="repository_not_ready",
            )
        return repository

    def _synthesize_answer(
        self,
        *,
        question: str,
        repository_id: str,
        generation_id: str,
        context: BuiltRagContext,
        history_messages: Sequence[dict[str, str]],
        use_llm: bool,
    ) -> _AnswerDraft:
        """Attempt verified Ollama synthesis when enabled/available; else extractive fallback."""
        if context.insufficient_evidence or not context.evidence_blocks:
            insufficient = generate_extractive_answer(
                question=question,
                context=context,
                settings=self.settings,
            )
            return _AnswerDraft(
                answer=insufficient.answer,
                answer_mode=insufficient.answer_mode,
                used_llm=False,
                model_name=None,
                fallback_reason=None,
                insufficient_evidence=True,
                citations=(),
            )

        if not use_llm:
            fallback = generate_extractive_answer(
                question=question,
                context=context,
                settings=self.settings,
                fallback_reason="llm_disabled_by_request",
            )
            return _AnswerDraft(
                answer=fallback.answer,
                answer_mode=fallback.answer_mode,
                used_llm=False,
                model_name=None,
                fallback_reason="llm_disabled_by_request",
                insufficient_evidence=fallback.insufficient_evidence,
                citations=fallback.citations,
            )

        if not self.settings.ollama_enabled:
            fallback = generate_extractive_answer(
                question=question,
                context=context,
                settings=self.settings,
                fallback_reason="ollama_disabled",
            )
            return _AnswerDraft(
                answer=fallback.answer,
                answer_mode=fallback.answer_mode,
                used_llm=False,
                model_name=None,
                fallback_reason="ollama_disabled",
                insufficient_evidence=fallback.insufficient_evidence,
                citations=fallback.citations,
            )

        fallback_reason: str | None = None
        status = self.llm_provider.check_availability()
        if not status.enabled:
            fallback_reason = "ollama_disabled"
        elif not status.available:
            fallback_reason = _safe_fallback_reason(status.reason, "ollama_unavailable")
        elif status.model_present is False:
            fallback_reason = "ollama_model_missing"
        else:
            llm_res = self.llm_provider.generate_answer(
                question=question,
                context=context,
                history_messages=history_messages,
            )
            if not llm_res.success or not llm_res.answer_text:
                fallback_reason = _safe_fallback_reason(
                    llm_res.failure_category,
                    "ollama_invalid_response",
                )
            elif not llm_res.referenced_evidence_ids:
                fallback_reason = "ollama_ungrounded_response"
            else:
                try:
                    resolved = resolve_verified_citations(
                        llm_res.referenced_evidence_ids,
                        context.citation_map,
                        expected_repository_id=repository_id,
                    )
                except RagRetrievalError:
                    resolved = []
                if (
                    not resolved
                    or any(blk.generation_id != generation_id for blk in resolved)
                    or not _verify_llm_grounding(
                        llm_res.answer_text,
                        resolved,
                        question=question,
                        context=context,
                    )
                ):
                    fallback_reason = "ollama_ungrounded_response"
                else:
                    bounded_ans = llm_res.answer_text[: self.settings.rag_max_answer_chars]
                    return _AnswerDraft(
                        answer=bounded_ans,
                        answer_mode="ollama",
                        used_llm=True,
                        model_name=llm_res.model_name,
                        fallback_reason=None,
                        insufficient_evidence=False,
                        citations=tuple(resolved),
                    )

        extractive = generate_extractive_answer(
            question=question,
            context=context,
            settings=self.settings,
            fallback_reason=fallback_reason,
        )
        return _AnswerDraft(
            answer=extractive.answer,
            answer_mode=extractive.answer_mode,
            used_llm=False,
            model_name=None,
            fallback_reason=fallback_reason,
            insufficient_evidence=extractive.insufficient_evidence,
            citations=extractive.citations,
        )

    def ask_question(
        self,
        db: Session,
        repository_id: str,
        *,
        question: str,
        session_id: str | None = None,
        top_k: int | None = None,
        use_llm: bool = True,
        file_path_prefix: str | None = None,
        language: str | None = None,
        symbol_type: str | None = None,
    ) -> AskQuestionResponse:
        """Answer a repository question with verified citations and atomic session storage."""
        self._require_completed_repository(db, repository_id)

        cleaned_question = question.strip()
        if not cleaned_question:
            raise RepoMindError(
                "Question must not be blank.",
                status_code=422,
                error_code="invalid_question",
            )
        if len(cleaned_question) > self.settings.rag_max_question_chars:
            raise RepoMindError(
                f"Question exceeds maximum allowed length of "
                f"{self.settings.rag_max_question_chars} characters.",
                status_code=422,
                error_code="question_too_long",
            )

        existing_session: QaSession | None = None
        recent_messages: list[QaMessage] = []
        if session_id is not None:
            existing_session = get_qa_session_for_repository(
                db,
                repository_id=repository_id,
                session_id=session_id,
            )
            msg_fetch_limit = max(self.settings.rag_max_history_turns, 4)
            recent_desc = list(
                db.scalars(
                    select(QaMessage)
                    .where(
                        QaMessage.session_id == existing_session.id,
                        QaMessage.repository_id == repository_id,
                    )
                    .order_by(QaMessage.turn_index.desc())
                    .limit(msg_fetch_limit)
                ).all()
            )
            recent_messages = list(reversed(recent_desc))

        contextual_query = _build_contextual_retrieval_query(
            cleaned_question,
            recent_messages,
            max_question_chars=self.settings.rag_max_question_chars,
        )
        history_for_llm = _build_bounded_history_messages(
            recent_messages,
            max_turns=self.settings.rag_max_history_turns,
            max_chars=self.settings.rag_max_history_chars,
        )

        retrieval = self.retriever.retrieve(
            db,
            repository_id,
            query=contextual_query,
            top_k=top_k,
            file_path_prefix=file_path_prefix,
            language=language,
            symbol_type=symbol_type,
        )

        draft = self._synthesize_answer(
            question=cleaned_question,
            repository_id=repository_id,
            generation_id=retrieval.generation_id,
            context=retrieval.context,
            history_messages=history_for_llm,
            use_llm=use_llm,
        )

        for cit in draft.citations:
            if (
                cit.repository_id != repository_id
                or cit.generation_id != retrieval.generation_id
                or cit.evidence_id not in retrieval.context.citation_map
            ):
                raise RagRetrievalError(
                    "Resolved citation failed repository or generation validation."
                )

        citation_items = [_block_to_citation_item(blk) for blk in draft.citations]
        citations_json = json.dumps([item.model_dump() for item in citation_items])

        now = _utc_now()
        try:
            if existing_session is None:
                target_session = QaSession(
                    id=str(uuid.uuid4()),
                    repository_id=repository_id,
                    title=cleaned_question[:120],
                    created_at=now,
                    updated_at=now,
                )
                db.add(target_session)
                db.flush()
                next_turn = 0
            else:
                target_session = get_qa_session_for_repository(
                    db,
                    repository_id=repository_id,
                    session_id=existing_session.id,
                )
                max_turn = db.scalar(
                    select(func.max(QaMessage.turn_index)).where(
                        QaMessage.session_id == target_session.id,
                        QaMessage.repository_id == repository_id,
                    )
                )
                next_turn = 0 if max_turn is None else int(max_turn) + 1
                target_session.updated_at = now

            user_msg = QaMessage(
                session_id=target_session.id,
                repository_id=repository_id,
                turn_index=next_turn,
                role="user",
                content=cleaned_question,
                answer_mode=None,
                used_llm=False,
                model_name=None,
                generation_id=None,
                citations_json="[]",
                created_at=now,
            )
            assistant_msg = QaMessage(
                session_id=target_session.id,
                repository_id=repository_id,
                turn_index=next_turn + 1,
                role="assistant",
                content=draft.answer,
                answer_mode=draft.answer_mode,
                used_llm=draft.used_llm,
                model_name=draft.model_name,
                generation_id=retrieval.generation_id,
                citations_json=citations_json,
                created_at=now,
            )
            db.add_all([user_msg, assistant_msg])
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            err_lower = str(exc.orig or exc).lower()
            if "unique" in err_lower or "turn" in err_lower:
                raise QaSessionConflictError(
                    "Another request updated this QA session concurrently; please retry."
                ) from exc
            logger.warning(
                "QA integrity constraint failed for repository=%s session=%s",
                repository_id,
                session_id,
            )
            raise RepoMindError(
                "Failed to persist QA conversation turns.",
                status_code=500,
                error_code="qa_persistence_failed",
            ) from exc
        except SQLAlchemyError as exc:
            db.rollback()
            logger.warning(
                "QA persistence failed for repository=%s session=%s",
                repository_id,
                session_id,
            )
            raise RepoMindError(
                "Failed to persist QA conversation turns.",
                status_code=500,
                error_code="qa_persistence_failed",
            ) from exc

        logger.info(
            "QA answered repo=%s session=%s gen=%s mode=%s fallback=%s citations=%d turn=%d",
            repository_id,
            target_session.id,
            retrieval.generation_id,
            draft.answer_mode,
            draft.fallback_reason,
            len(citation_items),
            assistant_msg.turn_index,
        )

        return AskQuestionResponse(
            repository_id=repository_id,
            session_id=target_session.id,
            generation_id=retrieval.generation_id,
            turn_index=assistant_msg.turn_index,
            question=cleaned_question,
            answer=draft.answer,
            answer_mode=draft.answer_mode,  # type: ignore[arg-type]
            used_llm=draft.used_llm,
            model_name=draft.model_name,
            fallback_reason=draft.fallback_reason,
            insufficient_evidence=draft.insufficient_evidence,
            max_relevance_score=round(retrieval.context.max_relevance_score, 6),
            citations=citation_items,
            created_at=assistant_msg.created_at,
        )

    def list_sessions(
        self,
        db: Session,
        repository_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> QaSessionListResponse:
        """List QA sessions strictly belonging to repository_id with bounded pagination."""
        if db.get(Repository, repository_id) is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")

        total = (
            db.scalar(
                select(func.count())
                .select_from(QaSession)
                .where(QaSession.repository_id == repository_id)
            )
            or 0
        )
        session_rows = list(
            db.scalars(
                select(QaSession)
                .where(QaSession.repository_id == repository_id)
                .order_by(QaSession.updated_at.desc(), QaSession.id.asc())
                .limit(limit)
                .offset(offset)
            ).all()
        )

        counts_by_session: dict[str, int] = {}
        if session_rows:
            session_ids = [row.id for row in session_rows]
            count_rows = db.execute(
                select(QaMessage.session_id, func.count(QaMessage.id))
                .where(
                    QaMessage.repository_id == repository_id,
                    QaMessage.session_id.in_(session_ids),
                )
                .group_by(QaMessage.session_id)
            ).all()
            counts_by_session = {sid: int(cnt) for sid, cnt in count_rows}

        return QaSessionListResponse(
            repository_id=repository_id,
            total=int(total),
            limit=limit,
            offset=offset,
            sessions=[
                QaSessionSummaryItem(
                    session_id=row.id,
                    repository_id=row.repository_id,
                    title=row.title,
                    message_count=counts_by_session.get(row.id, 0),
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                )
                for row in session_rows
            ],
        )

    def get_session_detail(
        self,
        db: Session,
        repository_id: str,
        session_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> QaSessionDetailResponse:
        """Return repository-isolated session metadata and paginated chronological messages."""
        if db.get(Repository, repository_id) is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")

        qa_session = get_qa_session_for_repository(
            db,
            repository_id=repository_id,
            session_id=session_id,
        )
        total_messages = (
            db.scalar(
                select(func.count())
                .select_from(QaMessage)
                .where(
                    QaMessage.session_id == qa_session.id,
                    QaMessage.repository_id == repository_id,
                )
            )
            or 0
        )
        message_rows = list(
            db.scalars(
                select(QaMessage)
                .where(
                    QaMessage.session_id == qa_session.id,
                    QaMessage.repository_id == repository_id,
                )
                .order_by(QaMessage.turn_index.asc())
                .limit(limit)
                .offset(offset)
            ).all()
        )

        items: list[QaMessageItem] = []
        for msg in message_rows:
            raw_cits = json.loads(msg.citations_json or "[]")
            parsed_cits = [QaCitationItem(**cit) for cit in raw_cits]
            items.append(
                QaMessageItem(
                    turn_index=msg.turn_index,
                    role=msg.role,  # type: ignore[arg-type]
                    content=msg.content,
                    answer_mode=msg.answer_mode,  # type: ignore[arg-type]
                    used_llm=msg.used_llm,
                    model_name=msg.model_name,
                    generation_id=msg.generation_id,
                    citations=parsed_cits,
                    created_at=msg.created_at,
                )
            )

        return QaSessionDetailResponse(
            session_id=qa_session.id,
            repository_id=qa_session.repository_id,
            title=qa_session.title,
            total_messages=int(total_messages),
            limit=limit,
            offset=offset,
            messages=items,
            created_at=qa_session.created_at,
            updated_at=qa_session.updated_at,
        )
