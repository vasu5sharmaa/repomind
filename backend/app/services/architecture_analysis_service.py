"""Analysis orchestration service, generation lifecycle, recovery, and queries (M6 Phase 4)."""

import hashlib
import inspect
import json
import logging
import threading
import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.analyzers.architecture_graph import (
    HIGH_FAN_IN_THRESHOLD,
    HIGH_FAN_OUT_THRESHOLD,
    ArchitectureAnalysisResult,
    ArchitectureFindingDraft,
    build_architecture_graph,
    load_architecture_graph_from_db,
)
from app.analyzers.health_scorer import (
    SCORING_ALGORITHM_VERSION,
    compute_health_scores,
)
from app.analyzers.quality_security_analyzer import (
    AST_RULE_CATALOG,
    AnalysisFindingDraft,
    analyze_snapshot_ast,
    normalize_and_limit_findings,
)
from app.analyzers.ruff_runner import (
    RuffRunResult,
    RuffToolIdentity,
    probe_trusted_ruff_identity,
    run_ruff_on_snapshot,
)
from app.analyzers.source_snapshot import (
    SourceSnapshot,
    collect_source_snapshot,
    verify_snapshot_unchanged,
)
from app.core.concurrency import HeavyJobLimiter
from app.core.config import Settings
from app.core.exceptions import (
    AnalysisConflictError,
    AnalysisExecutionError,
    AnalysisStaleError,
    InvalidGraphViewError,
    RepoMindError,
    RepositoryNotAnalyzedError,
    RepositoryNotFoundError,
    RepositoryNotParsedError,
    RepositorySecurityError,
)
from app.models.architecture import AnalysisFinding, RepositoryAnalysisRun
from app.models.code_analysis import CodeDependency, ParsedFile, RepositoryParseRun
from app.models.repository import Repository, RepositoryFile
from app.schemas.architecture import (
    NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER,
    AnalysisCoverageSchema,
    AnalysisFindingItem,
    AnalysisFindingsResponse,
    AnalysisSummaryResponse,
    AnalyzeRepositoryResponse,
    ArchitectureGraphQuery,
    ArchitectureGraphResponse,
    CategoryCountsSchema,
    FindingEvidenceSchema,
    ScannerExecutionStatusSchema,
    ScoreBreakdownSchema,
    SeverityCountsSchema,
)
from app.services.indexing_service import (
    _sanitize_index_error_message,
    compute_repo_fingerprint,
)

logger = logging.getLogger(__name__)

ANALYZER_VERSION = "1.0.0"
MAX_HISTORICAL_INACTIVE_RUNS = 5

