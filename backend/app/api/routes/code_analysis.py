"""API routes for repository code parsing, symbols, imports, and dependency analysis."""

import json

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_db, get_parsing_service
from app.schemas.code_analysis import (
    CodeImportItem,
    CodeSymbolItem,
    FileDependencyEdgeSchema,
    ParsedFileSummary,
    ParseRepositoryRequest,
    ParseRepositoryResponse,
    ParseStatusResponse,
    RepositoryDependenciesResponse,
    RepositoryImportsResponse,
    RepositorySymbolsResponse,
    SymbolArgumentSchema,
)
from app.services.parsing_service import CodeParsingService

router = APIRouter(prefix="/repositories", tags=["Code Analysis"])


@router.post(
    "/{repository_id}/parse",
    response_model=ParseRepositoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Parse repository source code and extract dependencies",
    description=(
        "Statically parses supported files (Python AST), resolves internal/relative/external "
        "imports, detects circular import SCCs, and persists symbols and dependencies atomically."
    ),
)
def parse_repository(
    repository_id: str,
    payload: ParseRepositoryRequest | None = Body(default=None),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
    service: CodeParsingService = Depends(get_parsing_service),  # noqa: B008
) -> ParseRepositoryResponse:
    """Trigger code parsing and dependency extraction for an ingested repository."""
    force_reparse = payload.force_reparse if payload is not None else False
    parse_run, parsed_files = service.parse_repository(
        db,
        repository_id,
        force_reparse=force_reparse,
    )
    cycles = json.loads(parse_run.circular_cycles_json or "[]")
    return ParseRepositoryResponse(
        repository_id=parse_run.repository_id,
        parse_run_id=parse_run.id,
        status=parse_run.status,
        parsed_files_count=parse_run.parsed_files_count,
        failed_files_count=parse_run.failed_files_count,
        skipped_files_count=parse_run.skipped_files_count,
        unsupported_files_count=parse_run.unsupported_files_count,
        total_symbols=parse_run.total_symbols,
        total_dependencies=parse_run.total_dependencies,
        circular_cycles_count=len(cycles),
        parsed_at=parse_run.parsed_at,
        file_results=[
            ParsedFileSummary(
                file_path=item.file_path,
                language=item.language,
                parse_status=item.parse_status,
                error_message=item.error_message,
                symbol_count=item.symbol_count,
                import_count=item.import_count,
            )
            for item in parsed_files
        ],
    )


@router.get(
    "/{repository_id}/parse/status",
    response_model=ParseStatusResponse,
    summary="Get read-only code parsing status",
)
def get_parse_status(
    repository_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    service: CodeParsingService = Depends(get_parsing_service),  # noqa: B008
) -> ParseStatusResponse:
    """Return persisted M3 parse-run status and counts without triggering parsing."""
    parse_run = service.get_parse_status(db, repository_id)
    if parse_run is None:
        return ParseStatusResponse(repository_id=repository_id, status="not_parsed")

    cycles = json.loads(parse_run.circular_cycles_json or "[]")
    return ParseStatusResponse(
        repository_id=repository_id,
        status=parse_run.status,
        parse_run_id=parse_run.id,
        parsed_files_count=parse_run.parsed_files_count,
        failed_files_count=parse_run.failed_files_count,
        skipped_files_count=parse_run.skipped_files_count,
        unsupported_files_count=parse_run.unsupported_files_count,
        total_symbols=parse_run.total_symbols,
        total_dependencies=parse_run.total_dependencies,
        circular_cycles_count=len(cycles),
        parsed_at=parse_run.parsed_at,
        error_message=parse_run.error_message,
    )


