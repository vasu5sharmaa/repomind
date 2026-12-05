"""Pydantic schemas for Milestone 3 code parsing, symbols, imports, and dependencies."""

from datetime import datetime

from pydantic import BaseModel, Field


class ParseRepositoryRequest(BaseModel):
    """Optional request payload for POST /api/repositories/{repository_id}/parse."""

    force_reparse: bool = Field(
        default=False,
        description="Re-run parsing atomically and replace prior successful parse results.",
    )


class ParsedFileSummary(BaseModel):
    """Parse outcome for a single scanned repository file."""

    file_path: str
    language: str | None
    parse_status: str
    error_message: str | None = None
    symbol_count: int
    import_count: int


class ParseRepositoryResponse(BaseModel):
    """Summary returned by POST /api/repositories/{repository_id}/parse."""

    repository_id: str
    parse_run_id: str
    status: str
    parsed_files_count: int
    failed_files_count: int
    skipped_files_count: int
    unsupported_files_count: int
    total_symbols: int
    total_dependencies: int
    circular_cycles_count: int
    parsed_at: datetime
    file_results: list[ParsedFileSummary] = Field(default_factory=list)


class ParseStatusResponse(BaseModel):
    """Read-only status summary returned by GET /api/repositories/{repository_id}/parse/status."""

    repository_id: str
    status: str  # not_parsed | completed | failed
    parse_run_id: str | None = None
    parsed_files_count: int = 0
    failed_files_count: int = 0
    skipped_files_count: int = 0
    unsupported_files_count: int = 0
    total_symbols: int = 0
    total_dependencies: int = 0
    circular_cycles_count: int = 0
    parsed_at: datetime | None = None
    error_message: str | None = None


class SymbolArgumentSchema(BaseModel):
    """Function or method parameter details."""

    name: str
    kind: str
    annotation: str | None = None
    has_default: bool = False


class CodeSymbolItem(BaseModel):
    """Extracted symbol record with exact source line range for citations."""

    file_path: str
    kind: str
    name: str
    qualified_name: str
    parent_symbol: str | None = None
    start_line: int
    end_line: int
    arguments: list[SymbolArgumentSchema] = Field(default_factory=list)
    decorators: list[str] = Field(default_factory=list)
    return_annotation: str | None = None
    docstring: str | None = None
    is_async: bool = False


class RepositorySymbolsResponse(BaseModel):
    """Paginated list of extracted code symbols for a repository."""

    repository_id: str
    total: int
    limit: int
    offset: int
    symbols: list[CodeSymbolItem]


class CodeImportItem(BaseModel):
    """Single import statement and its resolution classification."""

    source_file: str
    target_file: str | None = None
    target_module: str
    imported_names: list[str] = Field(default_factory=list)
    category: str
    resolution_status: str
    relative_level: int
    line_number: int


class RepositoryImportsResponse(BaseModel):
    """Paginated list of extracted imports for a repository."""

    repository_id: str
    total: int
    limit: int
    offset: int
    imports: list[CodeImportItem]


class FileDependencyEdgeSchema(BaseModel):
    """Directed file-to-file internal dependency edge."""

    source_file: str
    target_file: str
    imported_modules: list[str]
    line_numbers: list[int]


class RepositoryDependenciesResponse(BaseModel):
    """Repository-level dependency graph, external packages, and circular import report."""

    repository_id: str
    total_internal_edges: int
    limit: int = 500
    offset: int = 0
    edges_truncated: bool = False
    file_edges: list[FileDependencyEdgeSchema]
    external_packages: list[str]
    stdlib_modules: list[str]
    unresolved_imports: list[str]
    circular_cycles: list[list[str]]
    strongly_connected_groups: list[list[str]]
    cycles_truncated: bool = False