_VALID_CATEGORIES: frozenset[str] = frozenset({"architecture", "quality", "security"})
_VALID_SEVERITIES: frozenset[str] = frozenset({"critical", "high", "medium", "low", "info"})
_VALID_SOURCES: frozenset[str] = frozenset({"architecture", "ast_quality", "ast_security", "ruff"})


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _compute_config_fingerprint(
    settings: Settings,
    *,
    include_ruff: bool,
    ruff_identity_key: str,
) -> str:
    """Compute canonical configuration fingerprint covering settings, mode, and tool identity."""
    payload = {
        "analyzer_version": ANALYZER_VERSION,
        "scoring_version": SCORING_ALGORITHM_VERSION,
        "ast_rule_count": len(AST_RULE_CATALOG),
        "high_fan_out_threshold": HIGH_FAN_OUT_THRESHOLD,
        "high_fan_in_threshold": HIGH_FAN_IN_THRESHOLD,
        "analysis_ruff_enabled": bool(settings.analysis_ruff_enabled),
        "include_ruff_effective": bool(settings.analysis_ruff_enabled and include_ruff),
        "ruff_tool_identity": ruff_identity_key,
        "analysis_ruff_timeout_seconds": settings.analysis_ruff_timeout_seconds,
        "analysis_max_files": settings.analysis_max_files,
        "analysis_max_file_size_bytes": settings.analysis_max_file_size_bytes,
        "analysis_max_total_source_bytes": settings.analysis_max_total_source_bytes,
        "analysis_max_findings": settings.analysis_max_findings,
        "analysis_max_tool_output_bytes": settings.analysis_max_tool_output_bytes,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _ast_only_ruff_identity_key(settings: Settings) -> str:
    return "excluded_by_request" if settings.analysis_ruff_enabled else "disabled"


def _arch_draft_to_finding(draft: ArchitectureFindingDraft) -> AnalysisFindingDraft:
    return AnalysisFindingDraft(
        rule_id=draft.rule_id,
        source=draft.source,
        category=draft.category,
        severity=draft.severity,
        confidence=draft.confidence,
        file_path=draft.file_path,
        line_start=draft.line_start,
        line_end=draft.line_end,
        symbol_name=draft.symbol_name,
        title=draft.title,
        description=draft.description,
        remediation=draft.remediation,
        evidence=draft.evidence,
    )


def _build_severity_counts(findings: Sequence[AnalysisFindingDraft]) -> SeverityCountsSchema:
    counts = defaultdict(int)
    for item in findings:
        counts[item.severity] += 1
    total = len(findings)
    return SeverityCountsSchema(
        critical=counts["critical"],
        high=counts["high"],
        medium=counts["medium"],
        low=counts["low"],
        info=counts["info"],
        total=total,
    )


def _build_category_counts(findings: Sequence[AnalysisFindingDraft]) -> CategoryCountsSchema:
    counts = defaultdict(int)
    for item in findings:
        counts[item.category] += 1
    total = len(findings)
    return CategoryCountsSchema(
        architecture=counts["architecture"],
        quality=counts["quality"],
        security=counts["security"],
        total=total,
    )


def _sanitize_evidence_json(evidence: dict[str, object]) -> str:
    """Clamp and serialize bounded redacted evidence metadata cleanly for SQLite storage."""
    raw_snippet = evidence.get("snippet")
    snippet = str(raw_snippet)[:400] if isinstance(raw_snippet, str) else None
    redacted = bool(evidence.get("redacted", False))
    raw_tags = evidence.get("context_tags")
    context_tags = (
        [str(t)[:64] for t in raw_tags if isinstance(t, str) and t.strip()][:10]
        if isinstance(raw_tags, list)
        else []
    )
    raw_meta = evidence.get("metadata")
    metadata: dict[str, str | int | float | bool] = {}
    if isinstance(raw_meta, dict):
        for k, v in list(raw_meta.items())[:10]:
            key = str(k)[:64]
            if isinstance(v, (bool, int, float)):
                metadata[key] = v
            elif isinstance(v, str):
                metadata[key] = v[:200]
            elif v is not None:
                metadata[key] = str(v)[:200]

    bounded = FindingEvidenceSchema(
        snippet=snippet,
        redacted=redacted,
        context_tags=context_tags,
        metadata=metadata,
    )
    return bounded.model_dump_json()


def _reconcile_service_coverage(
    *,
    snapshot: SourceSnapshot,
    ast_failed_files: Sequence[str],
    m3_scanner_status: ScannerExecutionStatusSchema,
    ast_statuses: Sequence[ScannerExecutionStatusSchema],
    ruff_status: ScannerExecutionStatusSchema,
    findings_truncated: bool,
    metrics_incomplete: bool,
) -> AnalysisCoverageSchema:
    """Reconcile full repository file inventory across snapshot, M3 graph, AST, and Ruff."""
    total_files = snapshot.total_repo_files
    ast_ok_count = max(0, snapshot.analyzed_files_count - len(ast_failed_files))
    failed_total = snapshot.failed_files_count + len(ast_failed_files)
    unsupported = snapshot.unsupported_files_count
    skipped = snapshot.skipped_files_count

    ruff_complete = ruff_status.status == "completed" and not ruff_status.truncated
    ast_clean = len(ast_failed_files) == 0 and all(s.status == "completed" for s in ast_statuses)

    if ruff_complete and ast_clean and not metrics_incomplete:
        fully_analyzed = ast_ok_count
        partially_analyzed = 0
    else:
        fully_analyzed = 0
        partially_analyzed = ast_ok_count

    covered = fully_analyzed + partially_analyzed
    ratio = (covered / total_files) if total_files > 0 else None

    truncation_reasons = list(snapshot.truncation_reasons)
    if metrics_incomplete:
        truncation_reasons.append(
            "Architecture dependency loading hit configured cap; metrics may be incomplete."
        )
    if ruff_status.truncated and ruff_status.detail:
        truncation_reasons.append(ruff_status.detail)
    if findings_truncated:
        truncation_reasons.append("Retained findings capped at analysis_max_findings.")

    all_scanners = [m3_scanner_status, *ast_statuses, ruff_status]
    any_scanner_incomplete = any(
        s.status in {"partial", "disabled", "unavailable", "failed"} for s in all_scanners
    )

    is_complete = (
        total_files > 0
        and fully_analyzed == total_files
        and partially_analyzed == 0
        and unsupported == 0
        and skipped == 0
        and failed_total == 0
        and not any_scanner_incomplete
        and not truncation_reasons
    )

    return AnalysisCoverageSchema(
        total_repo_files=total_files,
        fully_analyzed_files=fully_analyzed,
        partially_analyzed_files=partially_analyzed,
        unsupported_language_files=unsupported,
        skipped_files=skipped,
        failed_files=failed_total,
        coverage_ratio=round(ratio, 4) if ratio is not None else None,
        is_complete_coverage=is_complete,
        scanner_statuses=all_scanners,
        truncated=bool(truncation_reasons),
        truncation_reasons=truncation_reasons[:20],
    )


def recover_interrupted_analysis_runs(
    db: Session,
    settings: Settings,
    *,
    now_fn: Callable[[], datetime] = _utc_now,
) -> int:
    """Recover only in-flight runs whose lease has expired or that lack an unexpired lease.

    Never recovers an active run solely due to elapsed `started_at` time while its lease
    remains valid. Performs atomic conditional UPDATEs so concurrent recovery calls race safely.
    """
    _ = settings
    current_now = _as_utc(now_fn())
    candidates = list(
        db.scalars(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.status.in_(("pending", "running"))
            )
        ).all()
    )
    recovered = 0
    for run in candidates:
        owner_pred = (
            RepositoryAnalysisRun.owner_token.is_(None)
            if run.owner_token is None
            else RepositoryAnalysisRun.owner_token == run.owner_token
        )
        res = db.execute(
            update(RepositoryAnalysisRun)
            .execution_options(synchronize_session=False)
            .where(
                RepositoryAnalysisRun.id == run.id,
                RepositoryAnalysisRun.repository_id == run.repository_id,
                RepositoryAnalysisRun.status == run.status,
                owner_pred,
                or_(
                    RepositoryAnalysisRun.lease_expires_at.is_(None),
                    RepositoryAnalysisRun.lease_expires_at <= current_now,
                ),
            )
            .values(
                status="failed",
                is_active=False,
                completed_at=current_now,
                lease_expires_at=None,
                error_code="analysis_lease_expired",
                error_message="Interrupted in-flight analysis recovered after lease expiration.",
            )
        )
        if (res.rowcount or 0) == 1:
            db.execute(
                delete(AnalysisFinding)
                .execution_options(synchronize_session=False)
                .where(AnalysisFinding.analysis_run_id == run.id)
            )
            recovered += 1

    if recovered:
        db.commit()
        db.expire_all()
    return recovered