@router.get(
    "/{repository_id}/symbols",
    response_model=RepositorySymbolsResponse,
    summary="List extracted code symbols",
)
def get_repository_symbols(
    repository_id: str,
    file_path: str | None = Query(
        default=None,
        max_length=1024,
        description="Filter symbols by exact relative file path.",
    ),
    kind: str | None = Query(
        default=None,
        max_length=64,
        description="Filter by symbol kind (function, async_function, class, method, etc.).",
    ),
    name: str | None = Query(
        default=None,
        max_length=255,
        description="Case-insensitive substring filter on symbol name.",
    ),
    limit: int = Query(default=200, ge=1, le=1000, description="Maximum symbols to return."),
    offset: int = Query(default=0, ge=0, description="Pagination offset."),
    db: Session = Depends(get_db),  # noqa: B008
    service: CodeParsingService = Depends(get_parsing_service),  # noqa: B008
) -> RepositorySymbolsResponse:
    """Return extracted functions, classes, methods, and module definitions with line numbers."""
    rows, total = service.list_symbols(
        db,
        repository_id,
        file_path=file_path,
        kind=kind,
        name=name,
        limit=limit,
        offset=offset,
    )
    return RepositorySymbolsResponse(
        repository_id=repository_id,
        total=total,
        limit=limit,
        offset=offset,
        symbols=[
            CodeSymbolItem(
                file_path=sym.file_path,
                kind=sym.kind,
                name=sym.name,
                qualified_name=sym.qualified_name,
                parent_symbol=sym.parent_symbol,
                start_line=sym.start_line,
                end_line=sym.end_line,
                arguments=[
                    SymbolArgumentSchema(**arg)
                    for arg in json.loads(sym.arguments_json or "[]")
                ],
                decorators=json.loads(sym.decorators_json or "[]"),
                return_annotation=sym.return_annotation,
                docstring=sym.docstring,
                is_async=sym.is_async,
            )
            for sym in rows
        ],
    )


@router.get(
    "/{repository_id}/imports",
    response_model=RepositoryImportsResponse,
    summary="List extracted imports",
)
def get_repository_imports(
    repository_id: str,
    file_path: str | None = Query(
        default=None,
        max_length=1024,
        description="Filter imports by source file path.",
    ),
    category: str | None = Query(
        default=None,
        max_length=64,
        description="Filter by category (internal, external, stdlib, unresolved).",
    ),
    resolution_status: str | None = Query(
        default=None,
        max_length=64,
        description="Filter by resolution status (resolved, unresolved).",
    ),
    limit: int = Query(default=200, ge=1, le=1000, description="Maximum imports to return."),
    offset: int = Query(default=0, ge=0, description="Pagination offset."),
    db: Session = Depends(get_db),  # noqa: B008
    service: CodeParsingService = Depends(get_parsing_service),  # noqa: B008
) -> RepositoryImportsResponse:
    """Return extracted import statements and dependency classifications."""
    rows, total = service.list_imports(
        db,
        repository_id,
        file_path=file_path,
        category=category,
        resolution_status=resolution_status,
        limit=limit,
        offset=offset,
    )
    return RepositoryImportsResponse(
        repository_id=repository_id,
        total=total,
        limit=limit,
        offset=offset,
        imports=[
            CodeImportItem(
                source_file=dep.source_file,
                target_file=dep.target_file,
                target_module=dep.target_module,
                imported_names=json.loads(dep.imported_names_json or "[]"),
                category=dep.category,
                resolution_status=dep.resolution_status,
                relative_level=dep.relative_level,
                line_number=dep.line_number,
            )
            for dep in rows
        ],
    )


@router.get(
    "/{repository_id}/dependencies",
    response_model=RepositoryDependenciesResponse,
    summary="Get repository dependency graph and circular import report",
)
def get_repository_dependencies(
    repository_id: str,
    limit: int = Query(
        default=500,
        ge=1,
        le=1000,
        description="Maximum internal file-to-file dependency edges to return.",
    ),
    offset: int = Query(default=0, ge=0, description="Pagination offset for file edges."),
    db: Session = Depends(get_db),  # noqa: B008
    service: CodeParsingService = Depends(get_parsing_service),  # noqa: B008
) -> RepositoryDependenciesResponse:
    """Return bounded file-to-file dependency edges, external/stdlib packages, and SCC cycles."""
    parse_run = service.get_dependencies_summary(db, repository_id)
    edges_raw = json.loads(parse_run.file_edges_json or "[]")
    total_edges = len(edges_raw)
    sliced_edges = edges_raw[offset : offset + limit]
    return RepositoryDependenciesResponse(
        repository_id=repository_id,
        total_internal_edges=total_edges,
        limit=limit,
        offset=offset,
        edges_truncated=(offset + len(sliced_edges)) < total_edges,
        file_edges=[FileDependencyEdgeSchema(**edge) for edge in sliced_edges],
        external_packages=json.loads(parse_run.external_packages_json or "[]"),
        stdlib_modules=json.loads(parse_run.stdlib_modules_json or "[]"),
        unresolved_imports=json.loads(parse_run.unresolved_imports_json or "[]"),
        circular_cycles=json.loads(parse_run.circular_cycles_json or "[]"),
        strongly_connected_groups=json.loads(parse_run.scc_groups_json or "[]"),
        cycles_truncated=parse_run.cycles_truncated,
    )
