"""Phase 1 tests for M6 configuration, exceptions, additive ORM models, and schemas."""

import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.exceptions import (
    AnalysisConflictError,
    AnalysisExecutionError,
    AnalysisStaleError,
    InvalidGraphViewError,
    RepoMindError,
    RepositoryNotAnalyzedError,
)
from app.database.session import create_db_engine, create_session_factory, init_db
from app.main import create_app
from app.models.architecture import AnalysisFinding, RepositoryAnalysisRun
from app.models.code_analysis import RepositoryParseRun
from app.models.rag import QaMessage, QaSession
from app.models.repository import Repository, RepositoryFile
from app.schemas.architecture import (
    AnalysisCoverageSchema,
    AnalysisFindingItem,
    AnalysisSummaryResponse,
    AnalyzeRepositoryRequest,
    ArchitectureGraphQuery,
    ArchitectureGraphResponse,
    CategoryCountsSchema,
    GraphEdgeDataSchema,
    GraphEdgeSchema,
    GraphMetricsSchema,
    GraphNodeDataSchema,
    GraphNodeSchema,
    GraphPositionSchema,
    ScannerExecutionStatusSchema,
    ScoreBreakdownSchema,
    SeverityCountsSchema,
)


def _create_repo(
    id_: str,
    name: str,
) -> Repository:
    return Repository(
        id=id_,
        url=f"https://github.com/octocat/{name}",
        owner="octocat",
        name=name,
        status="completed",
    )


def _empty_coverage(
    *,
    total_repo_files: int = 0,
    fully_analyzed_files: int = 0,
    partially_analyzed_files: int = 0,
    unsupported_language_files: int = 0,
    skipped_files: int = 0,
    failed_files: int = 0,
    is_complete_coverage: bool = False,
    scanner_statuses: list[ScannerExecutionStatusSchema] | None = None,
) -> AnalysisCoverageSchema:
    analyzed = fully_analyzed_files + partially_analyzed_files
    ratio = (analyzed / total_repo_files) if total_repo_files > 0 else None
    return AnalysisCoverageSchema(
        total_repo_files=total_repo_files,
        fully_analyzed_files=fully_analyzed_files,
        partially_analyzed_files=partially_analyzed_files,
        unsupported_language_files=unsupported_language_files,
        skipped_files=skipped_files,
        failed_files=failed_files,
        coverage_ratio=ratio,
        is_complete_coverage=is_complete_coverage,
        scanner_statuses=scanner_statuses or [],
    )


def test_m6_configuration_defaults_and_bounds(tmp_path: Path) -> None:
    """M6 settings enforce safe defaults within M2 budgets and reject invalid bounds."""
    data_dir = tmp_path / "data"
    settings = Settings(environment="test", data_dir=data_dir)
    assert settings.analysis_enabled is True
    assert settings.analysis_ruff_enabled is True
    assert settings.analysis_ruff_timeout_seconds == 30
    assert settings.analysis_max_files == 1500
    assert settings.analysis_max_files <= settings.max_file_count
    assert settings.analysis_max_file_size_bytes == 524_288
    assert settings.analysis_max_file_size_bytes <= settings.max_single_file_size_bytes
    assert settings.analysis_max_total_source_bytes == 20_971_520
    assert settings.analysis_max_total_source_bytes <= settings.max_repo_size_bytes
    assert settings.analysis_max_findings == 500
    assert settings.analysis_max_tool_output_bytes == 1_048_576
    assert settings.analysis_hard_graph_max_nodes == 300
    assert settings.analysis_hard_graph_max_edges == 800
    assert settings.analysis_default_graph_max_nodes == 120
    assert settings.analysis_default_graph_max_edges == 350

    for bad_kwargs in (
        {"analysis_ruff_timeout_seconds": 4},
        {"analysis_ruff_timeout_seconds": 121},
        {"analysis_max_files": 0},
        {"analysis_max_file_size_bytes": 512},
        {"analysis_max_total_source_bytes": 1024},
        {"analysis_max_findings": 5},
        {"analysis_max_tool_output_bytes": 1024},
        {"analysis_hard_graph_max_nodes": 5},
        {"analysis_hard_graph_max_edges": 5},
        {"analysis_default_graph_max_nodes": 0},
        {"analysis_default_graph_max_edges": 0},
    ):
        with pytest.raises(ValidationError):
            Settings(environment="test", data_dir=data_dir, **bad_kwargs)


