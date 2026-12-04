"""Tests for deterministic, versioned M6 heuristic health scoring engine."""

from app.analyzers.health_scorer import (
    CATEGORY_WEIGHTS,
    MAX_LOW_SEVERITY_CATEGORY_PENALTY,
    MAX_PENALTY_PER_RULE,
    compute_health_scores,
)
from app.analyzers.quality_security_analyzer import AnalysisFindingDraft
from app.schemas.architecture import AnalysisCoverageSchema, ScannerExecutionStatusSchema


def _coverage(
    *,
    total: int = 3,
    fully: int = 3,
    partial: int = 0,
    unsupported: int = 0,
    skipped: int = 0,
    failed: int = 0,
    ruff_status: str = "completed",
    ast_qual_status: str = "completed",
    ast_sec_status: str = "completed",
    m3_status: str = "completed",
    truncated: bool = False,
) -> AnalysisCoverageSchema:
    scanners = [
        ScannerExecutionStatusSchema(scanner="m3_ast_parser", status=m3_status),
        ScannerExecutionStatusSchema(scanner="ast_quality", status=ast_qual_status),
        ScannerExecutionStatusSchema(scanner="ast_security", status=ast_sec_status),
        ScannerExecutionStatusSchema(scanner="ruff", status=ruff_status),
    ]
    covered = fully + partial
    ratio = (covered / total) if total > 0 else None
    is_complete = (
        total > 0
        and fully == total
        and partial == 0
        and unsupported == 0
        and skipped == 0
        and failed == 0
        and not truncated
        and all(s.status == "completed" for s in scanners)
    )
    return AnalysisCoverageSchema(
        total_repo_files=total,
        fully_analyzed_files=fully,
        partially_analyzed_files=partial,
        unsupported_language_files=unsupported,
        skipped_files=skipped,
        failed_files=failed,
        coverage_ratio=ratio,
        is_complete_coverage=is_complete,
        scanner_statuses=scanners,
        truncated=truncated,
    )


def _draft(
    *,
    rule_id: str,
    category: str,
    severity: str,
    confidence: str = "high",
    source: str = "ast_security",
    file_path: str = "app/mod.py",
    line: int = 10,
) -> AnalysisFindingDraft:
    return AnalysisFindingDraft(
        rule_id=rule_id,
        source=source,
        category=category,
        severity=severity,
        confidence=confidence,
        file_path=file_path,
        line_start=line,
        line_end=line,
        symbol_name=None,
        title=f"Finding {rule_id}",
        description="Test finding.",
        remediation="Fix test finding.",
    )


def test_weights_deduction_dedup_info_and_determinism() -> None:
    """Category weights (40/35/25), dedup, info-0 impact, and rounding reconcile exactly."""
    findings = [
        # Duplicate AST + Ruff findings on same location must penalize ONLY once (15.0 * 1.0)
        _draft(
            rule_id="SEC_SUBPROCESS_SHELL",
            category="security",
            severity="high",
            confidence="high",
            source="ast_security",
            line=10,
        ),
        _draft(
            rule_id="S602",
            category="security",
            severity="high",
            confidence="medium",
            source="ruff",
            line=10,
        ),
        # Info docstring finding must incur 0.0 pts and never touch security
        _draft(
            rule_id="QUAL_MISSING_DOCSTRING",
            category="quality",
            severity="info",
            confidence="high",
            source="ast_quality",
            line=1,
        ),
        # Medium quality finding (7.0 * 1.0)
        _draft(
            rule_id="QUAL_MUTABLE_DEFAULT",
            category="quality",
            severity="medium",
            confidence="high",
            source="ast_quality",
            line=5,
        ),
        # Architecture medium finding (7.0 * 1.0)
        _draft(
            rule_id="ARCH001",
            category="architecture",
            severity="medium",
            confidence="high",
            source="architecture",
            line=1,
        ),
    ]
    cov = _coverage()
    res_1 = compute_health_scores(findings=findings, coverage=cov)
    res_2 = compute_health_scores(findings=list(reversed(findings)), coverage=cov)
    assert res_1 == res_2

    assert res_1.security_score == 85.0
    assert res_1.maintainability_score == 93.0
    assert res_1.architecture_score == 93.0
    expected_overall = round(
        CATEGORY_WEIGHTS["security"] * 85.0
        + CATEGORY_WEIGHTS["maintainability"] * 93.0
        + CATEGORY_WEIGHTS["architecture"] * 93.0,
        2,
    )
    assert res_1.health_score == expected_overall
    assert res_1.is_complete_score is True
    assert "not a security certification" in res_1.methodology_summary.lower()


