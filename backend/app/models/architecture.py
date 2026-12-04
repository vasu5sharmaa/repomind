"""SQLAlchemy ORM models for M6 generation-based architecture analysis and findings."""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RepositoryAnalysisRun(Base):
    """Generation-based static architecture, quality, and security analysis run."""

    __tablename__ = "repository_analysis_runs"
    __table_args__ = (
        UniqueConstraint("id", "repository_id", name="uq_analysis_run_id_repo"),
        Index(
            "ix_one_inflight_analysis_per_repo",
            "repository_id",
            unique=True,
            sqlite_where=text("status IN ('pending', 'running')"),
        ),
        Index(
            "ix_one_active_analysis_per_repo",
            "repository_id",
            unique=True,
            sqlite_where=text("is_active = 1"),
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed')",
            name="ck_analysis_run_status",
        ),
        CheckConstraint(
            "is_active = 0 OR status = 'completed'",
            name="ck_analysis_active_requires_completed",
        ),
        CheckConstraint(
            "health_score IS NULL OR (health_score >= 0.0 AND health_score <= 100.0)",
            name="ck_analysis_health_score_bounds",
        ),
        CheckConstraint(
            "architecture_score IS NULL OR "
            "(architecture_score >= 0.0 AND architecture_score <= 100.0)",
            name="ck_analysis_architecture_score_bounds",
        ),
        CheckConstraint(
            "maintainability_score IS NULL OR "
            "(maintainability_score >= 0.0 AND maintainability_score <= 100.0)",
            name="ck_analysis_maintainability_score_bounds",
        ),
        CheckConstraint(
            "security_score IS NULL OR (security_score >= 0.0 AND security_score <= 100.0)",
            name="ck_analysis_security_score_bounds",
        ),
        CheckConstraint(
            "coverage_ratio IS NULL OR (coverage_ratio >= 0.0 AND coverage_ratio <= 1.0)",
            name="ck_analysis_coverage_ratio_bounds",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    parse_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("repository_parse_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    repo_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    analyzer_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_versions_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    owner_token: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        nullable=False,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Graph summary metrics (persisted snapshot from M3/M6 graph metrics)
    graph_total_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    graph_total_edges: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    graph_module_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    graph_package_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    circular_dependency_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    scc_group_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    graph_metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    # Findings severity & category counts
    findings_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    critical_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    high_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    medium_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    low_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    info_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    architecture_findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    security_findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Truncation flags
    findings_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cycles_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tool_output_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # File coverage and scanner execution reporting
    total_repo_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fully_analyzed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    partially_analyzed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unsupported_language_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    coverage_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    scanner_statuses_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    # Nullable health and category scores + bounded explanation breakdown
    health_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    architecture_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    maintainability_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    security_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_breakdown_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    # Sanitized error metadata (no source code, paths, secrets, or raw subprocess logs)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    findings: Mapped[list["AnalysisFinding"]] = relationship(
        "AnalysisFinding",
        back_populates="analysis_run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AnalysisFinding.id.asc()",
        primaryjoin=(
            "and_(RepositoryAnalysisRun.id == AnalysisFinding.analysis_run_id, "
            "RepositoryAnalysisRun.repository_id == AnalysisFinding.repository_id)"
        ),
        foreign_keys="[AnalysisFinding.analysis_run_id, AnalysisFinding.repository_id]",
    )


class AnalysisFinding(Base):
    """Static architecture, quality, or potential security finding tied to an analysis run."""

    __tablename__ = "analysis_findings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["analysis_run_id", "repository_id"],
            ["repository_analysis_runs.id", "repository_analysis_runs.repository_id"],
            ondelete="CASCADE",
            name="fk_analysis_finding_run_repo",
        ),
        CheckConstraint(
            "source IN ('architecture', 'ast_quality', 'ast_security', 'ruff')",
            name="ck_analysis_finding_source",
        ),
        CheckConstraint(
            "category IN ('architecture', 'quality', 'security')",
            name="ck_analysis_finding_category",
        ),
        CheckConstraint(
            "severity IN ('critical', 'high', 'medium', 'low', 'info')",
            name="ck_analysis_finding_severity",
        ),
        CheckConstraint(
            "confidence IN ('high', 'medium', 'low')",
            name="ck_analysis_finding_confidence",
        ),
        CheckConstraint(
            "line_start IS NULL OR line_start >= 1",
            name="ck_analysis_finding_line_start_pos",
        ),
        CheckConstraint(
            "line_end IS NULL OR line_end >= 1",
            name="ck_analysis_finding_line_end_pos",
        ),
        CheckConstraint(
            "line_end IS NULL OR line_start IS NOT NULL",
            name="ck_analysis_finding_line_end_requires_start",
        ),
        CheckConstraint(
            "line_start IS NULL OR line_end IS NULL OR line_end >= line_start",
            name="ck_analysis_finding_line_order",
        ),
        Index("ix_findings_run_cat_sev", "analysis_run_id", "category", "severity"),
        Index("ix_findings_repo_cat_sev", "repository_id", "category", "severity"),
        Index("ix_findings_run_file_path", "analysis_run_id", "file_path"),
        Index("ix_findings_run_rule", "analysis_run_id", "rule_id"),
        Index("ix_findings_run_source", "analysis_run_id", "source"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    analysis_run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    rule_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[str] = mapped_column(String(16), nullable=False)

    file_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    line_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    line_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    symbol_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    remediation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        nullable=False,
    )

    analysis_run: Mapped[RepositoryAnalysisRun] = relationship(
        "RepositoryAnalysisRun",
        back_populates="findings",
        primaryjoin=(
            "and_(RepositoryAnalysisRun.id == AnalysisFinding.analysis_run_id, "
            "RepositoryAnalysisRun.repository_id == AnalysisFinding.repository_id)"
        ),
        foreign_keys="[AnalysisFinding.analysis_run_id, AnalysisFinding.repository_id]",
    )