def test_m6_cross_field_resource_limits(tmp_path: Path) -> None:
    """M6 analysis budgets cannot exceed M2 ingestion caps or graph hard ceilings."""
    data_dir = tmp_path / "data"

    # Explicit overrides exceeding M2 limits must fail
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=data_dir,
            max_file_count=500,
            analysis_max_files=501,
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=data_dir,
            max_single_file_size_bytes=100_000,
            analysis_max_file_size_bytes=100_001,
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=data_dir,
            max_repo_size_mb=1,
            analysis_max_total_source_bytes=2 * 1024 * 1024,
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=data_dir,
            analysis_max_file_size_bytes=100_000,
            analysis_max_total_source_bytes=50_000,
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=data_dir,
            analysis_hard_graph_max_nodes=100,
            analysis_default_graph_max_nodes=101,
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=data_dir,
            analysis_hard_graph_max_edges=200,
            analysis_default_graph_max_edges=201,
        )

    # Lowering M2 limits without explicitly setting M6 preserves invariant via safe clamping
    clamped = Settings(environment="test", data_dir=data_dir, max_file_count=10)
    assert clamped.analysis_max_files == 10

    # Lease / heartbeat validation bounds
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            data_dir=data_dir,
            analysis_lease_seconds=15,
            analysis_heartbeat_interval_seconds=15,
        )
    clamped_hb = Settings(environment="test", data_dir=data_dir, analysis_lease_seconds=12)
    assert clamped_hb.analysis_heartbeat_interval_seconds < clamped_hb.analysis_lease_seconds


def test_m6_exception_status_codes_and_reserved_routes(tmp_path: Path) -> None:
    """M6 exceptions follow RepoMindError HTTP codes and Phase 4 routes stay unmounted."""
    expected = [
        (RepositoryNotAnalyzedError("not analyzed"), 409, "repository_not_analyzed"),
        (AnalysisConflictError("in progress"), 409, "analysis_in_progress"),
        (AnalysisStaleError("stale"), 409, "analysis_stale"),
        (AnalysisExecutionError("failed"), 500, "analysis_execution_failed"),
        (InvalidGraphViewError("invalid view"), 422, "invalid_graph_view"),
    ]
    for exc, status_code, error_code in expected:
        assert isinstance(exc, RepoMindError)
        assert exc.status_code == status_code
        assert exc.error_code == error_code

    app = create_app(settings=Settings(environment="test", data_dir=tmp_path / "data"))
    mounted_paths = set(app.openapi()["paths"].keys())
    assert "/api/repositories/{repository_id}/analysis/run" in mounted_paths
    assert "/api/repositories/{repository_id}/architecture/graph" in mounted_paths
    assert "/api/repositories/{repository_id}/analysis/summary" in mounted_paths
    assert "/api/repositories/{repository_id}/analysis/findings" in mounted_paths


def test_startup_performs_zero_network_subprocesses_or_ml_imports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """App creation performs no HTTP requests, subprocess execution, tool probes, or ML imports."""
    def forbid_call(*_args, **_kwargs):
        raise AssertionError("Startup must never run subprocesses, HTTP requests, or tool checks.")

    monkeypatch.setattr(httpx, "get", forbid_call)
    monkeypatch.setattr(httpx, "post", forbid_call)
    monkeypatch.setattr(httpx.Client, "request", forbid_call)
    monkeypatch.setattr(subprocess, "run", forbid_call)
    monkeypatch.setattr(subprocess, "Popen", forbid_call)
    monkeypatch.setattr(shutil, "which", forbid_call)

    before_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    app = create_app(settings=settings)
    assert app.state.settings.analysis_enabled is True
    after_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    assert after_ml == before_ml