def test_rule_and_low_severity_caps_and_boundaries() -> None:
    """Per-rule cap (30.0) and cumulative low cap (20.0) bound deductions within [0, 100]."""
    many_low_same_rule = [
        _draft(
            rule_id="QUAL_COMPLEXITY",
            category="quality",
            severity="low",
            confidence="high",
            source="ast_quality",
            line=i + 1,
        )
        for i in range(40)
    ]
    many_low_other_rule = [
        _draft(
            rule_id="QUAL_NESTING_DEPTH",
            category="quality",
            severity="low",
            confidence="high",
            source="ast_quality",
            line=100 + i,
        )
        for i in range(40)
    ]
    res_low = compute_health_scores(
        findings=[*many_low_same_rule, *many_low_other_rule],
        coverage=_coverage(),
    )
    # 80 low findings must hit cumulative low cap of 20.0 -> score 80.0
    assert res_low.maintainability_score == round(100.0 - MAX_LOW_SEVERITY_CATEGORY_PENALTY, 2)

    # Single critical rule repeated 10 times capped at MAX_PENALTY_PER_RULE (30.0)
    many_crit = [
        _draft(
            rule_id="SEC_EVAL_EXEC",
            category="security",
            severity="high",
            confidence="high",
            line=i + 1,
        )
        for i in range(10)
    ]
    res_crit = compute_health_scores(findings=many_crit, coverage=_coverage())
    assert res_crit.security_score == round(100.0 - MAX_PENALTY_PER_RULE, 2)


def test_null_scores_for_empty_unsupported_incomplete_and_no_weight_renorm() -> None:
    """Missing/unsupported/incomplete/truncated inputs return nullable scores cleanly."""
    # 1. Empty repository
    empty_res = compute_health_scores(
        findings=[],
        coverage=_coverage(total=0, fully=0),
    )
    assert empty_res.health_score is None
    assert empty_res.security_score is None
    assert empty_res.maintainability_score is None
    assert empty_res.architecture_score is None

    # 2. Unsupported-language-only repository
    unsupported_res = compute_health_scores(
        findings=[],
        coverage=_coverage(
            total=4,
            fully=0,
            unsupported=4,
            m3_status="skipped",
            ast_qual_status="skipped",
            ast_sec_status="skipped",
            ruff_status="completed",
        ),
    )
    assert unsupported_res.health_score is None

    # 3. Incomplete Ruff scanner -> architecture scored cleanly, overall health_score MUST be None
    no_ruff_res = compute_health_scores(
        findings=[],
        coverage=_coverage(total=2, fully=0, partial=2, ruff_status="unavailable"),
    )
    assert no_ruff_res.architecture_score == 100.0
    assert no_ruff_res.security_score is None
    assert no_ruff_res.maintainability_score is None
    assert no_ruff_res.health_score is None
    assert "never renormalized" in (no_ruff_res.insufficient_evidence_reason or "").lower()

    # 4. Finding collection truncated before scoring -> affected scores become None
    trunc_res = compute_health_scores(
        findings=[],
        coverage=_coverage(),
        findings_collection_complete=False,
    )
    assert trunc_res.health_score is None
    assert trunc_res.security_score is None
    assert trunc_res.maintainability_score is None
    assert trunc_res.architecture_score is None
