"""API routes for Milestone 6 architecture graphs, static analysis, and findings."""

from fastapi import APIRouter, Body, Depends, Query, status
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.dependencies import get_architecture_analysis_service, get_db
from app.core.exceptions import InvalidGraphViewError
from app.schemas.architecture import (
    AnalysisFindingsResponse,
    AnalysisSummaryResponse,
    AnalyzeRepositoryRequest,
    AnalyzeRepositoryResponse,
    ArchitectureGraphQuery,
    ArchitectureGraphResponse,
    GraphView,
)
from app.services.architecture_analysis_service import ArchitectureAnalysisService

router = APIRouter(prefix="/repositories", tags=["Architecture & Static Analysis"])


@router.post(
    "/{repository_id}/analysis/run",
    response_model=AnalyzeRepositoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Run static architecture, quality, and potential security analysis",
    description=(
        "Executes deterministic architecture, AST quality/security, and optional isolated Ruff "
        "analysis over a completed M3-parsed repository without executing repository code."
    ),
)
def run_repository_analysis(
    repository_id: str,
    payload: AnalyzeRepositoryRequest | None = Body(default=None),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
    service: ArchitectureAnalysisService = Depends(get_architecture_analysis_service),  # noqa: B008
) -> AnalyzeRepositoryResponse:
    """Trigger or reuse generation-based static analysis for a parsed repository."""
    req = payload or AnalyzeRepositoryRequest()
    return service.run_analysis(
        db,
        repository_id,
        force_reanalyze=req.force_reanalyze,
        include_ruff=req.include_ruff,
    )


@router.get(
    "/{repository_id}/architecture/graph",
    response_model=ArchitectureGraphResponse,
    summary="Project bounded React Flow architecture graph",
    description=(
        "Projects file, package, or symbol graphs directly from persisted M3 parse data. "
        "Attaches non-stale active M6 finding counts when available."
    ),
)
def get_repository_architecture_graph(
    repository_id: str,
    view: GraphView = Query(  # noqa: B008
        default="file",
        description="Graph projection view: file, package, or symbol.",
    ),
    focus_path: str | None = Query(
        default=None,
        max_length=1024,
        description="Relative file or directory focus target (required when view='symbol').",
    ),
    include_external: bool = Query(
        default=False,
        description="Include declared external dependency package nodes.",
    ),
    include_cycles_only: bool = Query(
        default=False,
        description="Restrict graph to cyclic SCC nodes and edges.",
    ),
    max_nodes: int = Query(
        default=120,
        ge=1,
        le=1000,
        description="Maximum nodes to return cleanly.",
    ),
    max_edges: int = Query(
        default=350,
        ge=1,
        le=3000,
        description="Maximum edges to return cleanly.",
    ),
    db: Session = Depends(get_db),  # noqa: B008
    service: ArchitectureAnalysisService = Depends(get_architecture_analysis_service),  # noqa: B008
) -> ArchitectureGraphResponse:
    """Return a bounded, deterministic React Flow architecture graph projection."""
    try:
        query = ArchitectureGraphQuery(
            view=view,
            focus_path=focus_path,
            include_external=include_external,
            include_cycles_only=include_cycles_only,
            max_nodes=max_nodes,
            max_edges=max_edges,
        )
    except ValidationError as exc:
        first_msg = exc.errors()[0].get("msg", "Invalid architecture graph query.")
        raise InvalidGraphViewError(str(first_msg)) from exc

    return service.get_architecture_graph(db, repository_id, query=query)


@router.get(
    "/{repository_id}/analysis/summary",
    response_model=AnalysisSummaryResponse,
    summary="Get active static analysis summary and health breakdown",
)
def get_repository_analysis_summary(
    repository_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    service: ArchitectureAnalysisService = Depends(get_architecture_analysis_service),  # noqa: B008
) -> AnalysisSummaryResponse:
    """Return active M6 summary, coverage, nullable heuristic health scores, and staleness."""
    return service.get_analysis_summary(db, repository_id)


@router.get(
    "/{repository_id}/analysis/findings",
    response_model=AnalysisFindingsResponse,
    summary="List paginated findings from active static analysis",
)
def get_repository_analysis_findings(
    repository_id: str,
    category: str | None = Query(
        default=None,
        max_length=64,
        description="Filter by category (architecture, quality, security).",
    ),
    severity: str | None = Query(
        default=None,
        max_length=64,
        description="Filter by severity (critical, high, medium, low, info).",
    ),
    source: str | None = Query(
        default=None,
        max_length=64,
        description="Filter by scanner source (architecture, ast_quality, ast_security, ruff).",
    ),
    file_path: str | None = Query(
        default=None,
        max_length=1024,
        description="Filter by exact file path or safe directory prefix.",
    ),
    rule_id: str | None = Query(
        default=None,
        max_length=64,
        description="Filter by exact rule ID.",
    ),
    limit: int = Query(default=50, ge=1, le=200, description="Maximum findings per page."),
    offset: int = Query(default=0, ge=0, description="Pagination offset."),
    db: Session = Depends(get_db),  # noqa: B008
    service: ArchitectureAnalysisService = Depends(get_architecture_analysis_service),  # noqa: B008
) -> AnalysisFindingsResponse:
    """List bounded, repository-isolated findings from the active analysis run."""
    return service.list_analysis_findings(
        db,
        repository_id,
        category=category,
        severity=severity,
        source=source,
        file_path=file_path,
        rule_id=rule_id,
        limit=limit,
        offset=offset,
    )