def test_additive_db_init_isolation_constraints_and_cascades(tmp_path: Path) -> None:
    """M6 ORM tables preserve M1-M5 data, enforce generation/FK constraints, and cascade."""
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
        "repository_analysis_runs",
        "analysis_findings",
    }.issubset(table_names)

    finding_indexes = {idx["name"] for idx in inspect(engine).get_indexes("analysis_findings")}
    assert {
        "ix_findings_run_cat_sev",
        "ix_findings_repo_cat_sev",
        "ix_findings_run_file_path",
        "ix_findings_run_rule",
    }.issubset(finding_indexes)

    sf = create_session_factory(engine)
    with sf() as db:
        repo_a = _create_repo("repo-a", "repo-a")
        repo_b = _create_repo("repo-b", "repo-b")
        db.add_all([repo_a, repo_b])
        db.flush()

        db.add(
            RepositoryFile(
                repository_id="repo-a",
                path="app/main.py",
                name="main.py",
                extension=".py",
                language="Python",
                size_bytes=128,
                line_count=10,
                is_important=True,
                sha256="a" * 64,
            )
        )
        parse_a = RepositoryParseRun(
            id="parse-a",
            repository_id="repo-a",
            status="completed",
            parsed_files_count=1,
        )
        qa_a = QaSession(id="qa-a", repository_id="repo-a", title="Existing M5 session")
        db.add_all([parse_a, qa_a])
        db.flush()
        db.add(
            QaMessage(
                session_id="qa-a",
                repository_id="repo-a",
                turn_index=0,
                role="user",
                content="Existing M5 question",
            )
        )
        db.commit()

        # Additive re-init must preserve existing M1-M5 rows intact
        init_db(engine)
        assert db.get(RepositoryParseRun, "parse-a") is not None
        assert db.get(QaSession, "qa-a") is not None

        # Run 1 completed & active (with partial/nullable scores supported)
        run_1 = RepositoryAnalysisRun(
            id="run-1",
            repository_id="repo-a",
            parse_run_id="parse-a",
            repo_fingerprint="f" * 64,
            analyzer_version="1.0.0",
            config_fingerprint="c" * 64,
            status="completed",
            is_active=True,
            health_score=84.5,
            architecture_score=90.0,
            maintainability_score=80.0,
            security_score=None,
        )
        run_b = RepositoryAnalysisRun(
            id="run-b",
            repository_id="repo-b",
            repo_fingerprint="b" * 64,
            analyzer_version="1.0.0",
            config_fingerprint="c" * 64,
            status="running",
            is_active=False,
        )
        db.add_all([run_1, run_b])
        db.flush()

        finding_a = AnalysisFinding(
            analysis_run_id="run-1",
            repository_id="repo-a",
            rule_id="SEC001",
            source="ast_security",
            category="security",
            severity="medium",
            confidence="medium",
            file_path="app/main.py",
            line_start=4,
            line_end=5,
            symbol_name="run_cmd",
            title="Potential subprocess shell execution",
            description="Static AST inspection detected shell=True keyword usage.",
            remediation="Pass an explicit argument list with shell=False.",
            evidence_json='{"redacted": false}',
        )
        db.add(finding_a)
        db.commit()

        # Duplicate active analysis rejection on repo-a
        dup_active = RepositoryAnalysisRun(
            id="run-dup-active",
            repository_id="repo-a",
            repo_fingerprint="f" * 64,
            analyzer_version="1.0.0",
            config_fingerprint="c" * 64,
            status="completed",
            is_active=True,
        )
        db.add(dup_active)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Non-completed run cannot be marked active
        bad_active_failed = RepositoryAnalysisRun(
            id="run-bad-active",
            repository_id="repo-a",
            repo_fingerprint="f" * 64,
            analyzer_version="1.0.0",
            config_fingerprint="c" * 64,
            status="failed",
            is_active=True,
        )
        db.add(bad_active_failed)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # In-flight run 2 allowed alongside active run 1; duplicate in-flight rejected
        run_2 = RepositoryAnalysisRun(
            id="run-2",
            repository_id="repo-a",
            parse_run_id="parse-a",
            repo_fingerprint="1" * 64,
            analyzer_version="1.0.0",
            config_fingerprint="c" * 64,
            status="pending",
            is_active=False,
        )
        db.add(run_2)
        db.commit()

        run_3_inflight = RepositoryAnalysisRun(
            id="run-3",
            repository_id="repo-a",
            repo_fingerprint="2" * 64,
            analyzer_version="1.0.0",
            config_fingerprint="c" * 64,
            status="running",
            is_active=False,
        )
        db.add(run_3_inflight)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Failed re-analysis preserves previous active successful run 1 and its findings
        loaded_run_2 = db.get(RepositoryAnalysisRun, "run-2")
        assert loaded_run_2 is not None
        loaded_run_2.status = "running"
        db.commit()
        loaded_run_2.status = "failed"
        loaded_run_2.is_active = False
        loaded_run_2.error_code = "analysis_execution_failed"
        loaded_run_2.error_message = "Isolated scanner timed out."
        db.commit()

        preserved_active = db.scalar(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == "repo-a",
                RepositoryAnalysisRun.is_active.is_(True),
            )
        )
        assert preserved_active is not None
        assert preserved_active.id == "run-1"
        assert preserved_active.health_score == 84.5
        assert len(preserved_active.findings) == 1

        # Composite FK prevents cross-repository finding association (run-1 under repo-b)
        cross_repo_finding = AnalysisFinding(
            analysis_run_id="run-1",
            repository_id="repo-b",
            rule_id="QUAL001",
            source="ast_quality",
            category="quality",
            severity="low",
            confidence="high",
            file_path="other.py",
            line_start=1,
            line_end=1,
            title="High cyclomatic complexity",
            description="Function branches exceed recommended threshold.",
            remediation="Split helper functions.",
        )
        db.add(cross_repo_finding)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Deleting repo-a cascades to its analysis runs and findings without touching repo-b
        db.delete(db.get(Repository, "repo-a"))
        db.commit()
        assert db.get(RepositoryAnalysisRun, "run-1") is None
        assert db.get(RepositoryAnalysisRun, "run-2") is None
        assert db.scalars(
            select(AnalysisFinding).where(AnalysisFinding.repository_id == "repo-a")
        ).all() == []
        assert db.get(RepositoryAnalysisRun, "run-b") is not None

    engine.dispose()


