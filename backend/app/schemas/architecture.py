"""Pydantic v2 request and response contracts for Milestone 6 analysis and architecture views.

Reserved Phase 4 API routes (not mounted in Phase 1):
- POST /api/repositories/{repository_id}/analysis/run
- GET  /api/repositories/{repository_id}/architecture/graph
- GET  /api/repositories/{repository_id}/analysis/summary
- GET  /api/repositories/{repository_id}/analysis/findings
"""

from datetime import datetime
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER = (
    "Static analysis findings are automated heuristics generated without executing "
    "repository code. Security items represent potential security findings requiring manual "
    "review rather than confirmed vulnerabilities, and partial scanner or language coverage "
    "may produce false positives or false negatives."
)

AnalysisRunStatus = Literal["pending", "running", "completed", "failed"]
FindingSource = Literal["architecture", "ast_quality", "ast_security", "ruff"]
FindingCategory = Literal["architecture", "quality", "security"]
FindingSeverity = Literal["critical", "high", "medium", "low", "info"]
FindingConfidence = Literal["high", "medium", "low"]
ScannerExecutionStatus = Literal[
    "completed",
    "partial",
    "disabled",
    "unavailable",
    "failed",
    "skipped",
]
ScoreStatus = Literal["scored", "insufficient_evidence", "partial"]
GraphView = Literal["file", "package", "symbol"]
GraphNodeType = Literal["package", "file", "symbol", "external_package"]
GraphEdgeType = Literal[
    "internal_import",
    "external_import",
    "package_dependency",
    "contains_file",
    "contains_symbol",
]
GraphRelationshipKind = Literal["dependency", "containment", "aggregation"]

_EXPECTED_EDGE_RELATIONSHIP: dict[str, str] = {
    "internal_import": "dependency",
    "external_import": "dependency",
    "package_dependency": "aggregation",
    "contains_file": "containment",
    "contains_symbol": "containment",
}


def _validate_relative_repo_path(raw_path: str | None) -> str | None:
    """Validate that an optional repository path is strictly repo-relative POSIX."""
    if raw_path is None:
        return None
    cleaned = raw_path.strip()
    if not cleaned:
        raise ValueError("Path must not be blank when provided.")
    if "\x00" in cleaned or "\\" in cleaned:
        raise ValueError("Path must use forward slashes without NUL bytes or backslashes.")
    is_drive_path = len(cleaned) >= 2 and cleaned[1] == ":" and cleaned[0].isalpha()
    if cleaned.startswith("/") or is_drive_path:
        raise ValueError("Path must be strictly repository-relative, not absolute.")
    posix = PurePosixPath(cleaned)
    if any(part == ".." for part in posix.parts):
        raise ValueError("Path must not contain parent-directory traversal ('..') segments.")
    return posix.as_posix()


def _validate_stable_identifier(value: str, *, field_name: str) -> str:
    stripped = value.strip()
    if not stripped or any(ch.isspace() or ord(ch) < 32 for ch in stripped):
        raise ValueError(f"{field_name} must be a non-empty identifier without whitespace.")
    return stripped


class SeverityCountsSchema(BaseModel):
    """Finding counts grouped by severity."""

    critical: int = Field(default=0, ge=0)
    high: int = Field(default=0, ge=0)
    medium: int = Field(default=0, ge=0)
    low: int = Field(default=0, ge=0)
    info: int = Field(default=0, ge=0)
    total: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_total(self) -> "SeverityCountsSchema":
        expected = self.critical + self.high + self.medium + self.low + self.info
        if self.total != expected:
            raise ValueError(f"Severity total ({self.total}) must equal bucket sum ({expected}).")
        return self


class CategoryCountsSchema(BaseModel):
    """Finding counts grouped by analysis category."""

    architecture: int = Field(default=0, ge=0)
    quality: int = Field(default=0, ge=0)
    security: int = Field(default=0, ge=0)
    total: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_total(self) -> "CategoryCountsSchema":
        expected = self.architecture + self.quality + self.security
        if self.total != expected:
            raise ValueError(f"Category total ({self.total}) must equal bucket sum ({expected}).")
        return self