class ArchitectureAnalysisService:
    """Coordinates generation-based static architecture, quality, and security analysis.

    Multi-instance note: Lease renewal and fenced conditional updates prevent stale activation
    or overwriting runs recovered by another instance, though lease expiration alone cannot
    immediately kill a paused OS thread in another worker until it reaches its next check.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        graph_builder: Callable[..., ArchitectureAnalysisResult] = build_architecture_graph,
        graph_db_loader: Callable[
            ..., ArchitectureAnalysisResult
        ] = load_architecture_graph_from_db,
        snapshot_collector: Callable[..., SourceSnapshot] = collect_source_snapshot,
        snapshot_verifier: Callable[..., Path] = verify_snapshot_unchanged,
        ast_analyzer: Callable[..., object] = analyze_snapshot_ast,
        ruff_runner: Callable[..., RuffRunResult] = run_ruff_on_snapshot,
        tool_probe: Callable[..., RuffToolIdentity] | None = None,
        health_scorer: Callable[..., ScoreBreakdownSchema] = compute_health_scores,
        now_fn: Callable[[], datetime] = _utc_now,
        job_limiter: HeavyJobLimiter | None = None,
    ) -> None:
        self.settings = settings
        self._graph_builder = graph_builder
        self._graph_db_loader = graph_db_loader
        self._snapshot_collector = snapshot_collector
        self._snapshot_verifier = snapshot_verifier
        self._ast_analyzer = ast_analyzer
        self._ruff_runner = ruff_runner
        self._tool_probe = tool_probe
        self._health_scorer = health_scorer
        self._now_fn = now_fn
        self.job_limiter = job_limiter

    def _acquire_job_slot(self, operation: str):
        if self.job_limiter is None:
            return nullcontext()
        return self.job_limiter.acquire_slot(operation=operation)

    def _resolve_tool_identity(self, *, repo_root: Path | None) -> RuffToolIdentity:
        if not self.settings.analysis_ruff_enabled:
            return RuffToolIdentity(
                available=False,
                status="disabled",
                version=None,
                executable_path=None,
                identity_key="disabled",
            )
        if self._tool_probe is not None:
            return self._tool_probe(self.settings, repo_root=repo_root)
        if self._ruff_runner is run_ruff_on_snapshot:
            return probe_trusted_ruff_identity(self.settings, repo_root=repo_root)
        return RuffToolIdentity(
            available=True,
            status="available",
            version="custom",
            executable_path=None,
            identity_key="available:custom",
        )

    def _invoke_ruff(
        self,
        snapshot: SourceSnapshot,
        *,
        settings: Settings,
        repo_root: Path,
        tool_identity: RuffToolIdentity | None,
        should_abort: Callable[[], bool],
    ) -> RuffRunResult:
        params = inspect.signature(self._ruff_runner).parameters
        kwargs: dict[str, object] = {
            "settings": settings,
            "repo_root": repo_root,
        }
        if "tool_identity" in params:
            kwargs["tool_identity"] = tool_identity
        if "should_abort" in params:
            kwargs["should_abort"] = should_abort
        return self._ruff_runner(snapshot, **kwargs)  # type: ignore[arg-type]

    def _get_completed_repository(self, db: Session, repository_id: str) -> Repository:
        repository = db.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")
        if repository.status != "completed" or not repository.local_path:
            raise RepoMindError(
                f"Repository '{repository_id}' is not ready for static analysis "
                f"(status='{repository.status}').",
                status_code=409,
                error_code="repository_not_ready",
            )
        return repository

    def _get_completed_parse_run(self, db: Session, repository_id: str) -> RepositoryParseRun:
        parse_run = db.scalar(
            select(RepositoryParseRun).where(
                RepositoryParseRun.repository_id == repository_id,
                RepositoryParseRun.status == "completed",
            )
        )
        if parse_run is None:
            raise RepositoryNotParsedError(
                f"Repository '{repository_id}' has not been parsed yet. "
                f"Trigger parsing via POST /api/repositories/{repository_id}/parse."
            )
        if parse_run.repository_id != repository_id:
            raise RepositorySecurityError("Parse run belongs to a different repository.")
        return parse_run

    def _is_run_stale(
        self,
        db: Session,
        run: RepositoryAnalysisRun,
        *,
        repository_id: str,
        requested_include_ruff: bool | None = None,
        repo_root: Path | None = None,
    ) -> bool:
        """Evaluate whether active analysis matches files, parse run, config, and tool identity."""
        parse_run = db.scalar(
            select(RepositoryParseRun).where(
                RepositoryParseRun.repository_id == repository_id,
                RepositoryParseRun.status == "completed",
            )
        )
        if parse_run is None or run.parse_run_id != parse_run.id:
            return True

        repo_files = list(
            db.scalars(
                select(RepositoryFile)
                .where(RepositoryFile.repository_id == repository_id)
                .order_by(RepositoryFile.path.asc())
            ).all()
        )
        if compute_repo_fingerprint(repo_files) != run.repo_fingerprint:
            return True

        if run.analyzer_version != ANALYZER_VERSION:
            return True

        ast_only_fp = _compute_config_fingerprint(
            self.settings,
            include_ruff=False,
            ruff_identity_key=_ast_only_ruff_identity_key(self.settings),
        )
        if requested_include_ruff is False:
            return run.config_fingerprint != ast_only_fp

        # AST-only runs intentionally omit Ruff and stay fresh on GET unless server disabled Ruff.
        if requested_include_ruff is None and run.config_fingerprint == ast_only_fp:
            return False

        if not self.settings.analysis_ruff_enabled:
            return True

        try:
            tool_versions = json.loads(run.tool_versions_json or "{}")
        except ValueError:
            return True
        if isinstance(tool_versions, dict) and tool_versions.get("ruff_status") == "unknown":
            return True

        resolved_root = repo_root
        if resolved_root is None:
            repo_obj = db.get(Repository, repository_id)
            if repo_obj is not None and repo_obj.local_path:
                resolved_root = Path(repo_obj.local_path).resolve()

        identity = self._resolve_tool_identity(repo_root=resolved_root)
        if identity.status == "unknown":
            return True

        expected_fp = _compute_config_fingerprint(
            self.settings,
            include_ruff=True,
            ruff_identity_key=identity.identity_key,
        )
        return run.config_fingerprint != expected_fp

    def _cleanup_historical_runs(
        self,
        db: Session,
        *,
        repository_id: str,
        keep_inactive: int = MAX_HISTORICAL_INACTIVE_RUNS,
    ) -> None:
        """Remove old inactive completed/failed runs beyond bounded retention cap."""
        inactive = list(
            db.scalars(
                select(RepositoryAnalysisRun)
                .where(
                    RepositoryAnalysisRun.repository_id == repository_id,
                    RepositoryAnalysisRun.is_active.is_(False),
                    RepositoryAnalysisRun.status.in_(("completed", "failed")),
                )
                .order_by(RepositoryAnalysisRun.created_at.desc())
            ).all()
        )
        for stale_old in inactive[keep_inactive:]:
            db.delete(stale_old)
        if len(inactive) > keep_inactive:
            db.commit()

    def _validate_activation_db_state(
        self,
        db: Session,
        *,
        repository_id: str,
        initial_local_path: str,
        expected_parse_run_id: str,
        repo_fingerprint: str,
    ) -> Repository:
        """Verify completed repository, local path, parse run ID, and file fingerprint."""
        current_repo = db.scalar(
            select(Repository)
            .where(Repository.id == repository_id)
            .execution_options(populate_existing=True)
        )
        if current_repo is None or current_repo.status != "completed":
            raise AnalysisStaleError("Repository state changed while analysis was executing.")
        if current_repo.local_path != initial_local_path:
            raise AnalysisStaleError(
                "Repository workspace path changed while analysis was executing."
            )
        current_parse = db.scalar(
            select(RepositoryParseRun)
            .where(
                RepositoryParseRun.repository_id == repository_id,
                RepositoryParseRun.status == "completed",
            )
            .execution_options(populate_existing=True)
        )
        if (
            current_parse is None
            or current_parse.repository_id != repository_id
            or current_parse.id != expected_parse_run_id
        ):
            raise AnalysisStaleError(
                "Repository M3 parse generation changed while analysis was executing."
            )
        current_files = list(
            db.scalars(
                select(RepositoryFile)
                .where(RepositoryFile.repository_id == repository_id)
                .order_by(RepositoryFile.path.asc())
                .execution_options(populate_existing=True)
            ).all()
        )
        if compute_repo_fingerprint(current_files) != repo_fingerprint:
            raise AnalysisStaleError(
                "Repository files changed while static analysis was executing."
            )
        return current_repo

    def run_analysis(
        self,
        db: Session,
        repository_id: str,
        *,
        force_reanalyze: bool = False,
        include_ruff: bool = True,
    ) -> AnalyzeRepositoryResponse:
        """Execute generation-based static analysis pipeline with atomic activation."""
        if not self.settings.analysis_enabled:
            raise RepoMindError(
                "Static analysis is disabled by application configuration.",
                status_code=409,
                error_code="analysis_disabled",
            )

        repository = self._get_completed_repository(db, repository_id)
        parse_run = self._get_completed_parse_run(db, repository_id)
        if parse_run.repository_id != repository_id:
            raise RepositorySecurityError("Parse run belongs to a different repository.")
        expected_parse_run_id = parse_run.id
        assert repository.local_path is not None
        initial_local_path = repository.local_path
        repo_root = Path(initial_local_path).resolve()

        repo_files = list(
            db.scalars(
                select(RepositoryFile)
                .where(RepositoryFile.repository_id == repository_id)
                .order_by(RepositoryFile.path.asc())
            ).all()
        )
        repo_fingerprint = compute_repo_fingerprint(repo_files)
        use_ruff_effective = bool(include_ruff and self.settings.analysis_ruff_enabled)
        tool_identity = (
            self._resolve_tool_identity(repo_root=repo_root)
            if use_ruff_effective
            else RuffToolIdentity(
                available=False,
                status=_ast_only_ruff_identity_key(self.settings),
                version=None,
                executable_path=None,
                identity_key=_ast_only_ruff_identity_key(self.settings),
            )
        )
        config_fingerprint = _compute_config_fingerprint(
            self.settings,
            include_ruff=include_ruff,
            ruff_identity_key=tool_identity.identity_key,
        )

        # Reuse existing non-stale active analysis unless force_reanalyze=True
        active_run = db.scalar(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == repository_id,
                RepositoryAnalysisRun.is_active.is_(True),
            )
        )
        if (
            active_run is not None
            and not force_reanalyze
            and not self._is_run_stale(
                db,
                active_run,
                repository_id=repository_id,
                requested_include_ruff=include_ruff,
                repo_root=repo_root,
            )
        ):
            return self._build_run_response(active_run, is_stale=False)

        inflight = db.scalar(
            select(RepositoryAnalysisRun.id).where(
                RepositoryAnalysisRun.repository_id == repository_id,
                RepositoryAnalysisRun.status.in_(("pending", "running")),
                or_(
                    RepositoryAnalysisRun.lease_expires_at.is_(None),
                    RepositoryAnalysisRun.lease_expires_at > _as_utc(self._now_fn()),
                ),
            )
        )
        if inflight is not None:
            raise AnalysisConflictError(
                f"Static analysis for repository '{repository_id}' is already in progress."
            )

        with self._acquire_job_slot("static analysis"):
            return self._execute_analysis_run(
                db,
                repository_id=repository_id,
                repository=repository,
                parse_run=parse_run,
                expected_parse_run_id=expected_parse_run_id,
                initial_local_path=initial_local_path,
                repo_root=repo_root,
                repo_files=repo_files,
                repo_fingerprint=repo_fingerprint,
                include_ruff=include_ruff,
                use_ruff_effective=use_ruff_effective,
                tool_identity=tool_identity,
                config_fingerprint=config_fingerprint,
            )

    def _execute_analysis_run(
        self,
        db: Session,
        *,
        repository_id: str,
        repository: Repository,
        parse_run: RepositoryParseRun,
        expected_parse_run_id: str,
        initial_local_path: str,
        repo_root: Path,
        repo_files: list[RepositoryFile],
        repo_fingerprint: str,
        include_ruff: bool,
        use_ruff_effective: bool,
        tool_identity: RuffToolIdentity,
        config_fingerprint: str,
    ) -> AnalyzeRepositoryResponse:
        # Stage 2: Reserve generation ownership & initial lease in a short committed transaction
        run_id = str(uuid.uuid4())
        owner_token = str(uuid.uuid4())
        reserve_now = _as_utc(self._now_fn())
        lease_delta = timedelta(seconds=self.settings.analysis_lease_seconds)
        pending_run = RepositoryAnalysisRun(
            id=run_id,
            repository_id=repository_id,
            parse_run_id=parse_run.id,
            repo_fingerprint=repo_fingerprint,
            analyzer_version=ANALYZER_VERSION,
            config_fingerprint=config_fingerprint,
            status="pending",
            is_active=False,
            owner_token=owner_token,
            heartbeat_at=reserve_now,
            lease_expires_at=reserve_now + lease_delta,
        )
        try:
            db.add(pending_run)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            inflight = db.scalar(
                select(RepositoryAnalysisRun.id).where(
                    RepositoryAnalysisRun.repository_id == repository_id,
                    RepositoryAnalysisRun.status.in_(("pending", "running")),
                )
            )
            if inflight is not None or "unique" in str(exc).lower():
                raise AnalysisConflictError(
                    f"Static analysis for repository '{repository_id}' is already in progress."
                ) from exc
            raise AnalysisExecutionError(
                f"Static analysis could not be initialized for repository '{repository_id}'."
            ) from exc

        stop_hb_event = threading.Event()
        abort_event = threading.Event()
        abort_reason: list[str] = []
        hb_thread: threading.Thread | None = None

        def _check_lease_alive() -> None:
            if abort_event.is_set():
                reason = abort_reason[0] if abort_reason else "lost_ownership"
                if reason == "heartbeat_failed":
                    raise AnalysisExecutionError(
                        "Static analysis stopped conservatively after lease heartbeat failure."
                    )
                raise AnalysisConflictError(
                    f"Analysis run '{run_id}' lost lease ownership while executing."
                )

        def _stop_heartbeat() -> None:
            stop_hb_event.set()
            if hb_thread is not None and hb_thread.is_alive():
                hb_thread.join(timeout=2.0)

        try:
            start_now = _as_utc(self._now_fn())
            start_res = db.execute(
                update(RepositoryAnalysisRun)
                .execution_options(synchronize_session=False)
                .where(
                    RepositoryAnalysisRun.id == run_id,
                    RepositoryAnalysisRun.repository_id == repository_id,
                    RepositoryAnalysisRun.owner_token == owner_token,
                    RepositoryAnalysisRun.status == "pending",
                    RepositoryAnalysisRun.lease_expires_at > start_now,
                )
                .values(
                    status="running",
                    started_at=start_now,
                    heartbeat_at=start_now,
                    lease_expires_at=start_now + lease_delta,
                )
            )
            if (start_res.rowcount or 0) != 1:
                db.rollback()
                raise AnalysisConflictError(
                    f"Analysis run '{run_id}' lost lease ownership before starting."
                )
            db.commit()

            # Load bounded M3 inputs for graph metrics & findings, then close read transaction
            file_limit = self.settings.analysis_max_files + 1
            bounded_parsed = list(
                db.scalars(
                    select(ParsedFile)
                    .where(ParsedFile.repository_id == repository_id)
                    .order_by(ParsedFile.file_path.asc())
                    .limit(file_limit)
                ).all()
            )
            dep_limit = max(self.settings.analysis_max_files * 20, 10_000)
            raw_deps = list(
                db.scalars(
                    select(CodeDependency)
                    .where(CodeDependency.repository_id == repository_id)
                    .order_by(CodeDependency.source_file.asc(), CodeDependency.id.asc())
                    .limit(dep_limit + 1)
                ).all()
            )
            db.rollback()
            deps_truncated = len(raw_deps) > dep_limit
            bounded_deps = raw_deps[:dep_limit]

            # Launch independent short-lived heartbeat session thread for lease renewal
            hb_factory = sessionmaker(
                bind=db.get_bind(),
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )

            def _heartbeat_loop() -> None:
                interval = float(self.settings.analysis_heartbeat_interval_seconds)
                while not stop_hb_event.wait(interval):
                    hb_now = _as_utc(self._now_fn())
                    hb_exp = hb_now + timedelta(seconds=self.settings.analysis_lease_seconds)
                    try:
                        with hb_factory() as hb_db:
                            hb_res = hb_db.execute(
                                update(RepositoryAnalysisRun)
                                .execution_options(synchronize_session=False)
                                .where(
                                    RepositoryAnalysisRun.id == run_id,
                                    RepositoryAnalysisRun.repository_id == repository_id,
                                    RepositoryAnalysisRun.owner_token == owner_token,
                                    RepositoryAnalysisRun.status == "running",
                                    RepositoryAnalysisRun.lease_expires_at > hb_now,
                                )
                                .values(
                                    heartbeat_at=hb_now,
                                    lease_expires_at=hb_exp,
                                )
                            )
                            hb_db.commit()
                            if (hb_res.rowcount or 0) != 1:
                                abort_reason.append("lost_ownership")
                                abort_event.set()
                                break
                    except SQLAlchemyError:
                        abort_reason.append("heartbeat_failed")
                        abort_event.set()
                        break

            hb_thread = threading.Thread(
                target=_heartbeat_loop,
                name=f"repomind-lease-{run_id[:8]}",
                daemon=True,
            )
            hb_thread.start()

            _check_lease_alive()

            # Stage 3: Build architecture metrics & architecture findings
            arch_result = self._graph_builder(
                repository_id=repository_id,
                parse_run=parse_run,
                repo_files=repo_files,
                parsed_files=bounded_parsed,
                symbols=[],
                dependencies=bounded_deps,
                query=ArchitectureGraphQuery(view="file"),
                settings=self.settings,
                expected_parse_run_id=parse_run.id,
                analysis_run_id=run_id,
                dependencies_truncated=deps_truncated,
            )

            _check_lease_alive()

            # Stage 4: Collect verified source snapshot (checks disk hashes & symlinks)
            snapshot = self._snapshot_collector(
                repository=repository,
                parse_run=parse_run,
                repo_files=repo_files,
                settings=self.settings,
                expected_parse_run_id=parse_run.id,
            )

            _check_lease_alive()

            # Stage 5: Execute deterministic AST quality & security analysis
            ast_result = self._ast_analyzer(snapshot, settings=self.settings)

            _check_lease_alive()

            # Stage 6: Execute isolated Ruff when enabled
            effective_settings = self.settings
            if not include_ruff and self.settings.analysis_ruff_enabled:
                effective_settings = self.settings.model_copy(
                    update={"analysis_ruff_enabled": False}
                )
            ruff_result = self._invoke_ruff(
                snapshot,
                settings=effective_settings,
                repo_root=repo_root,
                tool_identity=tool_identity if use_ruff_effective else None,
                should_abort=abort_event.is_set,
            )

            _check_lease_alive()

            # Stage 7: Normalize & deduplicate findings across Architecture, AST, and Ruff
            combined_drafts: list[AnalysisFindingDraft] = [
                *(_arch_draft_to_finding(f) for f in arch_result.findings),
                *ast_result.findings,
                *ruff_result.findings,
            ]
            # First deduplicate complete list for scoring before global retention cap
            full_norm = normalize_and_limit_findings(
                combined_drafts,
                max_findings=max(len(combined_drafts), 1),
            )
            findings_truncated = (
                full_norm.total_observed_count > self.settings.analysis_max_findings
                or ast_result.truncated
                or arch_result.findings_truncated
            )
            retained_findings = full_norm.findings[: self.settings.analysis_max_findings]

            # Stage 8: Reconcile coverage across full repo file inventory & all scanners
            m3_status = arch_result.graph.coverage.scanner_statuses[0]
            coverage = _reconcile_service_coverage(
                snapshot=snapshot,
                ast_failed_files=ast_result.failed_files,
                m3_scanner_status=m3_status,
                ast_statuses=ast_result.scanner_statuses,
                ruff_status=ruff_result.scanner_status,
                findings_truncated=findings_truncated,
                metrics_incomplete=arch_result.metrics_summary.metrics_incomplete,
            )

            # Stage 9: Compute explainable health & category scores
            findings_collection_complete = not (
                ast_result.truncated
                or arch_result.findings_truncated
                or ruff_result.scanner_status.truncated
            )
            scores = self._health_scorer(
                findings=full_norm.findings,
                coverage=coverage,
                findings_collection_complete=findings_collection_complete,
                architecture_metrics_complete=not arch_result.metrics_summary.metrics_incomplete,
            )

            # Stage 10: Pre-activation DB + source root + analyzed file SHA-256 verification
            db.expire_all()
            current_repo = self._validate_activation_db_state(
                db,
                repository_id=repository_id,
                initial_local_path=initial_local_path,
                expected_parse_run_id=expected_parse_run_id,
                repo_fingerprint=repo_fingerprint,
            )
            db.rollback()

            self._snapshot_verifier(
                repository=current_repo,
                snapshot=snapshot,
                settings=self.settings,
                expected_repo_root=repo_root,
            )

            _stop_heartbeat()
            _check_lease_alive()

            # Stage 11: Fenced atomic activation transaction
            sev_counts = _build_severity_counts(retained_findings)
            cat_counts = _build_category_counts(retained_findings)
            tool_versions = {
                "analyzer": ANALYZER_VERSION,
                "scorer": SCORING_ALGORITHM_VERSION,
                "ruff": ruff_result.scanner_status.version
                or (tool_identity.version if use_ruff_effective else None),
                "ruff_status": tool_identity.status,
                "ruff_identity": tool_identity.identity_key,
            }
            graph_summary = {
                "full_node_count": arch_result.graph.metrics.full_node_count,
                "full_edge_count": arch_result.graph.metrics.full_edge_count,
                "file_count": arch_result.metrics_summary.file_count,
                "python_module_count": arch_result.metrics_summary.python_module_count,
                "verified_package_count": arch_result.metrics_summary.verified_package_count,
                "directory_group_count": arch_result.metrics_summary.directory_group_count,
                "internal_dependency_count": (
                    arch_result.metrics_summary.internal_dependency_count
                ),
                "external_package_count": arch_result.metrics_summary.external_package_count,
                "isolated_file_count": arch_result.metrics_summary.isolated_file_count,
                "circular_dependency_count": (
                    arch_result.metrics_summary.reported_witness_cycle_count
                ),
                "scc_group_count": arch_result.metrics_summary.scc_group_count,
            }

            activation_now = _as_utc(self._now_fn())
            meta_upd = db.execute(
                update(RepositoryAnalysisRun)
                .execution_options(synchronize_session=False)
                .where(
                    RepositoryAnalysisRun.id == run_id,
                    RepositoryAnalysisRun.repository_id == repository_id,
                    RepositoryAnalysisRun.owner_token == owner_token,
                    RepositoryAnalysisRun.status == "running",
                    RepositoryAnalysisRun.lease_expires_at > activation_now,
                )
                .values(
                    status="completed",
                    is_active=False,
                    completed_at=activation_now,
                    lease_expires_at=None,
                    tool_versions_json=json.dumps(tool_versions),
                    graph_total_nodes=graph_summary["full_node_count"],
                    graph_total_edges=graph_summary["full_edge_count"],
                    graph_module_count=graph_summary["python_module_count"],
                    graph_package_count=graph_summary["verified_package_count"],
                    circular_dependency_count=graph_summary["circular_dependency_count"],
                    scc_group_count=graph_summary["scc_group_count"],
                    graph_metrics_json=json.dumps(graph_summary),
                    findings_total=sev_counts.total,
                    critical_count=sev_counts.critical,
                    high_count=sev_counts.high,
                    medium_count=sev_counts.medium,
                    low_count=sev_counts.low,
                    info_count=sev_counts.info,
                    architecture_findings_count=cat_counts.architecture,
                    quality_findings_count=cat_counts.quality,
                    security_findings_count=cat_counts.security,
                    findings_truncated=findings_truncated,
                    cycles_truncated=arch_result.metrics_summary.cycles_truncated,
                    tool_output_truncated=bool(ruff_result.scanner_status.truncated),
                    total_repo_files=coverage.total_repo_files,
                    fully_analyzed_files=coverage.fully_analyzed_files,
                    partially_analyzed_files=coverage.partially_analyzed_files,
                    unsupported_language_files=coverage.unsupported_language_files,
                    skipped_files=coverage.skipped_files,
                    failed_files=coverage.failed_files,
                    coverage_ratio=coverage.coverage_ratio,
                    coverage_json=coverage.model_dump_json(),
                    scanner_statuses_json=json.dumps(
                        [s.model_dump() for s in coverage.scanner_statuses]
                    ),
                    health_score=scores.health_score,
                    architecture_score=scores.architecture_score,
                    maintainability_score=scores.maintainability_score,
                    security_score=scores.security_score,
                    score_breakdown_json=scores.model_dump_json(),
                    error_code=None,
                    error_message=None,
                )
            )
            if (meta_upd.rowcount or 0) != 1:
                db.rollback()
                raise AnalysisConflictError(
                    f"Analysis run '{run_id}' lost lease ownership before activation."
                )

            # Revalidate DB repository, parse generation, local_path & file fingerprint INSIDE the
            # atomic write transaction after verify_snapshot_unchanged (prevents reparse race).
            self._validate_activation_db_state(
                db,
                repository_id=repository_id,
                initial_local_path=initial_local_path,
                expected_parse_run_id=expected_parse_run_id,
                repo_fingerprint=repo_fingerprint,
            )

            db.execute(
                update(RepositoryAnalysisRun)
                .execution_options(synchronize_session=False)
                .where(
                    RepositoryAnalysisRun.repository_id == repository_id,
                    RepositoryAnalysisRun.is_active.is_(True),
                    RepositoryAnalysisRun.id != run_id,
                )
                .values(is_active=False)
            )

            finding_rows = [
                AnalysisFinding(
                    analysis_run_id=run_id,
                    repository_id=repository_id,
                    rule_id=item.rule_id,
                    source=item.source,
                    category=item.category,
                    severity=item.severity,
                    confidence=item.confidence,
                    file_path=item.file_path,
                    line_start=item.line_start,
                    line_end=item.line_end,
                    symbol_name=item.symbol_name,
                    title=item.title[:255],
                    description=item.description[:2000],
                    remediation=item.remediation[:2000],
                    evidence_json=_sanitize_evidence_json(item.evidence),
                )
                for item in retained_findings
            ]
            db.add_all(finding_rows)
            db.flush()

            act_upd = db.execute(
                update(RepositoryAnalysisRun)
                .execution_options(synchronize_session=False)
                .where(
                    RepositoryAnalysisRun.id == run_id,
                    RepositoryAnalysisRun.repository_id == repository_id,
                    RepositoryAnalysisRun.owner_token == owner_token,
                    RepositoryAnalysisRun.status == "completed",
                )
                .values(
                    is_active=True,
                    activated_at=activation_now,
                )
            )
            if (act_upd.rowcount or 0) != 1:
                db.rollback()
                raise AnalysisConflictError(
                    f"Analysis run '{run_id}' lost ownership during final activation."
                )

            db.commit()
            db.expire_all()
            current_run = db.get(RepositoryAnalysisRun, run_id)
            assert current_run is not None

        except Exception as exc:
            _stop_heartbeat()
            db.rollback()
            if isinstance(exc, RepoMindError):
                sanitized = _sanitize_index_error_message(
                    exc.message,
                    self.settings.data_dir,
                    self.settings.repos_dir,
                    repo_root,
                )
                err_code = exc.error_code
            elif isinstance(exc, SQLAlchemyError):
                sanitized = (
                    "Database transaction or constraint failure aborted static analysis safely."
                )
                err_code = "analysis_execution_failed"
            else:
                sanitized = "Static analysis failed safely due to an internal execution error."
                err_code = "analysis_execution_failed"
            try:
                fail_res = db.execute(
                    update(RepositoryAnalysisRun)
                    .execution_options(synchronize_session=False)
                    .where(
                        RepositoryAnalysisRun.id == run_id,
                        RepositoryAnalysisRun.repository_id == repository_id,
                        RepositoryAnalysisRun.owner_token == owner_token,
                        RepositoryAnalysisRun.status.in_(("pending", "running")),
                    )
                    .values(
                        status="failed",
                        is_active=False,
                        completed_at=_as_utc(self._now_fn()),
                        lease_expires_at=None,
                        error_code=err_code[:64],
                        error_message=sanitized[:1000],
                    )
                )
                if (fail_res.rowcount or 0) == 1:
                    db.execute(
                        delete(AnalysisFinding)
                        .execution_options(synchronize_session=False)
                        .where(
                            AnalysisFinding.analysis_run_id == run_id,
                            AnalysisFinding.repository_id == repository_id,
                        )
                    )
                db.commit()
                db.expire_all()
            except SQLAlchemyError:
                db.rollback()
                logger.exception("Failed recording failed state for analysis run %s", run_id)

            if isinstance(exc, RepoMindError):
                raise
            raise AnalysisExecutionError(
                f"Static analysis failed safely while processing repository '{repository_id}'."
            ) from exc
        finally:
            _stop_heartbeat()

        try:
            self._cleanup_historical_runs(db, repository_id=repository_id)
        except SQLAlchemyError:
            db.rollback()
            logger.warning("Historical analysis cleanup skipped for repository %s", repository_id)

        return self._build_run_response(current_run, is_stale=False)

    def get_architecture_graph(
        self,
        db: Session,
        repository_id: str,
        *,
        query: ArchitectureGraphQuery,
    ) -> ArchitectureGraphResponse:
        """Build on-demand M3 architecture graph, overlaying active findings only if fresh."""
        result = self._graph_db_loader(
            db,
            repository_id=repository_id,
            query=query,
            settings=self.settings,
        )
        graph = result.graph

        active_run = db.scalar(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == repository_id,
                RepositoryAnalysisRun.is_active.is_(True),
                RepositoryAnalysisRun.status == "completed",
            )
        )
        if active_run is not None and not self._is_run_stale(
            db,
            active_run,
            repository_id=repository_id,
        ):
            # Overlay non-stale M6 severity counts per file / package cleanly
            grouped_rows = db.execute(
                select(
                    AnalysisFinding.file_path,
                    AnalysisFinding.severity,
                    func.count(AnalysisFinding.id),
                )
                .where(
                    AnalysisFinding.analysis_run_id == active_run.id,
                    AnalysisFinding.repository_id == repository_id,
                    AnalysisFinding.file_path.is_not(None),
                )
                .group_by(AnalysisFinding.file_path, AnalysisFinding.severity)
            ).all()

            file_sev: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
            for fp, sev, cnt in grouped_rows:
                if fp is not None:
                    file_sev[fp][sev] += int(cnt)

            updated_nodes = []
            for node in graph.nodes:
                if node.type == "file" and node.data.file_path in file_sev:
                    buckets = file_sev[node.data.file_path]
                    sev_schema = SeverityCountsSchema(
                        critical=buckets["critical"],
                        high=buckets["high"],
                        medium=buckets["medium"],
                        low=buckets["low"],
                        info=buckets["info"],
                        total=sum(buckets.values()),
                    )
                    updated_nodes.append(
                        node.model_copy(
                            update={
                                "data": node.data.model_copy(
                                    update={"finding_counts": sev_schema}
                                )
                            }
                        )
                    )
                elif node.type == "package" and node.data.group_kind is not None:
                    dir_key = node.data.file_path or "."
                    pkg_buckets: dict[str, int] = defaultdict(int)
                    for fp, sev_dict in file_sev.items():
                        parent = PurePosixPath(fp).parent.as_posix() or "."
                        if parent == dir_key:
                            for s, c in sev_dict.items():
                                pkg_buckets[s] += c
                    if pkg_buckets:
                        sev_schema = SeverityCountsSchema(
                            critical=pkg_buckets["critical"],
                            high=pkg_buckets["high"],
                            medium=pkg_buckets["medium"],
                            low=pkg_buckets["low"],
                            info=pkg_buckets["info"],
                            total=sum(pkg_buckets.values()),
                        )
                        updated_nodes.append(
                            node.model_copy(
                                update={
                                    "data": node.data.model_copy(
                                        update={"finding_counts": sev_schema}
                                    )
                                }
                            )
                        )
                    else:
                        updated_nodes.append(node)
                else:
                    updated_nodes.append(node)

            return graph.model_copy(
                update={
                    "analysis_run_id": active_run.id,
                    "nodes": updated_nodes,
                }
            )

        # Explicitly report unavailable finding metadata without attaching stale counts
        overlay_detail = (
            "Finding counts unavailable: no M6 static analysis has completed for this repository."
            if active_run is None
            else "Finding counts omitted: active M6 static analysis is stale relative to "
            "current repository files or M3 parse state."
        )
        updated_scanners = [
            *graph.coverage.scanner_statuses,
            ScannerExecutionStatusSchema(
                scanner="m6_findings_overlay",
                status="unavailable" if active_run is None else "partial",
                files_scanned=0,
                findings_count=0,
                truncated=False,
                detail=overlay_detail,
            ),
        ]
        updated_cov = graph.coverage.model_copy(
            update={"scanner_statuses": updated_scanners[:16]}
        )
        return graph.model_copy(
            update={
                "analysis_run_id": None,
                "coverage": updated_cov,
            }
        )

    def get_analysis_summary(
        self,
        db: Session,
        repository_id: str,
    ) -> AnalysisSummaryResponse:
        """Return active static analysis summary with live staleness evaluation."""
        self._get_completed_repository(db, repository_id)
        active_run = db.scalar(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == repository_id,
                RepositoryAnalysisRun.is_active.is_(True),
                RepositoryAnalysisRun.status == "completed",
            )
        )
        if active_run is None:
            raise RepositoryNotAnalyzedError(
                f"Repository '{repository_id}' has no active static analysis run. "
                f"Run analysis via POST /api/repositories/{repository_id}/analysis/run."
            )

        is_stale = self._is_run_stale(db, active_run, repository_id=repository_id)
        coverage = AnalysisCoverageSchema.model_validate_json(active_run.coverage_json)
        scores = ScoreBreakdownSchema.model_validate_json(active_run.score_breakdown_json)
        tool_versions = json.loads(active_run.tool_versions_json or "{}")
        graph_summary = json.loads(active_run.graph_metrics_json or "{}")

        disclaimer = NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER
        if is_stale:
            disclaimer = (
                "STALE ANALYSIS: Repository files, M3 parse run, or configuration changed since "
                "this run; re-run analysis for current results. "
                + disclaimer
            )

        return AnalysisSummaryResponse(
            repository_id=active_run.repository_id,
            analysis_run_id=active_run.id,
            parse_run_id=active_run.parse_run_id,
            status=active_run.status,
            is_active=active_run.is_active,
            is_stale=is_stale,
            repo_fingerprint=active_run.repo_fingerprint,
            analyzer_version=active_run.analyzer_version,
            config_fingerprint=active_run.config_fingerprint,
            tool_versions=tool_versions,
            scores=scores,
            severity_counts=SeverityCountsSchema(
                critical=active_run.critical_count,
                high=active_run.high_count,
                medium=active_run.medium_count,
                low=active_run.low_count,
                info=active_run.info_count,
                total=active_run.findings_total,
            ),
            category_counts=CategoryCountsSchema(
                architecture=active_run.architecture_findings_count,
                quality=active_run.quality_findings_count,
                security=active_run.security_findings_count,
                total=active_run.findings_total,
            ),
            coverage=coverage,
            graph_summary=graph_summary,
            findings_truncated=active_run.findings_truncated,
            analyzed_at=active_run.completed_at or active_run.activated_at,
            disclaimer=disclaimer,
        )

    def list_analysis_findings(
        self,
        db: Session,
        repository_id: str,
        *,
        category: str | None = None,
        severity: str | None = None,
        source: str | None = None,
        file_path: str | None = None,
        rule_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AnalysisFindingsResponse:
        """Query paginated, sanitized findings scoped strictly to the active run."""
        self._get_completed_repository(db, repository_id)
        active_run = db.scalar(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == repository_id,
                RepositoryAnalysisRun.is_active.is_(True),
                RepositoryAnalysisRun.status == "completed",
            )
        )
        if active_run is None:
            raise RepositoryNotAnalyzedError(
                f"Repository '{repository_id}' has no active static analysis run."
            )

        filters = [
            AnalysisFinding.analysis_run_id == active_run.id,
            AnalysisFinding.repository_id == repository_id,
        ]

        if category is not None:
            norm_cat = category.strip().lower()
            if norm_cat not in _VALID_CATEGORIES:
                raise InvalidGraphViewError(f"Unsupported finding category filter '{category}'.")
            filters.append(AnalysisFinding.category == norm_cat)

        if severity is not None:
            norm_sev = severity.strip().lower()
            if norm_sev not in _VALID_SEVERITIES:
                raise InvalidGraphViewError(f"Unsupported finding severity filter '{severity}'.")
            filters.append(AnalysisFinding.severity == norm_sev)

        if source is not None:
            norm_src = source.strip().lower()
            if norm_src not in _VALID_SOURCES:
                raise InvalidGraphViewError(f"Unsupported finding source filter '{source}'.")
            filters.append(AnalysisFinding.source == norm_src)

        if rule_id is not None:
            norm_rule = rule_id.strip()
            if not norm_rule or any(ch.isspace() for ch in norm_rule):
                raise InvalidGraphViewError("Invalid rule_id filter.")
            filters.append(AnalysisFinding.rule_id == norm_rule)

        if file_path is not None:
            cleaned_fp = file_path.strip()
            if not cleaned_fp or "\\" in cleaned_fp or ".." in cleaned_fp or "\x00" in cleaned_fp:
                raise RepositorySecurityError("Invalid file_path filter.")
            if cleaned_fp.startswith("/") or (
                len(cleaned_fp) >= 2 and cleaned_fp[1] == ":" and cleaned_fp[0].isalpha()
            ):
                raise RepositorySecurityError("file_path filter must be repository-relative.")
            norm_fp = PurePosixPath(cleaned_fp).as_posix()
            filters.append(
                or_(
                    AnalysisFinding.file_path == norm_fp,
                    AnalysisFinding.file_path.startswith(f"{norm_fp}/", autoescape=True),
                )
            )

        total_filtered = int(
            db.scalar(select(func.count(AnalysisFinding.id)).where(*filters)) or 0
        )
        filtered_sev_rows = db.execute(
            select(AnalysisFinding.severity, func.count(AnalysisFinding.id))
            .where(*filters)
            .group_by(AnalysisFinding.severity)
        ).all()
        filtered_sev_map: dict[str, int] = defaultdict(int)
        for sev_name, sev_count in filtered_sev_rows:
            filtered_sev_map[sev_name] += int(sev_count)

        sev_order = case(
            (AnalysisFinding.severity == "critical", 0),
            (AnalysisFinding.severity == "high", 1),
            (AnalysisFinding.severity == "medium", 2),
            (AnalysisFinding.severity == "low", 3),
            else_=4,
        )
        rows = list(
            db.scalars(
                select(AnalysisFinding)
                .where(*filters)
                .order_by(
                    sev_order.asc(),
                    AnalysisFinding.file_path.asc(),
                    AnalysisFinding.line_start.asc(),
                    AnalysisFinding.rule_id.asc(),
                    AnalysisFinding.id.asc(),
                )
                .offset(offset)
                .limit(limit)
            ).all()
        )

        items = [
            AnalysisFindingItem(
                id=row.id,
                rule_id=row.rule_id,
                source=row.source,  # type: ignore[arg-type]
                category=row.category,  # type: ignore[arg-type]
                severity=row.severity,  # type: ignore[arg-type]
                confidence=row.confidence,  # type: ignore[arg-type]
                file_path=row.file_path,
                line_start=row.line_start,
                line_end=row.line_end,
                symbol_name=row.symbol_name,
                title=row.title,
                description=row.description,
                remediation=row.remediation,
                evidence=FindingEvidenceSchema.model_validate_json(row.evidence_json or "{}"),
            )
            for row in rows
        ]

        is_stale = self._is_run_stale(db, active_run, repository_id=repository_id)
        disclaimer = NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER
        if is_stale:
            disclaimer = (
                "STALE ANALYSIS: Findings shown belong to an outdated analysis run; re-run "
                "analysis for current results. " + disclaimer
            )

        return AnalysisFindingsResponse(
            repository_id=repository_id,
            analysis_run_id=active_run.id,
            is_stale=is_stale,
            total=total_filtered,
            limit=limit,
            offset=offset,
            truncated=active_run.findings_truncated,
            severity_counts=SeverityCountsSchema(
                critical=filtered_sev_map["critical"],
                high=filtered_sev_map["high"],
                medium=filtered_sev_map["medium"],
                low=filtered_sev_map["low"],
                info=filtered_sev_map["info"],
                total=total_filtered,
            ),
            items=items,
            disclaimer=disclaimer,
        )

    def _build_run_response(
        self,
        run: RepositoryAnalysisRun,
        *,
        is_stale: bool,
    ) -> AnalyzeRepositoryResponse:
        coverage = AnalysisCoverageSchema.model_validate_json(run.coverage_json)
        scores = ScoreBreakdownSchema.model_validate_json(run.score_breakdown_json)
        return AnalyzeRepositoryResponse(
            repository_id=run.repository_id,
            analysis_run_id=run.id,
            parse_run_id=run.parse_run_id,
            status=run.status,  # type: ignore[arg-type]
            is_active=run.is_active,
            is_stale=is_stale,
            repo_fingerprint=run.repo_fingerprint,
            analyzer_version=run.analyzer_version,
            scores=scores,
            severity_counts=SeverityCountsSchema(
                critical=run.critical_count,
                high=run.high_count,
                medium=run.medium_count,
                low=run.low_count,
                info=run.info_count,
                total=run.findings_total,
            ),
            category_counts=CategoryCountsSchema(
                architecture=run.architecture_findings_count,
                quality=run.quality_findings_count,
                security=run.security_findings_count,
                total=run.findings_total,
            ),
            coverage=coverage,
            circular_dependency_count=run.circular_dependency_count,
            findings_truncated=run.findings_truncated,
            analyzed_at=run.completed_at or run.activated_at,
            disclaimer=NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER,
        )