def test_nullable_scores_and_incomplete_coverage_contracts() -> None:
    """Missing/zero-coverage/incomplete runs cannot silently report a 100.0 health score."""
    req = AnalyzeRepositoryRequest()
    assert req.force_reanalyze is False
    assert req.include_ruff is True

    # Zero analyzed files must keep health_score as None
    empty_cov = _empty_coverage(total_repo_files=5, unsupported_language_files=5)
    valid_null_summary = AnalysisSummaryResponse(
        repository_id="repo-1",
        analysis_run_id="run-1",
        parse_run_id="parse-1",
        status="completed",
        is_active=True,
        is_stale=False,
        repo_fingerprint="a" * 64,
        analyzer_version="1.0.0",
        config_fingerprint="b" * 64,
        scores=ScoreBreakdownSchema(
            health_score=None,
            is_complete_score=False,
            insufficient_evidence_reason="No supported source files were analyzed.",
            methodology_summary="Weighted static analysis scoring requires >= 1 analyzed file.",
        ),
        severity_counts=SeverityCountsSchema(),
        category_counts=CategoryCountsSchema(),
        coverage=empty_cov,
    )
    assert valid_null_summary.scores.health_score is None

    with pytest.raises(ValidationError):
        AnalysisSummaryResponse(
            repository_id="repo-1",
            analysis_run_id="run-1",
            parse_run_id="parse-1",
            status="completed",
            is_active=True,
            is_stale=False,
            repo_fingerprint="a" * 64,
            analyzer_version="1.0.0",
            config_fingerprint="b" * 64,
            scores=ScoreBreakdownSchema(
                health_score=100.0,
                is_complete_score=False,
                insufficient_evidence_reason="No supported files.",
                methodology_summary="Test summary.",
            ),
            severity_counts=SeverityCountsSchema(),
            category_counts=CategoryCountsSchema(),
            coverage=empty_cov,
        )

    # Unavailable Ruff scanner (AST-only fallback) forbids marking coverage as complete
    fallback_scanner = ScannerExecutionStatusSchema(
        scanner="ruff",
        status="unavailable",
        files_scanned=0,
        findings_count=0,
        detail="Ruff unavailable; AST-only fallback executed.",
    )
    with pytest.raises(ValidationError):
        _empty_coverage(
            total_repo_files=2,
            fully_analyzed_files=2,
            is_complete_coverage=True,
            scanner_statuses=[fallback_scanner],
        )