class ScannerExecutionStatusSchema(BaseModel):
    """Execution outcome for an individual static scanner or analyzer component."""

    scanner: str = Field(..., min_length=1, max_length=64)
    status: ScannerExecutionStatus
    version: str | None = Field(default=None, max_length=64)
    files_scanned: int = Field(default=0, ge=0)
    findings_count: int = Field(default=0, ge=0)
    truncated: bool = False
    detail: str | None = Field(default=None, max_length=300)


class AnalysisCoverageSchema(BaseModel):
    """Transparent file-coverage, language-support, and scanner-execution breakdown."""

    total_repo_files: int = Field(default=0, ge=0)
    fully_analyzed_files: int = Field(default=0, ge=0)
    partially_analyzed_files: int = Field(default=0, ge=0)
    unsupported_language_files: int = Field(default=0, ge=0)
    skipped_files: int = Field(default=0, ge=0)
    failed_files: int = Field(default=0, ge=0)
    coverage_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    is_complete_coverage: bool = False
    scanner_statuses: list[ScannerExecutionStatusSchema] = Field(
        default_factory=list,
        max_length=16,
    )
    truncated: bool = False
    truncation_reasons: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _validate_coverage_partition(self) -> "AnalysisCoverageSchema":
        partition_sum = (
            self.fully_analyzed_files
            + self.partially_analyzed_files
            + self.unsupported_language_files
            + self.skipped_files
            + self.failed_files
        )
        if partition_sum > self.total_repo_files:
            raise ValueError(
                "Sum of analyzed, partial, unsupported, skipped, and failed files "
                "must not exceed total_repo_files."
            )
        if self.total_repo_files == 0 and self.coverage_ratio is not None:
            raise ValueError("coverage_ratio must be None when total_repo_files is 0.")
        if self.is_complete_coverage and (
            self.partially_analyzed_files > 0
            or self.failed_files > 0
            or self.truncated
            or any(
                item.status in {"disabled", "unavailable", "failed", "partial"}
                for item in self.scanner_statuses
            )
        ):
            raise ValueError(
                "is_complete_coverage cannot be True when files failed/partial, results are "
                "truncated, or any scanner is partial/disabled/unavailable/failed."
            )
        return self


class CategoryScoreDetailSchema(BaseModel):
    """Transparent scoring breakdown for one health category."""

    category: Literal["architecture", "maintainability", "security"]
    score: float | None = Field(default=None, ge=0.0, le=100.0)
    weight: float = Field(..., ge=0.0, le=1.0)
    status: ScoreStatus
    deduction_points: float = Field(default=0.0, ge=0.0, le=100.0)
    factors: list[str] = Field(default_factory=list, max_length=20)
    rationale: str = Field(..., min_length=1, max_length=500)

    @model_validator(mode="after")
    def _validate_status_score(self) -> "CategoryScoreDetailSchema":
        if self.status == "insufficient_evidence" and self.score is not None:
            raise ValueError("Category score must be None when status is insufficient_evidence.")
        if self.status != "insufficient_evidence" and self.score is None:
            raise ValueError(
                "Category score must be provided unless status is insufficient_evidence."
            )
        return self


class ScoreBreakdownSchema(BaseModel):
    """Explainable health and category scores with explicit insufficient-evidence handling."""

    health_score: float | None = Field(default=None, ge=0.0, le=100.0)
    architecture_score: float | None = Field(default=None, ge=0.0, le=100.0)
    maintainability_score: float | None = Field(default=None, ge=0.0, le=100.0)
    security_score: float | None = Field(default=None, ge=0.0, le=100.0)
    is_complete_score: bool = False
    insufficient_evidence_reason: str | None = Field(default=None, max_length=500)
    categories: list[CategoryScoreDetailSchema] = Field(default_factory=list, max_length=10)
    methodology_summary: str = Field(..., min_length=1, max_length=1000)

    @model_validator(mode="after")
    def _validate_score_integrity(self) -> "ScoreBreakdownSchema":
        if self.is_complete_score and self.health_score is None:
            raise ValueError("is_complete_score cannot be True when health_score is None.")
        if self.is_complete_score and self.insufficient_evidence_reason is not None:
            raise ValueError(
                "is_complete_score cannot be True when insufficient_evidence_reason is set."
            )
        if self.insufficient_evidence_reason and self.health_score == 100.0:
            raise ValueError(
                "Incomplete analysis with insufficient_evidence_reason must not report 100.0."
            )
        return self


class AnalyzeRepositoryRequest(BaseModel):
    """Request payload for POST /api/repositories/{repository_id}/analysis/run."""

    force_reanalyze: bool = False
    include_ruff: bool = True


