"""Deterministic, versioned heuristic health scoring engine (Milestone 6 Phase 4).

Important disclaimer: Category weights, penalties, and caps are transparent engineering
heuristics rather than empirically calibrated metrics or security certifications.
"""

from collections import defaultdict
from collections.abc import Sequence

from app.analyzers.quality_security_analyzer import AnalysisFindingDraft, canonical_rule_family
from app.schemas.architecture import (
    AnalysisCoverageSchema,
    CategoryScoreDetailSchema,
    ScoreBreakdownSchema,
)

SCORING_ALGORITHM_VERSION = "1.0.0"

CATEGORY_WEIGHTS: dict[str, float] = {
    "security": 0.40,
    "maintainability": 0.35,
    "architecture": 0.25,
}
STARTING_CATEGORY_SCORE = 100.0

SEVERITY_PENALTIES: dict[str, float] = {
    "critical": 25.0,
    "high": 15.0,
    "medium": 7.0,
    "low": 2.5,
    "info": 0.0,
}

CONFIDENCE_MULTIPLIERS: dict[str, float] = {
    "high": 1.0,
    "medium": 0.75,
    "low": 0.5,
}

MAX_PENALTY_PER_RULE = 30.0
MAX_LOW_SEVERITY_CATEGORY_PENALTY = 20.0
MAX_TOTAL_CATEGORY_PENALTY = 100.0

_FINDING_TO_SCORE_CATEGORY: dict[str, str] = {
    "security": "security",
    "quality": "maintainability",
    "architecture": "architecture",
}


def _scanner_status_map(coverage: AnalysisCoverageSchema) -> dict[str, str]:
    return {item.scanner: item.status for item in coverage.scanner_statuses}


def _deduplicate_for_scoring(
    findings: Sequence[AnalysisFindingDraft],
) -> list[AnalysisFindingDraft]:
    """Ensure equivalent AST/Ruff findings are never double-penalized even if passed raw."""
    by_key: dict[tuple[str, str, int, str], AnalysisFindingDraft] = {}
    for item in findings:
        family = canonical_rule_family(item.rule_id)
        score_cat = _FINDING_TO_SCORE_CATEGORY.get(item.category, item.category)
        key = (score_cat, family, item.line_start or 0, item.file_path or "")
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = item
            continue
        existing_weight = (
            SEVERITY_PENALTIES.get(existing.severity, 0.0)
            * CONFIDENCE_MULTIPLIERS.get(existing.confidence, 1.0)
        )
        new_weight = (
            SEVERITY_PENALTIES.get(item.severity, 0.0)
            * CONFIDENCE_MULTIPLIERS.get(item.confidence, 1.0)
        )
        if new_weight > existing_weight:
            by_key[key] = item
    return list(by_key.values())


def _score_category(
    *,
    score_category: str,
    findings: Sequence[AnalysisFindingDraft],
) -> tuple[float, float, list[str]]:
    """Compute bounded [0, 100] category score and exact rule deduction factors."""
    relevant = [
        f
        for f in findings
        if _FINDING_TO_SCORE_CATEGORY.get(f.category) == score_category
    ]
    rule_totals: dict[str, float] = defaultdict(float)
    rule_counts: dict[str, int] = defaultdict(int)
    low_sev_total = 0.0
    info_count = 0

    # Deterministic order before enforcing caps
    ordered = sorted(
        relevant,
        key=lambda f: (f.rule_id, f.file_path or "", f.line_start or 0),
    )

    for item in ordered:
        if item.severity == "info":
            info_count += 1
            rule_counts[item.rule_id] += 1
            continue

        base = SEVERITY_PENALTIES.get(item.severity, 0.0)
        conf_mult = CONFIDENCE_MULTIPLIERS.get(item.confidence, 0.75)
        raw_penalty = base * conf_mult

        rule_used = rule_totals[item.rule_id]
        allowed_rule = max(0.0, MAX_PENALTY_PER_RULE - rule_used)
        capped = min(raw_penalty, allowed_rule)

        if item.severity == "low":
            allowed_low = max(0.0, MAX_LOW_SEVERITY_CATEGORY_PENALTY - low_sev_total)
            capped = min(capped, allowed_low)
            low_sev_total += capped

        rule_totals[item.rule_id] += capped
        rule_counts[item.rule_id] += 1

    total_deduction = min(MAX_TOTAL_CATEGORY_PENALTY, sum(rule_totals.values()))
    final_score = round(max(0.0, min(100.0, STARTING_CATEGORY_SCORE - total_deduction)), 2)

    factors: list[str] = []
    for rule_id in sorted(rule_counts):
        pts = round(rule_totals[rule_id], 2)
        count = rule_counts[rule_id]
        if pts > 0:
            factors.append(
                f"{rule_id}: {count} finding(s), -{pts} pts (cap {MAX_PENALTY_PER_RULE})"
            )
        else:
            factors.append(f"{rule_id}: {count} informational finding(s), 0.0 pts")
        if len(factors) >= 20:
            break

    if not factors and info_count == 0:
        factors.append("No penalized findings detected in this category.")

    return final_score, round(total_deduction, 2), factors