def test_graph_size_validation_and_symbol_focus_path_requirement() -> None:
    """Graph contracts require focus_path for symbol views, enforce bounds, and check edges."""
    # Symbol view requires focus_path
    with pytest.raises(ValidationError):
        ArchitectureGraphQuery(view="symbol")
    with pytest.raises(ValidationError):
        ArchitectureGraphQuery(view="symbol", focus_path="   ")
    with pytest.raises(ValidationError):
        ArchitectureGraphQuery(view="symbol", focus_path="../secret.py")
    with pytest.raises(ValidationError):
        ArchitectureGraphQuery(view="symbol", focus_path="/abs/path.py")

    valid_symbol_query = ArchitectureGraphQuery(view="symbol", focus_path="src/app.py")
    assert valid_symbol_query.focus_path == "src/app.py"

    # Bound checks
    with pytest.raises(ValidationError):
        ArchitectureGraphQuery(max_nodes=0)
    with pytest.raises(ValidationError):
        ArchitectureGraphQuery(max_nodes=1001)
    with pytest.raises(ValidationError):
        ArchitectureGraphQuery(max_edges=0)
    with pytest.raises(ValidationError):
        ArchitectureGraphQuery(max_edges=3001)

    file_node = GraphNodeSchema(
        id="file:src/app.py",
        type="file",
        label="app.py",
        position=GraphPositionSchema(x=0.0, y=0.0),
        data=GraphNodeDataSchema(file_path="src/app.py", language="Python", line_count=40),
    )
    sym_node = GraphNodeSchema(
        id="sym:src/app.py:main",
        type="symbol",
        label="main()",
        position=GraphPositionSchema(x=240.0, y=0.0),
        data=GraphNodeDataSchema(
            file_path="src/app.py",
            symbol_kind="function",
            line_start=10,
            line_end=25,
        ),
    )
    containment_edge = GraphEdgeSchema(
        id="edge:contains:1",
        source="file:src/app.py",
        target="sym:src/app.py:main",
        type="contains_symbol",
        relationship_kind="containment",
        data=GraphEdgeDataSchema(weight=1, is_cycle=False),
    )

    resp = ArchitectureGraphResponse(
        repository_id="repo-1",
        parse_run_id="parse-1",
        view="symbol",
        focus_path="src/app.py",
        nodes=[file_node, sym_node],
        edges=[containment_edge],
        metrics=GraphMetricsSchema(
            full_node_count=10,
            full_edge_count=15,
            full_file_count=3,
            full_package_count=1,
            returned_node_count=2,
            returned_edge_count=1,
        ),
        truncated=True,
        truncation_reason="Scoped to focus_path 'src/app.py'.",
        coverage=_empty_coverage(total_repo_files=3, fully_analyzed_files=3),
    )
    assert resp.metrics.returned_node_count == 2

    # Containment edge cannot masquerade as dependency or cycle edge
    with pytest.raises(ValidationError):
        GraphEdgeSchema(
            id="edge:bad",
            source="file:src/app.py",
            target="sym:src/app.py:main",
            type="contains_symbol",
            relationship_kind="dependency",
        )

    # Response in symbol view without focus_path fails
    with pytest.raises(ValidationError):
        ArchitectureGraphResponse(
            repository_id="repo-1",
            parse_run_id="parse-1",
            view="symbol",
            focus_path=None,
            nodes=[file_node],
            edges=[],
            metrics=GraphMetricsSchema(
                full_node_count=1,
                full_edge_count=0,
                full_file_count=1,
                full_package_count=1,
                returned_node_count=1,
                returned_edge_count=0,
            ),
            coverage=_empty_coverage(total_repo_files=1, fully_analyzed_files=1),
        )