class AnalyzeRepositoryResponse(BaseModel):
    """Response payload for POST /api/repositories/{repository_id}/analysis/run."""

    repository_id: str
    analysis_run_id: str
    parse_run_id: str | None = None
    status: AnalysisRunStatus
    is_active: bool
    is_stale: bool
    repo_fingerprint: str = Field(..., min_length=16, max_length=64)
    analyzer_version: str = Field(..., min_length=1, max_length=32)
    scores: ScoreBreakdownSchema
    severity_counts: SeverityCountsSchema
    category_counts: CategoryCountsSchema
    coverage: AnalysisCoverageSchema
    circular_dependency_count: int = Field(default=0, ge=0)
    findings_truncated: bool = False
    analyzed_at: datetime | None = None
    disclaimer: str = NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER

    @model_validator(mode="after")
    def _validate_run_scores_and_coverage(self) -> "AnalyzeRepositoryResponse":
        _validate_summary_score_invariants(
            status=self.status,
            coverage=self.coverage,
            scores=self.scores,
        )
        return self


class AnalysisSummaryResponse(BaseModel):
    """Response payload for GET /api/repositories/{repository_id}/analysis/summary."""

    repository_id: str
    analysis_run_id: str
    parse_run_id: str | None = None
    status: AnalysisRunStatus
    is_active: bool
    is_stale: bool
    repo_fingerprint: str = Field(..., min_length=16, max_length=64)
    analyzer_version: str = Field(..., min_length=1, max_length=32)
    config_fingerprint: str = Field(..., min_length=16, max_length=64)
    tool_versions: dict[str, str | None] = Field(default_factory=dict, max_length=16)
    scores: ScoreBreakdownSchema
    severity_counts: SeverityCountsSchema
    category_counts: CategoryCountsSchema
    coverage: AnalysisCoverageSchema
    graph_summary: dict[str, int] = Field(default_factory=dict, max_length=20)
    findings_truncated: bool = False
    analyzed_at: datetime | None = None
    disclaimer: str = NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER

    @model_validator(mode="after")
    def _validate_summary_scores_and_coverage(self) -> "AnalysisSummaryResponse":
        _validate_summary_score_invariants(
            status=self.status,
            coverage=self.coverage,
            scores=self.scores,
        )
        return self


def _validate_summary_score_invariants(
    *,
    status: str,
    coverage: AnalysisCoverageSchema,
    scores: ScoreBreakdownSchema,
) -> None:
    if status != "completed" and scores.health_score is not None:
        raise ValueError("Incomplete or failed analysis runs must keep health_score as None.")
    analyzed_files = coverage.fully_analyzed_files + coverage.partially_analyzed_files
    if analyzed_files == 0 and scores.health_score is not None:
        raise ValueError(
            "Zero analyzed files cannot produce a numeric health_score; health_score must be None."
        )
    if not coverage.is_complete_coverage and scores.is_complete_score:
        raise ValueError("scores.is_complete_score cannot be True when coverage is incomplete.")


class FindingEvidenceSchema(BaseModel):
    """Bounded, sanitized evidence metadata associated with a finding."""

    snippet: str | None = Field(default=None, max_length=400)
    redacted: bool = False
    context_tags: list[str] = Field(default_factory=list, max_length=10)
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=10)

    @field_validator("context_tags")
    @classmethod
    def _validate_tags(cls, tags: list[str]) -> list[str]:
        return [tag.strip()[:64] for tag in tags if tag.strip()]


class AnalysisFindingItem(BaseModel):
    """Single architecture, quality, or potential security finding item."""

    id: int = Field(..., ge=1)
    rule_id: str = Field(..., min_length=2, max_length=64)
    source: FindingSource
    category: FindingCategory
    severity: FindingSeverity
    confidence: FindingConfidence
    file_path: str | None = Field(default=None, max_length=1024)
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    symbol_name: str | None = Field(default=None, max_length=255)
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(..., min_length=1, max_length=2000)
    remediation: str = Field(..., min_length=1, max_length=2000)
    evidence: FindingEvidenceSchema = Field(default_factory=FindingEvidenceSchema)

    @field_validator("rule_id")
    @classmethod
    def _validate_rule_id(cls, value: str) -> str:
        return _validate_stable_identifier(value, field_name="rule_id")

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, value: str | None) -> str | None:
        return _validate_relative_repo_path(value)

    @model_validator(mode="after")
    def _validate_location(self) -> "AnalysisFindingItem":
        if self.line_end is not None and self.line_start is None:
            raise ValueError("line_end cannot be set without line_start.")
        if (
            self.line_start is not None
            and self.line_end is not None
            and self.line_end < self.line_start
        ):
            raise ValueError("line_end must be greater than or equal to line_start.")
        if self.line_start is not None and self.file_path is None:
            raise ValueError("line_start requires a verified repository-relative file_path.")
        return self