def compute_health_scores(
    *,
    findings: Sequence[AnalysisFindingDraft],
    coverage: AnalysisCoverageSchema,
    findings_collection_complete: bool = True,
    architecture_metrics_complete: bool = True,
) -> ScoreBreakdownSchema:
    """Calculate transparent, nullable health & category scores from complete findings."""
    methodology = (
        f"Heuristic model v{SCORING_ALGORITHM_VERSION}: weighted indicators across security "
        f"(40%), maintainability (35%), and architecture (25%), starting at 100.0 per category "
        f"with severity penalties (critical=25, high=15, medium=7, low=2.5, info=0), confidence "
        f"multipliers (high=1.0, medium=0.75, low=0.5), per-rule cap ({MAX_PENALTY_PER_RULE}), "
        f"and low-severity cap ({MAX_LOW_SEVERITY_CATEGORY_PENALTY}). Not a security certification."
    )

    analyzed_files = coverage.fully_analyzed_files + coverage.partially_analyzed_files
    statuses = _scanner_status_map(coverage)

    if coverage.total_repo_files == 0 or analyzed_files == 0:
        empty_reason = (
            "Repository contains zero scanned files."
            if coverage.total_repo_files == 0
            else "No supported source files were analyzed (unsupported-language repository)."
        )
        categories = [
            CategoryScoreDetailSchema(
                category="architecture",
                score=None,
                weight=CATEGORY_WEIGHTS["architecture"],
                status="insufficient_evidence",
                deduction_points=0.0,
                factors=[empty_reason],
                rationale=empty_reason,
            ),
            CategoryScoreDetailSchema(
                category="maintainability",
                score=None,
                weight=CATEGORY_WEIGHTS["maintainability"],
                status="insufficient_evidence",
                deduction_points=0.0,
                factors=[empty_reason],
                rationale=empty_reason,
            ),
            CategoryScoreDetailSchema(
                category="security",
                score=None,
                weight=CATEGORY_WEIGHTS["security"],
                status="insufficient_evidence",
                deduction_points=0.0,
                factors=[empty_reason],
                rationale=empty_reason,
            ),
        ]
        return ScoreBreakdownSchema(
            health_score=None,
            architecture_score=None,
            maintainability_score=None,
            security_score=None,
            is_complete_score=False,
            insufficient_evidence_reason=empty_reason,
            categories=categories,
            methodology_summary=methodology,
        )

    deduped_findings = _deduplicate_for_scoring(findings)

    # Determine per-category completeness prerequisites without weight renormalization.
    m3_status = statuses.get("m3_ast_parser", "completed")
    ast_qual_status = statuses.get("ast_quality", "completed")
    ast_sec_status = statuses.get("ast_security", "completed")
    ruff_status = statuses.get("ruff", "completed")

    arch_blockers: list[str] = []
    if not architecture_metrics_complete:
        arch_blockers.append("Architecture graph/dependency metrics were truncated.")
    if m3_status in {"failed", "partial", "disabled", "unavailable"}:
        arch_blockers.append(f"M3 parser coverage is '{m3_status}'.")
    if not findings_collection_complete:
        arch_blockers.append("Finding collection was truncated before scoring.")

    maint_blockers: list[str] = []
    if ast_qual_status != "completed":
        maint_blockers.append(f"AST quality scanner status is '{ast_qual_status}'.")
    if ruff_status != "completed":
        maint_blockers.append(f"Ruff scanner status is '{ruff_status}' (missing diagnostics).")
    if coverage.failed_files > 0 or coverage.truncated:
        maint_blockers.append("Some analyzable files were truncated or failed analysis.")
    if not findings_collection_complete:
        maint_blockers.append("Finding collection was truncated before scoring.")

    sec_blockers: list[str] = []
    if ast_sec_status != "completed":
        sec_blockers.append(f"AST security scanner status is '{ast_sec_status}'.")
    if ruff_status != "completed":
        sec_blockers.append(f"Ruff scanner status is '{ruff_status}' (missing diagnostics).")
    if coverage.failed_files > 0 or coverage.truncated:
        sec_blockers.append("Some analyzable files were truncated or failed analysis.")
    if not findings_collection_complete:
        sec_blockers.append("Finding collection was truncated before scoring.")

    arch_score: float | None = None
    maint_score: float | None = None
    sec_score: float | None = None
    categories: list[CategoryScoreDetailSchema] = []

    if arch_blockers:
        reason = "; ".join(arch_blockers)
        categories.append(
            CategoryScoreDetailSchema(
                category="architecture",
                score=None,
                weight=CATEGORY_WEIGHTS["architecture"],
                status="insufficient_evidence",
                deduction_points=0.0,
                factors=arch_blockers[:20],
                rationale=reason[:500],
            )
        )
    else:
        arch_score, arch_ded, arch_factors = _score_category(
            score_category="architecture",
            findings=deduped_findings,
        )
        categories.append(
            CategoryScoreDetailSchema(
                category="architecture",
                score=arch_score,
                weight=CATEGORY_WEIGHTS["architecture"],
                status="scored",
                deduction_points=arch_ded,
                factors=arch_factors,
                rationale=(
                    f"Computed from M3 architecture indicators "
                    f"(deductions: -{arch_ded} pts; isolated files excluded)."
                ),
            )
        )

    if maint_blockers:
        reason = "; ".join(maint_blockers)
        categories.append(
            CategoryScoreDetailSchema(
                category="maintainability",
                score=None,
                weight=CATEGORY_WEIGHTS["maintainability"],
                status="insufficient_evidence",
                deduction_points=0.0,
                factors=maint_blockers[:20],
                rationale=reason[:500],
            )
        )
    else:
        maint_score, maint_ded, maint_factors = _score_category(
            score_category="maintainability",
            findings=deduped_findings,
        )
        categories.append(
            CategoryScoreDetailSchema(
                category="maintainability",
                score=maint_score,
                weight=CATEGORY_WEIGHTS["maintainability"],
                status="scored",
                deduction_points=maint_ded,
                factors=maint_factors,
                rationale=(
                    f"Computed from AST quality and Ruff B/F/E diagnostics "
                    f"(deductions: -{maint_ded} pts)."
                ),
            )
        )

    if sec_blockers:
        reason = "; ".join(sec_blockers)
        categories.append(
            CategoryScoreDetailSchema(
                category="security",
                score=None,
                weight=CATEGORY_WEIGHTS["security"],
                status="insufficient_evidence",
                deduction_points=0.0,
                factors=sec_blockers[:20],
                rationale=reason[:500],
            )
        )
    else:
        sec_score, sec_ded, sec_factors = _score_category(
            score_category="security",
            findings=deduped_findings,
        )
        categories.append(
            CategoryScoreDetailSchema(
                category="security",
                score=sec_score,
                weight=CATEGORY_WEIGHTS["security"],
                status="scored",
                deduction_points=sec_ded,
                factors=sec_factors,
                rationale=(
                    f"Computed from potential security findings (AST + Ruff S-rules; "
                    f"deductions: -{sec_ded} pts)."
                ),
            )
        )

    # Never silently renormalize missing category weights into an overall score.
    all_categories_scored = (
        arch_score is not None and maint_score is not None and sec_score is not None
    )
    if all_categories_scored:
        assert arch_score is not None and maint_score is not None and sec_score is not None
        overall = round(
            CATEGORY_WEIGHTS["security"] * sec_score
            + CATEGORY_WEIGHTS["maintainability"] * maint_score
            + CATEGORY_WEIGHTS["architecture"] * arch_score,
            2,
        )
        insufficient_reason = None
        is_complete_score = coverage.is_complete_coverage
    else:
        overall = None
        is_complete_score = False
        reasons = [*sec_blockers, *maint_blockers, *arch_blockers]
        deduped_reasons = list(dict.fromkeys(reasons))
        insufficient_reason = (
            "Overall health score omitted because required coverage is incomplete "
            "(missing category weights are never renormalized): "
            + "; ".join(deduped_reasons)
        )[:500]

    return ScoreBreakdownSchema(
        health_score=overall,
        architecture_score=arch_score,
        maintainability_score=maint_score,
        security_score=sec_score,
        is_complete_score=is_complete_score,
        insufficient_evidence_reason=insufficient_reason,
        categories=categories,
        methodology_summary=methodology,
    )