def test_finding_severity_confidence_and_line_range_validation() -> None:
    """Finding items enforce valid enums, repo-relative paths, and consistent line ranges."""
    valid = AnalysisFindingItem(
        id=1,
        rule_id="SEC_EVAL",
        source="ast_security",
        category="security",
        severity="high",
        confidence="medium",
        file_path="src/evaluator.py",
        line_start=12,
        line_end=12,
        symbol_name="parse_expr",
        title="Potential dynamic code evaluation",
        description="Potential security finding: eval() call detected on non-literal argument.",
        remediation="Replace eval() with ast.literal_eval() or an explicit parser.",
    )
    assert valid.file_path == "src/evaluator.py"

    with pytest.raises(ValidationError):
        AnalysisFindingItem(
            id=2,
            rule_id="SEC_EVAL",
            source="ast_security",
            category="security",
            severity="urgent",  # type: ignore[arg-type]
            confidence="medium",
            file_path="src/evaluator.py",
            line_start=1,
            title="Bad severity",
            description="Invalid severity.",
            remediation="N/A",
        )

    with pytest.raises(ValidationError):
        AnalysisFindingItem(
            id=3,
            rule_id="SEC_EVAL",
            source="ast_security",
            category="security",
            severity="medium",
            confidence="certain",  # type: ignore[arg-type]
            file_path="src/evaluator.py",
            line_start=1,
            title="Bad confidence",
            description="Invalid confidence.",
            remediation="N/A",
        )

    with pytest.raises(ValidationError):
        AnalysisFindingItem(
            id=4,
            rule_id="QUAL001",
            source="ast_quality",
            category="quality",
            severity="low",
            confidence="high",
            file_path="src/evaluator.py",
            line_start=20,
            line_end=10,
            title="Inverted line range",
            description="line_end < line_start.",
            remediation="Fix line range.",
        )

    with pytest.raises(ValidationError):
        AnalysisFindingItem(
            id=5,
            rule_id="QUAL001",
            source="ast_quality",
            category="quality",
            severity="low",
            confidence="high",
            file_path="../../etc/passwd",
            line_start=1,
            title="Traversal path",
            description="Unsafe path.",
            remediation="Fix path.",
        )