class AnalysisFindingsResponse(BaseModel):
    """Paginated response payload for GET /api/repositories/{repository_id}/analysis/findings."""

    repository_id: str
    analysis_run_id: str
    is_stale: bool
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1, le=200)
    offset: int = Field(..., ge=0)
    truncated: bool = False
    severity_counts: SeverityCountsSchema
    items: list[AnalysisFindingItem] = Field(default_factory=list, max_length=200)
    disclaimer: str = NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER


class ArchitectureGraphQuery(BaseModel):
    """Query parameters contract for GET /api/repositories/{repository_id}/architecture/graph."""

    view: GraphView = "file"
    focus_path: str | None = Field(default=None, max_length=1024)
    include_external: bool = False
    include_cycles_only: bool = False
    max_nodes: int = Field(default=120, ge=1, le=1000)
    max_edges: int = Field(default=350, ge=1, le=3000)

    @field_validator("focus_path")
    @classmethod
    def _validate_focus_path(cls, value: str | None) -> str | None:
        return _validate_relative_repo_path(value)

    @model_validator(mode="after")
    def _validate_view_requirements(self) -> "ArchitectureGraphQuery":
        if self.view == "symbol" and self.focus_path is None:
            raise ValueError("focus_path is required when graph view is 'symbol'.")
        return self


class GraphPositionSchema(BaseModel):
    """Deterministic 2D layout coordinate for React Flow rendering."""

    x: float
    y: float


class GraphNodeDataSchema(BaseModel):
    """Bounded architectural metadata attached to a graph node."""

    file_path: str | None = Field(default=None, max_length=1024)
    package_name: str | None = Field(default=None, max_length=255)
    group_kind: Literal["python_package", "directory_group"] | None = None
    language: str | None = Field(default=None, max_length=64)
    symbol_kind: str | None = Field(default=None, max_length=64)
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    line_count: int | None = Field(default=None, ge=0)
    symbol_count: int = Field(default=0, ge=0)
    member_count: int | None = Field(default=None, ge=0)
    in_degree: int = Field(default=0, ge=0)
    out_degree: int = Field(default=0, ge=0)
    is_important: bool = False
    in_cycle: bool = False
    finding_counts: SeverityCountsSchema | None = None

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, value: str | None) -> str | None:
        return _validate_relative_repo_path(value)

    @model_validator(mode="after")
    def _validate_line_range(self) -> "GraphNodeDataSchema":
        if self.line_end is not None and self.line_start is None:
            raise ValueError("line_end cannot be set without line_start.")
        if (
            self.line_start is not None
            and self.line_end is not None
            and self.line_end < self.line_start
        ):
            raise ValueError("line_end must be greater than or equal to line_start.")
        return self


class GraphNodeSchema(BaseModel):
    """React Flow compatible architecture node with stable ID and explicit node type."""

    id: str = Field(..., min_length=1, max_length=512)
    type: GraphNodeType
    label: str = Field(..., min_length=1, max_length=255)
    position: GraphPositionSchema
    data: GraphNodeDataSchema

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        return _validate_stable_identifier(value, field_name="node id")


class GraphEdgeDataSchema(BaseModel):
    """Bounded edge evidence metadata distinguishing dependencies from containment."""

    imported_modules: list[str] = Field(default_factory=list, max_length=50)
    line_numbers: list[int] = Field(default_factory=list, max_length=50)
    weight: int = Field(default=1, ge=1)
    is_cycle: bool = False


