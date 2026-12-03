"""SQLAlchemy ORM models for parsed files, extracted code symbols, and dependencies."""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.session import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RepositoryParseRun(Base):
    """Tracks the latest code-parsing summary and dependency graph metrics per repository."""

    __tablename__ = "repository_parse_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    parsed_files_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_files_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_files_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unsupported_files_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_symbols: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_dependencies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    external_packages_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    stdlib_modules_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    unresolved_imports_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    file_edges_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    circular_cycles_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    scc_groups_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    cycles_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    parsed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        nullable=False,
    )


class ParsedFile(Base):
    """Per-file parsing status and summary for an analyzed repository."""

    __tablename__ = "parsed_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False, index=True)
    language: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    symbol_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    import_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class CodeSymbol(Base):
    """Extracted function, class, method, or module-level definition with line citations."""

    __tablename__ = "code_symbols"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    qualified_name: Mapped[str] = mapped_column(String(512), nullable=False)
    parent_symbol: Mapped[str | None] = mapped_column(String(255), nullable=True)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    arguments_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    decorators_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    return_annotation: Mapped[str | None] = mapped_column(String(512), nullable=True)
    docstring: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_async: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class CodeDependency(Base):
    """Extracted and classified import/dependency record for a source file."""

    __tablename__ = "code_dependencies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_file: Mapped[str] = mapped_column(String(1024), nullable=False, index=True)
    target_file: Mapped[str | None] = mapped_column(String(1024), nullable=True, index=True)
    target_module: Mapped[str] = mapped_column(String(512), nullable=False)
    imported_names_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    resolution_status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    relative_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