def test_pre_lease_migration_upgrade_and_concurrent_sqlite_init(tmp_path: Path) -> None:
    """Concurrent init_db / _ensure_m6_lease_columns safely upgrades pre-lease SQLite DBs."""
    import threading

    from sqlalchemy import text

    from app.database.session import _ensure_m6_lease_columns
    from app.services.architecture_analysis_service import recover_interrupted_analysis_runs

    settings = Settings(environment="test", data_dir=tmp_path / "data")
    base_engine = create_db_engine(settings.resolved_database_url)
    init_db(base_engine)

    # Seed M1-M5 repo & parse run, then recreate repository_analysis_runs WITHOUT lease columns
    sf = create_session_factory(base_engine)
    with sf() as db:
        db.add(_create_repo("repo-mig", "repo-mig"))
        db.flush()
        db.add(
            RepositoryParseRun(
                id="parse-mig",
                repository_id="repo-mig",
                status="completed",
                parsed_files_count=1,
            )
        )
        db.commit()

    with base_engine.begin() as conn:
        conn.execute(text("DROP TABLE analysis_findings"))
        conn.execute(text("DROP TABLE repository_analysis_runs"))
        conn.execute(
            text(
                """
                CREATE TABLE repository_analysis_runs (
                    id VARCHAR(36) PRIMARY KEY NOT NULL,
                    repository_id VARCHAR(36) NOT NULL,
                    parse_run_id VARCHAR(36),
                    repo_fingerprint VARCHAR(64) NOT NULL,
                    analyzer_version VARCHAR(32) NOT NULL,
                    config_fingerprint VARCHAR(64) NOT NULL,
                    tool_versions_json TEXT NOT NULL DEFAULT '{}',
                    status VARCHAR(32) NOT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT 0,
                    created_at DATETIME NOT NULL,
                    started_at DATETIME,
                    completed_at DATETIME,
                    activated_at DATETIME,
                    graph_total_nodes INTEGER NOT NULL DEFAULT 0,
                    graph_total_edges INTEGER NOT NULL DEFAULT 0,
                    graph_module_count INTEGER NOT NULL DEFAULT 0,
                    graph_package_count INTEGER NOT NULL DEFAULT 0,
                    circular_dependency_count INTEGER NOT NULL DEFAULT 0,
                    scc_group_count INTEGER NOT NULL DEFAULT 0,
                    graph_metrics_json TEXT NOT NULL DEFAULT '{}',
                    findings_total INTEGER NOT NULL DEFAULT 0,
                    critical_count INTEGER NOT NULL DEFAULT 0,
                    high_count INTEGER NOT NULL DEFAULT 0,
                    medium_count INTEGER NOT NULL DEFAULT 0,
                    low_count INTEGER NOT NULL DEFAULT 0,
                    info_count INTEGER NOT NULL DEFAULT 0,
                    architecture_findings_count INTEGER NOT NULL DEFAULT 0,
                    quality_findings_count INTEGER NOT NULL DEFAULT 0,
                    security_findings_count INTEGER NOT NULL DEFAULT 0,
                    findings_truncated BOOLEAN NOT NULL DEFAULT 0,
                    cycles_truncated BOOLEAN NOT NULL DEFAULT 0,
                    tool_output_truncated BOOLEAN NOT NULL DEFAULT 0,
                    total_repo_files INTEGER NOT NULL DEFAULT 0,
                    fully_analyzed_files INTEGER NOT NULL DEFAULT 0,
                    partially_analyzed_files INTEGER NOT NULL DEFAULT 0,
                    unsupported_language_files INTEGER NOT NULL DEFAULT 0,
                    skipped_files INTEGER NOT NULL DEFAULT 0,
                    failed_files INTEGER NOT NULL DEFAULT 0,
                    coverage_ratio FLOAT,
                    coverage_json TEXT NOT NULL DEFAULT '{}',
                    scanner_statuses_json TEXT NOT NULL DEFAULT '{}',
                    health_score FLOAT,
                    architecture_score FLOAT,
                    maintainability_score FLOAT,
                    security_score FLOAT,
                    score_breakdown_json TEXT NOT NULL DEFAULT '{}',
                    error_code VARCHAR(64),
                    error_message TEXT,
                    CONSTRAINT uq_analysis_run_id_repo UNIQUE (id, repository_id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO repository_analysis_runs (
                    id, repository_id, parse_run_id, repo_fingerprint, analyzer_version,
                    config_fingerprint, status, is_active, created_at
                ) VALUES
                ('legacy-active', 'repo-mig', 'parse-mig', 'f', '1.0.0', 'c',
                 'completed', 1, '2026-01-01 00:00:00'),
                ('legacy-inflight', 'repo-mig', 'parse-mig', 'f', '1.0.0', 'c',
                 'running', 0, '2026-01-01 00:05:00')
                """
            )
        )
    base_engine.dispose()

    # Race 6 independent engines calling init_db & _ensure_m6_lease_columns concurrently
    worker_count = 6
    barrier = threading.Barrier(worker_count)
    errors: list[Exception] = []
    err_lock = threading.Lock()

    def _race_init(idx: int) -> None:
        eng = create_db_engine(settings.resolved_database_url)
        try:
            barrier.wait(timeout=5.0)
            if idx % 2 == 0:
                init_db(eng)
            else:
                _ensure_m6_lease_columns(eng)
                init_db(eng)
        except Exception as exc:  # pragma: no cover - captured for assertion
            with err_lock:
                errors.append(exc)
        finally:
            eng.dispose()

    threads = [threading.Thread(target=_race_init, args=(i,)) for i in range(worker_count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)

    assert errors == []

    # Verify idempotent repeat init_db, upgraded columns/indexes, preserved data & legacy recovery
    verify_engine = create_db_engine(settings.resolved_database_url)
    init_db(verify_engine)
    cols = {col["name"] for col in inspect(verify_engine).get_columns("repository_analysis_runs")}
    assert {"owner_token", "heartbeat_at", "lease_expires_at"}.issubset(cols)
    idxs = {idx["name"] for idx in inspect(verify_engine).get_indexes("repository_analysis_runs")}
    assert {
        "ix_repository_analysis_runs_owner_token",
        "ix_repository_analysis_runs_lease_expires_at",
    }.issubset(idxs)

    with create_session_factory(verify_engine)() as verify_db:
        recovered = recover_interrupted_analysis_runs(verify_db, settings)
        assert recovered == 1
        active_legacy = verify_db.get(RepositoryAnalysisRun, "legacy-active")
        inflight_legacy = verify_db.get(RepositoryAnalysisRun, "legacy-inflight")
        assert active_legacy is not None and active_legacy.is_active is True
        assert inflight_legacy is not None and inflight_legacy.status == "failed"
        assert verify_db.get(RepositoryParseRun, "parse-mig") is not None

    verify_engine.dispose()
