"""SQLAlchemy ORM models for repository-scoped RAG Q&A sessions and messages."""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    select,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.core.exceptions import QaSessionNotFoundError
from app.database.session import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class QaSession(Base):
    """Conversation session strictly scoped to a single repository."""

    __tablename__ = "qa_sessions"
    __table_args__ = (
        UniqueConstraint("id", "repository_id", name="uq_qa_session_id_repo"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        onupdate=_utc_now,
        nullable=False,
    )

    messages: Mapped[list["QaMessage"]] = relationship(
        "QaMessage",
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="QaMessage.turn_index.asc()",
        primaryjoin=(
            "and_(QaSession.id == QaMessage.session_id, "
            "QaSession.repository_id == QaMessage.repository_id)"
        ),
        foreign_keys="[QaMessage.session_id, QaMessage.repository_id]",
    )


class QaMessage(Base):
    """Single user question or grounded assistant answer tied to a QaSession and repository."""

    __tablename__ = "qa_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "repository_id"],
            ["qa_sessions.id", "qa_sessions.repository_id"],
            ondelete="CASCADE",
            name="fk_qa_message_session_repo",
        ),
        UniqueConstraint("session_id", "turn_index", name="uq_qa_message_session_turn"),
        CheckConstraint("turn_index >= 0", name="ck_qa_message_turn_non_negative"),
        CheckConstraint("role IN ('user', 'assistant')", name="ck_qa_message_role"),
        CheckConstraint(
            "answer_mode IS NULL OR "
            "answer_mode IN ('ollama', 'extractive', 'insufficient_evidence')",
            name="ck_qa_message_answer_mode",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    answer_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    used_llm: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    generation_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("index_generations.id", ondelete="SET NULL"),
        nullable=True,
    )
    citations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        nullable=False,
    )

    session: Mapped[QaSession] = relationship(
        "QaSession",
        back_populates="messages",
        primaryjoin=(
            "and_(QaSession.id == QaMessage.session_id, "
            "QaSession.repository_id == QaMessage.repository_id)"
        ),
        foreign_keys="[QaMessage.session_id, QaMessage.repository_id]",
    )


def get_qa_session_for_repository(
    db: Session,
    *,
    repository_id: str,
    session_id: str,
) -> QaSession:
    """Load a QaSession only when it belongs to repository_id, preventing cross-repo access."""
    qa_session = db.scalar(
        select(QaSession).where(
            QaSession.id == session_id,
            QaSession.repository_id == repository_id,
        )
    )
    if qa_session is None:
        raise QaSessionNotFoundError(
            f"QA session '{session_id}' was not found for repository '{repository_id}'."
        )
    return qa_session