class GraphEdgeSchema(BaseModel):
    """React Flow compatible architecture edge with explicit semantic relationship kind."""

    id: str = Field(..., min_length=1, max_length=512)
    source: str = Field(..., min_length=1, max_length=512)
    target: str = Field(..., min_length=1, max_length=512)
    type: GraphEdgeType
    relationship_kind: GraphRelationshipKind
    animated: bool = False
    data: GraphEdgeDataSchema = Field(default_factory=GraphEdgeDataSchema)

    @field_validator("id", "source", "target")
    @classmethod
    def _validate_identifiers(cls, value: str, info) -> str:
        return _validate_stable_identifier(value, field_name=info.field_name)

    @model_validator(mode="after")
    def _validate_relationship_semantics(self) -> "GraphEdgeSchema":
        expected_kind = _EXPECTED_EDGE_RELATIONSHIP[self.type]
        if self.relationship_kind != expected_kind:
            raise ValueError(
                f"Edge type '{self.type}' requires relationship_kind='{expected_kind}', "
                f"got '{self.relationship_kind}'."
            )
        if self.relationship_kind == "containment" and self.source == self.target:
            raise ValueError("Containment edges must not form self-loops.")
        if self.relationship_kind == "containment" and (self.data.is_cycle or self.animated):
            raise ValueError("Containment edges must not be marked as cycle/animated edges.")
        return self


class GraphMetricsSchema(BaseModel):
    """Explicit separation of full-repository graph counts vs returned bounded subgraph counts."""

    full_node_count: int = Field(..., ge=0)
    full_edge_count: int = Field(..., ge=0)
    full_file_count: int = Field(..., ge=0)
    full_package_count: int = Field(..., ge=0)
    isolated_node_count: int = Field(default=0, ge=0)
    circular_dependency_count: int = Field(default=0, ge=0)
    scc_group_count: int = Field(default=0, ge=0)
    returned_node_count: int = Field(..., ge=0)
    returned_edge_count: int = Field(..., ge=0)

    @model_validator(mode="after")
    def _validate_returned_vs_full(self) -> "GraphMetricsSchema":
        if self.returned_node_count > self.full_node_count:
            raise ValueError("returned_node_count must not exceed full_node_count.")
        if self.returned_edge_count > self.full_edge_count:
            raise ValueError("returned_edge_count must not exceed full_edge_count.")
        return self


class ArchitectureGraphResponse(BaseModel):
    """Bounded React Flow architecture graph response."""

    repository_id: str
    parse_run_id: str
    analysis_run_id: str | None = None
    view: GraphView
    focus_path: str | None = Field(default=None, max_length=1024)
    nodes: list[GraphNodeSchema] = Field(default_factory=list, max_length=1000)
    edges: list[GraphEdgeSchema] = Field(default_factory=list, max_length=3000)
    cycles: list[list[str]] = Field(default_factory=list, max_length=50)
    scc_groups: list[list[str]] = Field(default_factory=list, max_length=50)
    cycles_truncated: bool = False
    metrics: GraphMetricsSchema
    truncated: bool = False
    truncation_reason: str | None = Field(default=None, max_length=500)
    coverage: AnalysisCoverageSchema
    disclaimer: str = NON_AUTHORITATIVE_ANALYSIS_DISCLAIMER

    @field_validator("focus_path")
    @classmethod
    def _validate_focus_path(cls, value: str | None) -> str | None:
        return _validate_relative_repo_path(value)

    @model_validator(mode="after")
    def _validate_graph_consistency(self) -> "ArchitectureGraphResponse":
        if self.view == "symbol" and self.focus_path is None:
            raise ValueError("focus_path is required when graph view is 'symbol'.")

        node_ids = [node.id for node in self.nodes]
        node_id_set = set(node_ids)
        if len(node_id_set) != len(node_ids):
            raise ValueError("Graph node IDs must be unique.")

        edge_ids = [edge.id for edge in self.edges]
        if len(set(edge_ids)) != len(edge_ids):
            raise ValueError("Graph edge IDs must be unique.")

        for edge in self.edges:
            if edge.source not in node_id_set or edge.target not in node_id_set:
                raise ValueError(
                    f"Edge '{edge.id}' references missing node(s) outside returned nodes."
                )

        if self.metrics.returned_node_count != len(self.nodes):
            raise ValueError("metrics.returned_node_count must match len(nodes).")
        if self.metrics.returned_edge_count != len(self.edges):
            raise ValueError("metrics.returned_edge_count must match len(edges).")
        if self.truncated and not (self.truncation_reason and self.truncation_reason.strip()):
            raise ValueError("truncation_reason is required when truncated is True.")

        return self
