"""Deterministic pure-Python architecture graph projection engine (Milestone 6 Phase 2).

Consumes persisted M3 parsing and dependency artifacts without executing repository code,
loading repository files from disk, or duplicating M3 parsing/cycle-detection logic.
"""

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from urllib.parse import quote

import networkx as nx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    AnalysisStaleError,
    InvalidGraphViewError,
    RepoMindError,
    RepositoryNotFoundError,
    RepositoryNotParsedError,
    RepositorySecurityError,
)
from app.models.code_analysis import CodeDependency, CodeSymbol, ParsedFile, RepositoryParseRun
from app.models.repository import Repository, RepositoryFile
from app.schemas.architecture import (
    AnalysisCoverageSchema,
    ArchitectureGraphQuery,
    ArchitectureGraphResponse,
    GraphEdgeDataSchema,
    GraphEdgeSchema,
    GraphMetricsSchema,
    GraphNodeDataSchema,
    GraphNodeSchema,
    GraphPositionSchema,
    ScannerExecutionStatusSchema,
)

# Explicit, documented heuristic thresholds for M6 Phase 2 architecture findings.
HIGH_FAN_OUT_THRESHOLD = 10
HIGH_FAN_IN_THRESHOLD = 10
CRITICAL_COUPLING_THRESHOLD = 20

MAX_EDGE_IMPORTED_MODULES = 50
MAX_EDGE_LINE_NUMBERS = 50
MAX_REPORTED_CYCLE_ITEMS = 50
MAX_ISOLATED_FILE_LIST = 100
MAX_SYMBOLS_PER_FOCUS_FILE = 1000


@dataclass(frozen=True)
class ArchitectureFindingDraft:
    """Structured architecture finding generated deterministically from M3 graph metrics."""

    rule_id: str
    severity: str
    confidence: str
    file_path: str | None
    line_start: int | None
    line_end: int | None
    symbol_name: str | None
    title: str
    description: str
    remediation: str
    evidence: dict[str, object] = field(default_factory=dict)
    source: str = "architecture"
    category: str = "architecture"


@dataclass(frozen=True)
class ArchitectureMetricsSummary:
    """Transparent repository-wide architecture metrics without subjective scoring."""

    file_count: int
    python_module_count: int
    verified_package_count: int
    directory_group_count: int
    internal_dependency_count: int
    external_package_count: int
    external_packages: list[str]
    max_fan_in: int
    max_fan_in_node: str | None
    max_fan_out: int
    max_fan_out_node: str | None
    isolated_file_count: int
    isolated_files: list[str]
    scc_group_count: int
    reported_witness_cycle_count: int
    cycles_truncated: bool
    metrics_incomplete: bool
    cycle_note: str


@dataclass(frozen=True)
class ArchitectureAnalysisResult:
    """Combined graph projection, transparent metrics, and architecture findings."""

    graph: ArchitectureGraphResponse
    metrics_summary: ArchitectureMetricsSummary
    findings: list[ArchitectureFindingDraft]
    findings_truncated: bool


@dataclass(frozen=True)
class _InternalEdgeSpec:
    source_file: str
    target_file: str
    imported_modules: tuple[str, ...]
    line_numbers: tuple[int, ...]
    is_cycle: bool


@dataclass(frozen=True)
class _ExternalEdgeSpec:
    source_file: str
    package_name: str
    imported_modules: tuple[str, ...]
    line_numbers: tuple[int, ...]


@dataclass
class _NodeCandidate:
    schema: GraphNodeSchema
    is_focused: bool = False
    is_external: bool = False


@dataclass
class _PreparedGraphData:
    repository_id: str
    parse_run_id: str
    total_repo_files: int
    eligible_files: dict[str, RepositoryFile]
    parsed_by_path: dict[str, ParsedFile]
    symbol_counts_by_file: dict[str, int]
    internal_edges: list[_InternalEdgeSpec]
    external_edges: list[_ExternalEdgeSpec]
    external_packages: list[str]
    witness_cycles: list[list[str]]
    scc_groups: list[list[str]]
    cycles_truncated: bool
    nodes_in_cycle: set[str]
    in_degree: dict[str, int]
    out_degree: dict[str, int]
    isolated_files: list[str]
    dir_files: dict[str, list[str]]
    verified_packages: set[str]
    coverage: AnalysisCoverageSchema
    files_truncated_count: int
    dependencies_truncated: bool = False
    symbols_truncated: bool = False


def _sanitize_repo_path(
    raw_path: str,
    *,
    error_cls: type[RepoMindError] = RepositorySecurityError,
) -> str:
    """Validate and normalize a repository-relative POSIX path without touching disk."""
    if not isinstance(raw_path, str):
        raise error_cls("Repository path must be a string.")
    cleaned = raw_path.strip()
    if not cleaned:
        raise error_cls("Repository path must not be empty.")
    if "\x00" in cleaned or "\\" in cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise error_cls("Repository path contains disallowed control characters or backslashes.")
    is_drive = len(cleaned) >= 2 and cleaned[1] == ":" and cleaned[0].isalpha()
    if cleaned.startswith("/") or is_drive:
        raise error_cls("Repository path must be strictly repository-relative.")
    posix = PurePosixPath(cleaned)
    if any(part == ".." for part in posix.parts):
        raise error_cls("Repository path must not contain traversal ('..') segments.")
    normalized = posix.as_posix()
    if len(normalized) > 1024:
        raise error_cls("Repository path exceeds maximum supported length.")
    return normalized


def _sanitize_id_token(raw: str) -> str:
    """Produce a deterministic, collision-resistant ID component encoding delimiters."""
    cleaned = raw.strip() or "_"
    return quote(cleaned, safe="/._-")


def _matches_path_prefix(candidate_path: str, prefix: str) -> bool:
    """Match an exact path or directory prefix at strict path-component boundaries."""
    if prefix == ".":
        return True
    return candidate_path == prefix or candidate_path.startswith(f"{prefix}/")


def _parent_dir_key(file_path: str) -> str:
    parent = PurePosixPath(file_path).parent.as_posix()
    return parent or "."


def _load_json_list(raw_json: str, *, field_name: str) -> list[object]:
    try:
        loaded = json.loads(raw_json or "[]")
    except (TypeError, ValueError) as exc:
        raise RepositorySecurityError(
            f"Persisted parse metadata '{field_name}' is invalid JSON."
        ) from exc
    if not isinstance(loaded, list):
        raise RepositorySecurityError(
            f"Persisted parse metadata '{field_name}' must be a JSON list."
        )
    return loaded


def _validate_repository_artifacts(
    *,
    repository_id: str,
    parse_run: RepositoryParseRun,
    repo_files: Sequence[RepositoryFile],
    parsed_files: Sequence[ParsedFile],
    symbols: Sequence[CodeSymbol],
    dependencies: Sequence[CodeDependency],
    expected_parse_run_id: str | None,
) -> None:
    """Enforce strict repository/parse-run isolation and path safety across all M3 inputs."""
    if parse_run.repository_id != repository_id:
        raise RepositorySecurityError("Parse run belongs to a different repository.")
    if parse_run.status != "completed":
        raise RepositoryNotParsedError(
            f"Repository '{repository_id}' does not have a completed parse run."
        )
    if expected_parse_run_id is not None and parse_run.id != expected_parse_run_id:
        raise AnalysisStaleError(
            "Persisted parse run does not match the expected M3 generation."
        )

    for item in (*repo_files, *parsed_files, *symbols, *dependencies):
        if item.repository_id != repository_id:
            raise RepositorySecurityError(
                "Cross-repository artifact detected while building architecture graph."
            )


def _prepare_graph_data(
    *,
    repository_id: str,
    parse_run: RepositoryParseRun,
    repo_files: Sequence[RepositoryFile],
    parsed_files: Sequence[ParsedFile],
    symbols: Sequence[CodeSymbol],
    dependencies: Sequence[CodeDependency],
    settings: Settings,
    expected_parse_run_id: str | None = None,
    dependencies_truncated: bool = False,
    symbols_truncated: bool = False,
) -> _PreparedGraphData:
    """Validate M3 inputs, bound eligible files, reuse SCC artifacts, and compute coverage."""
    _validate_repository_artifacts(
        repository_id=repository_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=symbols,
        dependencies=dependencies,
        expected_parse_run_id=expected_parse_run_id,
    )

    sorted_repo_files = sorted(repo_files, key=lambda rf: _sanitize_repo_path(rf.path))
    total_repo_files = len(sorted_repo_files)
    max_files = settings.analysis_max_files
    kept_repo_files = sorted_repo_files[:max_files]
    files_truncated_count = max(0, total_repo_files - len(kept_repo_files))

    eligible_files: dict[str, RepositoryFile] = {}
    dir_files: dict[str, list[str]] = defaultdict(list)
    verified_packages: set[str] = set()
    for rf in kept_repo_files:
        norm_path = _sanitize_repo_path(rf.path)
        eligible_files[norm_path] = rf
        dir_key = _parent_dir_key(norm_path)
        dir_files[dir_key].append(norm_path)
        if PurePosixPath(norm_path).name == "__init__.py" and dir_key != ".":
            verified_packages.add(dir_key)

    parsed_by_path: dict[str, ParsedFile] = {}
    for pf in parsed_files:
        norm_path = _sanitize_repo_path(pf.file_path)
        if norm_path in eligible_files:
            parsed_by_path[norm_path] = pf

    symbol_counts_by_file: dict[str, int] = defaultdict(int)
    for norm_path, pf in parsed_by_path.items():
        symbol_counts_by_file[norm_path] = max(0, int(pf.symbol_count))
    if symbols:
        counted_from_rows: dict[str, int] = defaultdict(int)
        for sym in symbols:
            norm_path = _sanitize_repo_path(sym.file_path)
            if norm_path in eligible_files:
                counted_from_rows[norm_path] += 1
        for norm_path, count in counted_from_rows.items():
            symbol_counts_by_file[norm_path] = max(symbol_counts_by_file[norm_path], count)

    raw_sccs = _load_json_list(parse_run.scc_groups_json, field_name="scc_groups_json")
    scc_groups: list[list[str]] = []
    self_loop_nodes: set[str] = set()
    nontrivial_sccs: list[set[str]] = []
    node_to_scc_idx: dict[str, int] = {}

    for group in raw_sccs[:MAX_REPORTED_CYCLE_ITEMS]:
        if not isinstance(group, list) or not group:
            raise RepositorySecurityError("Malformed SCC group entry in parse metadata.")
        norm_group = sorted({_sanitize_repo_path(str(p)) for p in group})
        if not all(p in eligible_files for p in norm_group):
            continue
        scc_groups.append(norm_group)
        if len(norm_group) == 1:
            self_loop_nodes.add(norm_group[0])
        else:
            scc_idx = len(nontrivial_sccs)
            scc_set = set(norm_group)
            nontrivial_sccs.append(scc_set)
            for member in scc_set:
                node_to_scc_idx[member] = scc_idx

    raw_cycles = _load_json_list(parse_run.circular_cycles_json, field_name="circular_cycles_json")
    witness_cycles: list[list[str]] = []
    for cycle in raw_cycles[:MAX_REPORTED_CYCLE_ITEMS]:
        if not isinstance(cycle, list) or len(cycle) < 2:
            raise RepositorySecurityError("Malformed witness cycle entry in parse metadata.")
        norm_cycle = [_sanitize_repo_path(str(p)) for p in cycle]
        if all(p in eligible_files for p in norm_cycle):
            witness_cycles.append(norm_cycle)
            if len(norm_cycle) == 2 and norm_cycle[0] == norm_cycle[1]:
                self_loop_nodes.add(norm_cycle[0])

    nodes_in_cycle: set[str] = set(self_loop_nodes)
    for scc_set in nontrivial_sccs:
        nodes_in_cycle.update(scc_set)

    # Prefer persisted M3 file_edges_json; fall back to internal CodeDependency rows if empty.
    raw_file_edges = _load_json_list(parse_run.file_edges_json, field_name="file_edges_json")
    edge_map: dict[tuple[str, str], dict[str, set[object]]] = {}
    for entry in raw_file_edges:
        if not isinstance(entry, dict):
            raise RepositorySecurityError("Malformed file edge entry in parse metadata.")
        src = _sanitize_repo_path(str(entry.get("source_file", "")))
        dst = _sanitize_repo_path(str(entry.get("target_file", "")))
        if src not in eligible_files or dst not in eligible_files:
            continue
        bucket = edge_map.setdefault((src, dst), {"modules": set(), "lines": set()})
        for mod in entry.get("imported_modules") or []:
            bucket["modules"].add(str(mod)[:255])
        for ln in entry.get("line_numbers") or []:
            if isinstance(ln, int) and ln >= 1:
                bucket["lines"].add(ln)

    ext_map: dict[tuple[str, str], dict[str, set[object]]] = {}
    ext_packages_set: set[str] = set()
    use_dep_fallback_internal = len(edge_map) == 0

    for dep in dependencies:
        src = _sanitize_repo_path(dep.source_file)
        if src not in eligible_files:
            continue
        if dep.category == "internal" and dep.target_file is not None and use_dep_fallback_internal:
            dst = _sanitize_repo_path(dep.target_file)
            if dst in eligible_files:
                bucket = edge_map.setdefault((src, dst), {"modules": set(), "lines": set()})
                bucket["modules"].add(dep.target_module[:255])
                if dep.line_number >= 1:
                    bucket["lines"].add(dep.line_number)
        elif dep.category == "external":
            raw_pkg = dep.target_module.split(".", 1)[0].strip()
            if not raw_pkg or "\x00" in raw_pkg or any(ord(ch) < 32 for ch in raw_pkg):
                raise RepositorySecurityError(
                    "External dependency name contains disallowed characters."
                )
            top_pkg = raw_pkg[:128]
            ext_packages_set.add(top_pkg)
            bucket = ext_map.setdefault((src, top_pkg), {"modules": set(), "lines": set()})
            bucket["modules"].add(dep.target_module[:255])
            if dep.line_number >= 1:
                bucket["lines"].add(dep.line_number)

    internal_edges: list[_InternalEdgeSpec] = []
    in_degree: dict[str, int] = {p: 0 for p in eligible_files}
    out_degree: dict[str, int] = {p: 0 for p in eligible_files}

    for (src, dst), data in sorted(edge_map.items()):
        is_self_cycle = src == dst and src in self_loop_nodes
        src_scc = node_to_scc_idx.get(src)
        dst_scc = node_to_scc_idx.get(dst)
        is_scc_cycle = src != dst and src_scc is not None and src_scc == dst_scc
        internal_edges.append(
            _InternalEdgeSpec(
                source_file=src,
                target_file=dst,
                imported_modules=tuple(
                    sorted(str(m) for m in data["modules"])[:MAX_EDGE_IMPORTED_MODULES]
                ),
                line_numbers=tuple(sorted(int(ln) for ln in data["lines"])[:MAX_EDGE_LINE_NUMBERS]),
                is_cycle=(is_self_cycle or is_scc_cycle),
            )
        )
        out_degree[src] += 1
        in_degree[dst] += 1

    external_edges: list[_ExternalEdgeSpec] = [
        _ExternalEdgeSpec(
            source_file=src,
            package_name=pkg,
            imported_modules=tuple(
                sorted(str(m) for m in data["modules"])[:MAX_EDGE_IMPORTED_MODULES]
            ),
            line_numbers=tuple(sorted(int(ln) for ln in data["lines"])[:MAX_EDGE_LINE_NUMBERS]),
        )
        for (src, pkg), data in sorted(ext_map.items())
    ]

    isolated_files = [
        p for p in sorted(eligible_files) if in_degree[p] == 0 and out_degree[p] == 0
    ]

    coverage = _build_coverage(
        total_repo_files=total_repo_files,
        eligible_files=eligible_files,
        parsed_by_path=parsed_by_path,
        files_truncated_count=files_truncated_count,
        cycles_truncated=bool(parse_run.cycles_truncated),
        dependencies_truncated=dependencies_truncated,
        symbols_truncated=symbols_truncated,
    )

    return _PreparedGraphData(
        repository_id=repository_id,
        parse_run_id=parse_run.id,
        total_repo_files=total_repo_files,
        eligible_files=eligible_files,
        parsed_by_path=parsed_by_path,
        symbol_counts_by_file=dict(symbol_counts_by_file),
        internal_edges=internal_edges,
        external_edges=external_edges,
        external_packages=sorted(ext_packages_set),
        witness_cycles=witness_cycles,
        scc_groups=scc_groups,
        cycles_truncated=bool(parse_run.cycles_truncated),
        nodes_in_cycle=nodes_in_cycle,
        in_degree=in_degree,
        out_degree=out_degree,
        isolated_files=isolated_files,
        dir_files={k: sorted(v) for k, v in sorted(dir_files.items())},
        verified_packages=verified_packages,
        coverage=coverage,
        files_truncated_count=files_truncated_count,
        dependencies_truncated=dependencies_truncated,
        symbols_truncated=symbols_truncated,
    )


def _build_coverage(
    *,
    total_repo_files: int,
    eligible_files: dict[str, RepositoryFile],
    parsed_by_path: dict[str, ParsedFile],
    files_truncated_count: int,
    cycles_truncated: bool,
    dependencies_truncated: bool = False,
    symbols_truncated: bool = False,
) -> AnalysisCoverageSchema:
    fully_analyzed = 0
    unsupported = 0
    skipped = files_truncated_count
    failed = 0

    for norm_path in eligible_files:
        pf = parsed_by_path.get(norm_path)
        if pf is None:
            unsupported += 1
        elif pf.parse_status == "parsed":
            fully_analyzed += 1
        elif pf.parse_status == "unsupported":
            unsupported += 1
        elif pf.parse_status == "skipped":
            skipped += 1
        elif pf.parse_status == "failed":
            failed += 1
        else:
            unsupported += 1

    coverage_ratio = (fully_analyzed / total_repo_files) if total_repo_files > 0 else None
    truncation_reasons: list[str] = []
    if files_truncated_count > 0:
        truncation_reasons.append(
            f"{files_truncated_count} repository files omitted due to analysis_max_files cap."
        )
    if dependencies_truncated:
        truncation_reasons.append(
            "Persisted dependency rows exceeded bounded DB load limit; "
            "external dependency metrics may be incomplete."
        )
    if symbols_truncated:
        truncation_reasons.append(
            "Persisted symbols for focus_path exceeded bounded DB symbol load limit."
        )
    if cycles_truncated:
        truncation_reasons.append("M3 witness cycle list reached MAX_REPORTED_CYCLES limit.")

    scanner_status = "completed"
    if total_repo_files == 0 or (fully_analyzed == 0 and unsupported > 0):
        scanner_status = "skipped"
    elif failed > 0 or files_truncated_count > 0 or dependencies_truncated or symbols_truncated:
        scanner_status = "partial"

    is_complete = (
        total_repo_files > 0
        and fully_analyzed == total_repo_files
        and unsupported == 0
        and skipped == 0
        and failed == 0
        and files_truncated_count == 0
        and not dependencies_truncated
        and not symbols_truncated
        and not cycles_truncated
    )

    return AnalysisCoverageSchema(
        total_repo_files=total_repo_files,
        fully_analyzed_files=fully_analyzed,
        partially_analyzed_files=0,
        unsupported_language_files=unsupported,
        skipped_files=skipped,
        failed_files=failed,
        coverage_ratio=round(coverage_ratio, 4) if coverage_ratio is not None else None,
        is_complete_coverage=is_complete,
        scanner_statuses=[
            ScannerExecutionStatusSchema(
                scanner="m3_ast_parser",
                status=scanner_status,
                files_scanned=fully_analyzed + failed,
                findings_count=0,
                truncated=(
                    files_truncated_count > 0
                    or cycles_truncated
                    or dependencies_truncated
                    or symbols_truncated
                ),
                detail=(
                    f"{unsupported} unsupported-language file(s) excluded from AST parsing."
                    if unsupported > 0
                    else None
                ),
            )
        ],
        truncated=bool(truncation_reasons),
        truncation_reasons=truncation_reasons,
    )


def _compute_layered_positions(
    nodes: list[_NodeCandidate],
    edges: list[GraphEdgeSchema],
) -> dict[str, GraphPositionSchema]:
    """Assign deterministic React Flow coordinates using DAG condensation layers."""
    if not nodes:
        return {}

    internal_ids = sorted(n.schema.id for n in nodes if not n.is_external)
    external_ids = sorted(n.schema.id for n in nodes if n.is_external)

    graph = nx.DiGraph()
    graph.add_nodes_from(internal_ids)
    internal_set = set(internal_ids)
    for edge in edges:
        if (
            edge.source in internal_set
            and edge.target in internal_set
            and edge.source != edge.target
        ):
            graph.add_edge(edge.source, edge.target)

    layers: list[list[str]] = []
    if internal_ids:
        condensation = nx.condensation(graph)
        mapping = condensation.graph["mapping"]
        scc_layers = [sorted(gen) for gen in nx.topological_generations(condensation)]
        scc_to_layer: dict[int, int] = {}
        for layer_idx, members in enumerate(scc_layers):
            for scc_id in members:
                scc_to_layer[scc_id] = layer_idx
        grouped: dict[int, list[str]] = defaultdict(list)
        for node_id in internal_ids:
            grouped[scc_to_layer[mapping[node_id]]].append(node_id)
        for layer_idx in sorted(grouped):
            layers.append(sorted(grouped[layer_idx]))

    positions: dict[str, GraphPositionSchema] = {}
    for layer_idx, layer_nodes in enumerate(layers):
        for row_idx, node_id in enumerate(layer_nodes):
            positions[node_id] = GraphPositionSchema(
                x=float(layer_idx * 320),
                y=float(row_idx * 130),
            )

    ext_col = max(len(layers), 1)
    for row_idx, node_id in enumerate(external_ids):
        positions[node_id] = GraphPositionSchema(
            x=float(ext_col * 320),
            y=float(row_idx * 130),
        )
    return positions


def _apply_limits_and_layout(
    *,
    candidates: list[_NodeCandidate],
    edges: list[GraphEdgeSchema],
    query: ArchitectureGraphQuery,
    settings: Settings,
    use_tree_layout: bool = False,
) -> tuple[list[GraphNodeSchema], list[GraphEdgeSchema], bool, str | None]:
    """Enforce node/edge limits deterministically without dangling edges and set coordinates."""
    effective_max_nodes = min(query.max_nodes, settings.analysis_hard_graph_max_nodes)
    effective_max_edges = min(query.max_edges, settings.analysis_hard_graph_max_edges)

    reasons: list[str] = []
    truncated = False

    ordered_nodes = sorted(
        candidates,
        key=lambda item: (
            0 if item.is_focused else 1,
            0 if item.schema.data.in_cycle else 1,
            0 if item.schema.data.is_important else 1,
            -(item.schema.data.in_degree + item.schema.data.out_degree),
            0 if not item.is_external else 1,
            item.schema.id,
        ),
    )

    if len(ordered_nodes) > effective_max_nodes:
        kept_candidates = ordered_nodes[:effective_max_nodes]
        truncated = True
        reasons.append(
            f"Node count capped at {effective_max_nodes} (from {len(ordered_nodes)})."
        )
    else:
        kept_candidates = ordered_nodes

    kept_ids = {c.schema.id for c in kept_candidates}
    node_priority = {c.schema.id: idx for idx, c in enumerate(kept_candidates)}
    filtered_edges = [
        edge for edge in edges if edge.source in kept_ids and edge.target in kept_ids
    ]
    ordered_edges = sorted(
        filtered_edges,
        key=lambda edge: (
            0 if edge.data.is_cycle else 1,
            0 if edge.relationship_kind == "containment" else 1,
            min(node_priority[edge.source], node_priority[edge.target]),
            -edge.data.weight,
            edge.id,
        ),
    )

    if len(ordered_edges) > effective_max_edges:
        kept_edges = ordered_edges[:effective_max_edges]
        truncated = True
        reasons.append(
            f"Edge count capped at {effective_max_edges} (from {len(ordered_edges)})."
        )
    else:
        kept_edges = ordered_edges

    # Final deterministic output ordering independent of input/DB order
    kept_candidates = sorted(kept_candidates, key=lambda c: c.schema.id)
    kept_edges = sorted(kept_edges, key=lambda e: (e.relationship_kind, e.source, e.target, e.id))

    if use_tree_layout:
        positioned = {c.schema.id: c.schema for c in kept_candidates}
    else:
        pos_map = _compute_layered_positions(kept_candidates, kept_edges)
        positioned = {
            c.schema.id: c.schema.model_copy(update={"position": pos_map[c.schema.id]})
            for c in kept_candidates
        }

    final_nodes = [positioned[c.schema.id] for c in kept_candidates]
    truncation_reason = " ".join(reasons) if truncated else None
    return final_nodes, kept_edges, truncated, truncation_reason


def _project_file_view(
    prepared: _PreparedGraphData,
    *,
    query: ArchitectureGraphQuery,
    settings: Settings,
) -> tuple[list[GraphNodeSchema], list[GraphEdgeSchema], GraphMetricsSchema, bool, str | None]:
    """Project file-level dependency graph with optional prefix focus and external packages."""
    focus_prefix: str | None = None
    matched_focus_files: set[str] = set()
    if query.focus_path is not None:
        focus_prefix = _sanitize_repo_path(query.focus_path, error_cls=InvalidGraphViewError)
        matched_focus_files = {
            path for path in prepared.eligible_files if _matches_path_prefix(path, focus_prefix)
        }
        if not matched_focus_files:
            raise InvalidGraphViewError(
                f"Focus target '{focus_prefix}' was not found in repository "
                f"'{prepared.repository_id}'."
            )

    ext_in_degree: dict[str, int] = defaultdict(int)
    for ext_edge in prepared.external_edges:
        ext_in_degree[ext_edge.package_name] += 1

    # Full-graph metrics before view filtering/truncation
    full_file_nodes = len(prepared.eligible_files)
    full_ext_nodes = len(prepared.external_packages) if query.include_external else 0
    full_node_count = full_file_nodes + full_ext_nodes
    full_edge_count = len(prepared.internal_edges) + (
        len(prepared.external_edges) if query.include_external else 0
    )

    if focus_prefix is not None:
        selected_files: set[str] = set(matched_focus_files)
        for edge in prepared.internal_edges:
            if edge.source_file in matched_focus_files or edge.target_file in matched_focus_files:
                selected_files.add(edge.source_file)
                selected_files.add(edge.target_file)
    else:
        selected_files = set(prepared.eligible_files.keys())

    if query.include_cycles_only:
        selected_files = {p for p in selected_files if p in prepared.nodes_in_cycle}

    candidate_internal = [
        edge
        for edge in prepared.internal_edges
        if edge.source_file in selected_files
        and edge.target_file in selected_files
        and (not query.include_cycles_only or edge.is_cycle)
    ]

    candidate_external: list[_ExternalEdgeSpec] = []
    selected_externals: set[str] = set()
    if query.include_external and not query.include_cycles_only:
        ext_sources = matched_focus_files if focus_prefix is not None else selected_files
        for ext_edge in prepared.external_edges:
            if ext_edge.source_file in ext_sources:
                candidate_external.append(ext_edge)
                selected_externals.add(ext_edge.package_name)

    node_candidates: list[_NodeCandidate] = []
    for path in sorted(selected_files):
        rf = prepared.eligible_files[path]
        node_candidates.append(
            _NodeCandidate(
                schema=GraphNodeSchema(
                    id=f"file:{_sanitize_id_token(path)}",
                    type="file",
                    label=PurePosixPath(path).name or path,
                    position=GraphPositionSchema(x=0.0, y=0.0),
                    data=GraphNodeDataSchema(
                        file_path=path,
                        language=rf.language,
                        line_count=rf.line_count,
                        symbol_count=prepared.symbol_counts_by_file.get(path, 0),
                        in_degree=prepared.in_degree[path],
                        out_degree=prepared.out_degree[path],
                        is_important=rf.is_important,
                        in_cycle=path in prepared.nodes_in_cycle,
                    ),
                ),
                is_focused=path in matched_focus_files,
            )
        )

    for pkg in sorted(selected_externals):
        pkg_token = _sanitize_id_token(pkg)
        node_candidates.append(
            _NodeCandidate(
                schema=GraphNodeSchema(
                    id=f"ext:{pkg_token}",
                    type="external_package",
                    label=pkg,
                    position=GraphPositionSchema(x=0.0, y=0.0),
                    data=GraphNodeDataSchema(
                        package_name=pkg,
                        in_degree=ext_in_degree[pkg],
                        out_degree=0,
                        is_important=False,
                        in_cycle=False,
                    ),
                ),
                is_external=True,
            )
        )

    edge_schemas: list[GraphEdgeSchema] = [
        GraphEdgeSchema(
            id=f"edge:import:{_sanitize_id_token(edge.source_file)}->{_sanitize_id_token(edge.target_file)}",
            source=f"file:{_sanitize_id_token(edge.source_file)}",
            target=f"file:{_sanitize_id_token(edge.target_file)}",
            type="internal_import",
            relationship_kind="dependency",
            animated=edge.is_cycle,
            data=GraphEdgeDataSchema(
                imported_modules=list(edge.imported_modules),
                line_numbers=list(edge.line_numbers),
                weight=max(1, len(edge.line_numbers)),
                is_cycle=edge.is_cycle,
            ),
        )
        for edge in candidate_internal
    ]
    edge_schemas.extend(
        GraphEdgeSchema(
            id=(
                f"edge:ext:file:{_sanitize_id_token(edge.source_file)}"
                f"->ext:{_sanitize_id_token(edge.package_name)}"
            ),
            source=f"file:{_sanitize_id_token(edge.source_file)}",
            target=f"ext:{_sanitize_id_token(edge.package_name)}",
            type="external_import",
            relationship_kind="dependency",
            animated=False,
            data=GraphEdgeDataSchema(
                imported_modules=list(edge.imported_modules),
                line_numbers=list(edge.line_numbers),
                weight=max(1, len(edge.line_numbers)),
                is_cycle=False,
            ),
        )
        for edge in candidate_external
    )

    nodes, edges, truncated, reason = _apply_limits_and_layout(
        candidates=node_candidates,
        edges=edge_schemas,
        query=query,
        settings=settings,
    )
    metrics = GraphMetricsSchema(
        full_node_count=full_node_count,
        full_edge_count=full_edge_count,
        full_file_count=full_file_nodes,
        full_package_count=len(prepared.dir_files),
        isolated_node_count=len(prepared.isolated_files),
        circular_dependency_count=len(prepared.witness_cycles),
        scc_group_count=len(prepared.scc_groups),
        returned_node_count=len(nodes),
        returned_edge_count=len(edges),
    )
    return nodes, edges, metrics, truncated, reason


def _package_node_id(dir_key: str, *, verified_packages: set[str]) -> str:
    prefix = "pkg" if dir_key in verified_packages else "dir"
    return f"{prefix}:{_sanitize_id_token(dir_key)}"


def _project_package_view(
    prepared: _PreparedGraphData,
    *,
    query: ArchitectureGraphQuery,
    settings: Settings,
) -> tuple[list[GraphNodeSchema], list[GraphEdgeSchema], GraphMetricsSchema, bool, str | None]:
    """Aggregate repository files into verified Python packages and ordinary directory groups."""
    dir_keys = sorted(prepared.dir_files.keys())
    matched_dirs: set[str] = set()
    if query.focus_path is not None:
        focus = _sanitize_repo_path(query.focus_path, error_cls=InvalidGraphViewError)
        matched_dirs = {dk for dk in dir_keys if _matches_path_prefix(dk, focus)}
        if not matched_dirs and focus in prepared.eligible_files:
            matched_dirs = {_parent_dir_key(focus)}
        if not matched_dirs:
            raise InvalidGraphViewError(
                f"Focus target '{focus}' did not match any package or directory in repository "
                f"'{prepared.repository_id}'."
            )

    # Aggregate ONLY inter-group edges and propagate genuine file-level cycle flags cleanly.
    pkg_edge_buckets: dict[tuple[str, str], dict[str, object]] = {}
    for edge in prepared.internal_edges:
        src_dir = _parent_dir_key(edge.source_file)
        dst_dir = _parent_dir_key(edge.target_file)
        if src_dir == dst_dir:
            continue
        bucket = pkg_edge_buckets.setdefault(
            (src_dir, dst_dir),
            {"modules": set(), "weight": 0, "has_genuine_cycle": False},
        )
        modules_set = bucket["modules"]
        assert isinstance(modules_set, set)
        modules_set.update(edge.imported_modules)
        bucket["weight"] = int(bucket["weight"]) + max(1, len(edge.line_numbers))
        if edge.is_cycle:
            bucket["has_genuine_cycle"] = True

    pkg_in_degree: dict[str, int] = {dk: 0 for dk in dir_keys}
    pkg_out_degree: dict[str, int] = {dk: 0 for dk in dir_keys}
    for src_dir, dst_dir in pkg_edge_buckets:
        pkg_out_degree[src_dir] += 1
        pkg_in_degree[dst_dir] += 1

    pkg_ext_buckets: dict[tuple[str, str], dict[str, object]] = {}
    ext_in_degree: dict[str, int] = defaultdict(int)
    for ext_edge in prepared.external_edges:
        src_dir = _parent_dir_key(ext_edge.source_file)
        key = (src_dir, ext_edge.package_name)
        is_new = key not in pkg_ext_buckets
        bucket = pkg_ext_buckets.setdefault(key, {"modules": set(), "weight": 0})
        modules_set = bucket["modules"]
        assert isinstance(modules_set, set)
        modules_set.update(ext_edge.imported_modules)
        bucket["weight"] = int(bucket["weight"]) + max(1, len(ext_edge.line_numbers))
        if is_new:
            ext_in_degree[ext_edge.package_name] += 1

    dirs_with_cycles = {
        dk for dk in dir_keys if any(p in prepared.nodes_in_cycle for p in prepared.dir_files[dk])
    }
    full_node_count = len(dir_keys) + (
        len(prepared.external_packages) if query.include_external else 0
    )
    full_edge_count = len(pkg_edge_buckets) + (
        len(pkg_ext_buckets) if query.include_external else 0
    )

    if query.focus_path is not None:
        selected_dirs = set(matched_dirs)
        for src_dir, dst_dir in pkg_edge_buckets:
            if src_dir in matched_dirs or dst_dir in matched_dirs:
                selected_dirs.add(src_dir)
                selected_dirs.add(dst_dir)
    else:
        selected_dirs = set(dir_keys)

    if query.include_cycles_only:
        selected_dirs = {dk for dk in selected_dirs if dk in dirs_with_cycles}

    candidate_pkg_edges: list[GraphEdgeSchema] = []
    for (src_dir, dst_dir), data in sorted(pkg_edge_buckets.items()):
        if src_dir not in selected_dirs or dst_dir not in selected_dirs:
            continue
        is_cycle = bool(data["has_genuine_cycle"])
        if query.include_cycles_only and not is_cycle:
            continue
        src_id = _package_node_id(src_dir, verified_packages=prepared.verified_packages)
        dst_id = _package_node_id(dst_dir, verified_packages=prepared.verified_packages)
        modules_set = data["modules"]
        assert isinstance(modules_set, set)
        candidate_pkg_edges.append(
            GraphEdgeSchema(
                id=f"edge:pkg:{_sanitize_id_token(src_id)}->{_sanitize_id_token(dst_id)}",
                source=src_id,
                target=dst_id,
                type="package_dependency",
                relationship_kind="aggregation",
                animated=is_cycle,
                data=GraphEdgeDataSchema(
                    imported_modules=sorted(str(m) for m in modules_set)[
                        :MAX_EDGE_IMPORTED_MODULES
                    ],
                    line_numbers=[],
                    weight=int(data["weight"]),
                    is_cycle=is_cycle,
                ),
            )
        )

    selected_externals: set[str] = set()
    if query.include_external and not query.include_cycles_only:
        ext_sources = matched_dirs if query.focus_path is not None else selected_dirs
        for (src_dir, pkg_name), data in sorted(pkg_ext_buckets.items()):
            if src_dir not in ext_sources:
                continue
            src_id = _package_node_id(src_dir, verified_packages=prepared.verified_packages)
            selected_externals.add(pkg_name)
            modules_set = data["modules"]
            assert isinstance(modules_set, set)
            pkg_token = _sanitize_id_token(pkg_name)
            candidate_pkg_edges.append(
                GraphEdgeSchema(
                    id=f"edge:ext:{_sanitize_id_token(src_id)}->ext:{pkg_token}",
                    source=src_id,
                    target=f"ext:{pkg_token}",
                    type="external_import",
                    relationship_kind="dependency",
                    animated=False,
                    data=GraphEdgeDataSchema(
                        imported_modules=sorted(str(m) for m in modules_set)[
                            :MAX_EDGE_IMPORTED_MODULES
                        ],
                        line_numbers=[],
                        weight=int(data["weight"]),
                        is_cycle=False,
                    ),
                )
            )

    node_candidates: list[_NodeCandidate] = []
    for dk in sorted(selected_dirs):
        files_in_dir = prepared.dir_files[dk]
        is_pkg = dk in prepared.verified_packages
        group_kind = "python_package" if is_pkg else "directory_group"
        node_id = _package_node_id(dk, verified_packages=prepared.verified_packages)
        display_name = dk.replace("/", ".") if is_pkg else ("(root)" if dk == "." else dk)
        total_lines = sum(prepared.eligible_files[p].line_count for p in files_in_dir)
        total_syms = sum(prepared.symbol_counts_by_file.get(p, 0) for p in files_in_dir)
        has_important = any(prepared.eligible_files[p].is_important for p in files_in_dir)
        node_candidates.append(
            _NodeCandidate(
                schema=GraphNodeSchema(
                    id=node_id,
                    type="package",
                    label=display_name,
                    position=GraphPositionSchema(x=0.0, y=0.0),
                    data=GraphNodeDataSchema(
                        file_path=None if dk == "." else dk,
                        package_name=display_name,
                        group_kind=group_kind,
                        line_count=total_lines,
                        symbol_count=total_syms,
                        member_count=len(files_in_dir),
                        in_degree=pkg_in_degree[dk],
                        out_degree=pkg_out_degree[dk],
                        is_important=has_important,
                        in_cycle=dk in dirs_with_cycles,
                    ),
                ),
                is_focused=dk in matched_dirs,
            )
        )

    for pkg_name in sorted(selected_externals):
        pkg_token = _sanitize_id_token(pkg_name)
        node_candidates.append(
            _NodeCandidate(
                schema=GraphNodeSchema(
                    id=f"ext:{pkg_token}",
                    type="external_package",
                    label=pkg_name,
                    position=GraphPositionSchema(x=0.0, y=0.0),
                    data=GraphNodeDataSchema(
                        package_name=pkg_name,
                        in_degree=ext_in_degree[pkg_name],
                        out_degree=0,
                    ),
                ),
                is_external=True,
            )
        )

    nodes, edges, truncated, reason = _apply_limits_and_layout(
        candidates=node_candidates,
        edges=candidate_pkg_edges,
        query=query,
        settings=settings,
    )
    isolated_dirs = sum(
        1 for dk in dir_keys if pkg_in_degree[dk] == 0 and pkg_out_degree[dk] == 0
    )
    metrics = GraphMetricsSchema(
        full_node_count=full_node_count,
        full_edge_count=full_edge_count,
        full_file_count=len(prepared.eligible_files),
        full_package_count=len(dir_keys),
        isolated_node_count=isolated_dirs,
        circular_dependency_count=len(prepared.witness_cycles),
        scc_group_count=len(prepared.scc_groups),
        returned_node_count=len(nodes),
        returned_edge_count=len(edges),
    )
    return nodes, edges, metrics, truncated, reason


def _project_symbol_view(
    prepared: _PreparedGraphData,
    *,
    symbols: Sequence[CodeSymbol],
    query: ArchitectureGraphQuery,
    settings: Settings,
) -> tuple[list[GraphNodeSchema], list[GraphEdgeSchema], GraphMetricsSchema, bool, str | None]:
    """Build containment-only symbol graph for one validated repository file."""
    if query.focus_path is None:
        raise InvalidGraphViewError("focus_path is required when graph view is 'symbol'.")

    focus = _sanitize_repo_path(query.focus_path, error_cls=InvalidGraphViewError)
    if focus not in prepared.eligible_files:
        prefix_matches = [p for p in prepared.eligible_files if _matches_path_prefix(p, focus)]
        if prefix_matches:
            raise InvalidGraphViewError(
                f"Focus target '{focus}' matches a directory with {len(prefix_matches)} file(s); "
                "symbol view requires a single exact repository-relative file path."
            )
        raise InvalidGraphViewError(
            f"Focus file '{focus}' was not found in repository '{prepared.repository_id}'."
        )

    file_record = prepared.eligible_files[focus]
    file_symbols = sorted(
        (
            sym
            for sym in symbols
            if _sanitize_repo_path(sym.file_path) == focus
        ),
        key=lambda sym: (
            int(sym.start_line),
            int(sym.end_line),
            sym.kind,
            sym.qualified_name,
            sym.name,
        ),
    )

    if query.include_cycles_only:
        # Containment edges are never cyclic dependencies; return empty cyclic subgraph cleanly.
        metrics = GraphMetricsSchema(
            full_node_count=1 + len(file_symbols),
            full_edge_count=len(file_symbols),
            full_file_count=1,
            full_package_count=1,
            isolated_node_count=0,
            circular_dependency_count=len(prepared.witness_cycles),
            scc_group_count=len(prepared.scc_groups),
            returned_node_count=0,
            returned_edge_count=0,
        )
        return [], [], metrics, False, None

    file_node_id = f"file:{_sanitize_id_token(focus)}"
    candidates: list[_NodeCandidate] = [
        _NodeCandidate(
            schema=GraphNodeSchema(
                id=file_node_id,
                type="file",
                label=PurePosixPath(focus).name or focus,
                position=GraphPositionSchema(x=0.0, y=0.0),
                data=GraphNodeDataSchema(
                    file_path=focus,
                    language=file_record.language,
                    line_count=file_record.line_count,
                    symbol_count=max(
                        len(file_symbols),
                        prepared.symbol_counts_by_file.get(focus, 0),
                    ),
                    in_degree=prepared.in_degree[focus],
                    out_degree=prepared.out_degree[focus],
                    is_important=file_record.is_important,
                    in_cycle=focus in prepared.nodes_in_cycle,
                ),
            ),
            is_focused=True,
        )
    ]

    occurrence_counts: dict[tuple[str, int, int, str], int] = defaultdict(int)
    qual_to_first_node_id: dict[str, str] = {}
    symbol_entries: list[tuple[CodeSymbol, str, float, float]] = []

    top_row = 0
    child_row = 0
    for sym in file_symbols:
        base_key = (sym.qualified_name, int(sym.start_line), int(sym.end_line), sym.kind)
        occ_idx = occurrence_counts[base_key]
        occurrence_counts[base_key] += 1
        qtoken = _sanitize_id_token(sym.qualified_name)[:180]
        ktoken = _sanitize_id_token(sym.kind)[:32]
        sym_node_id = (
            f"sym:{_sanitize_id_token(focus)}:{qtoken}@L{int(sym.start_line)}-{int(sym.end_line)}"
            f"#{ktoken}#{occ_idx}"
        )
        qual_to_first_node_id.setdefault(sym.qualified_name, sym_node_id)
        is_nested = bool(sym.parent_symbol and sym.parent_symbol in qual_to_first_node_id)
        x_pos = 600.0 if is_nested else 300.0
        y_pos = float((child_row if is_nested else top_row) * 110)
        if is_nested:
            child_row += 1
        else:
            top_row += 1
        symbol_entries.append((sym, sym_node_id, x_pos, y_pos))

    edges: list[GraphEdgeSchema] = []
    for sym, sym_node_id, x_pos, y_pos in symbol_entries:
        candidates.append(
            _NodeCandidate(
                schema=GraphNodeSchema(
                    id=sym_node_id,
                    type="symbol",
                    label=sym.name[:255],
                    position=GraphPositionSchema(x=x_pos, y=y_pos),
                    data=GraphNodeDataSchema(
                        file_path=focus,
                        language=file_record.language,
                        symbol_kind=sym.kind,
                        line_start=max(1, int(sym.start_line)),
                        line_end=max(int(sym.start_line), int(sym.end_line)),
                        in_degree=1,
                        out_degree=0,
                        is_important=False,
                        in_cycle=False,
                    ),
                ),
                is_focused=False,
            )
        )
        parent_id = (
            qual_to_first_node_id[sym.parent_symbol]
            if sym.parent_symbol and sym.parent_symbol in qual_to_first_node_id
            else file_node_id
        )
        edges.append(
            GraphEdgeSchema(
                id=f"edge:contains:{_sanitize_id_token(parent_id)}->{_sanitize_id_token(sym_node_id)}",
                source=parent_id,
                target=sym_node_id,
                type="contains_symbol",
                relationship_kind="containment",
                animated=False,
                data=GraphEdgeDataSchema(
                    imported_modules=[],
                    line_numbers=[max(1, int(sym.start_line))],
                    weight=1,
                    is_cycle=False,
                ),
            )
        )

    nodes, kept_edges, truncated, reason = _apply_limits_and_layout(
        candidates=candidates,
        edges=edges,
        query=query,
        settings=settings,
        use_tree_layout=True,
    )
    metrics = GraphMetricsSchema(
        full_node_count=1 + len(file_symbols),
        full_edge_count=len(edges),
        full_file_count=1,
        full_package_count=1,
        isolated_node_count=0,
        circular_dependency_count=len(prepared.witness_cycles),
        scc_group_count=len(prepared.scc_groups),
        returned_node_count=len(nodes),
        returned_edge_count=len(kept_edges),
    )
    return nodes, kept_edges, metrics, truncated, reason


def _build_metrics_summary_and_findings(
    prepared: _PreparedGraphData,
    *,
    settings: Settings,
) -> tuple[ArchitectureMetricsSummary, list[ArchitectureFindingDraft], bool]:
    """Compute transparent repository architecture metrics and heuristic findings."""
    python_count = sum(
        1 for rf in prepared.eligible_files.values() if (rf.language or "").lower() == "python"
    )
    verified_pkg_count = len(prepared.verified_packages)
    dir_group_count = len(prepared.dir_files) - verified_pkg_count

    max_fan_in_node: str | None = None
    max_fan_in = 0
    for path in sorted(prepared.eligible_files):
        deg = prepared.in_degree[path]
        if deg > max_fan_in:
            max_fan_in = deg
            max_fan_in_node = path

    max_fan_out_node: str | None = None
    max_fan_out = 0
    for path in sorted(prepared.eligible_files):
        deg = prepared.out_degree[path]
        if deg > max_fan_out:
            max_fan_out = deg
            max_fan_out_node = path

    cycle_note = (
        f"M3 SCC analysis detected {len(prepared.scc_groups)} cyclic SCC group(s) and "
        f"reported {len(prepared.witness_cycles)} representative witness cycle(s); "
        "witness cycles do not exhaustively enumerate every elementary cycle in a large SCC."
    )
    metrics_incomplete = (
        prepared.files_truncated_count > 0
        or prepared.dependencies_truncated
        or prepared.symbols_truncated
    )
    metrics_summary = ArchitectureMetricsSummary(
        file_count=len(prepared.eligible_files),
        python_module_count=python_count,
        verified_package_count=verified_pkg_count,
        directory_group_count=dir_group_count,
        internal_dependency_count=len(prepared.internal_edges),
        external_package_count=len(prepared.external_packages),
        external_packages=list(prepared.external_packages),
        max_fan_in=max_fan_in,
        max_fan_in_node=max_fan_in_node,
        max_fan_out=max_fan_out,
        max_fan_out_node=max_fan_out_node,
        isolated_file_count=len(prepared.isolated_files),
        isolated_files=list(prepared.isolated_files[:MAX_ISOLATED_FILE_LIST]),
        scc_group_count=len(prepared.scc_groups),
        reported_witness_cycle_count=len(prepared.witness_cycles),
        cycles_truncated=prepared.cycles_truncated,
        metrics_incomplete=metrics_incomplete,
        cycle_note=cycle_note,
    )

    findings: list[ArchitectureFindingDraft] = []

    # 1. ARCH001: Circular dependency SCC groups
    for idx, scc in enumerate(prepared.scc_groups):
        is_self_loop = len(scc) == 1
        severity = "high" if len(scc) >= 3 else "medium"
        title = (
            f"Self-import dependency in {scc[0]}"
            if is_self_loop
            else f"Circular dependency SCC across {len(scc)} modules"
        )
        findings.append(
            ArchitectureFindingDraft(
                rule_id="ARCH001",
                severity=severity,
                confidence="high",
                file_path=scc[0],
                line_start=None,
                line_end=None,
                symbol_name=None,
                title=title[:255],
                description=(
                    f"Strongly connected import cycle detected involving {len(scc)} module(s): "
                    f"{', '.join(scc[:10])}"
                    + (f" (+{len(scc) - 10} more)" if len(scc) > 10 else "")
                    + ". Reported witness cycles represent sample paths from M3 SCC analysis, "
                    "not every possible elementary cycle."
                ),
                remediation=(
                    "Break circular imports by extracting shared abstractions or inverting "
                    "dependencies toward lower-level modules."
                ),
                evidence={
                    "redacted": False,
                    "context_tags": ["circular_dependency", f"scc_index_{idx}"],
                    "metadata": {
                        "scc_size": len(scc),
                        "self_loop": is_self_loop,
                        "cycles_truncated": prepared.cycles_truncated,
                    },
                },
            )
        )

    # 2. ARCH002: High outgoing coupling (maintainability indicator, not a defect)
    for path in sorted(prepared.eligible_files):
        out_deg = prepared.out_degree[path]
        if out_deg >= HIGH_FAN_OUT_THRESHOLD:
            severity = "medium" if out_deg >= CRITICAL_COUPLING_THRESHOLD else "low"
            findings.append(
                ArchitectureFindingDraft(
                    rule_id="ARCH002",
                    severity=severity,
                    confidence="medium",
                    file_path=path,
                    line_start=None,
                    line_end=None,
                    symbol_name=None,
                    title=f"High outgoing dependency fan-out ({out_deg} modules)",
                    description=(
                        f"Maintainability indicator: '{path}' imports {out_deg} internal modules "
                        f"(heuristic threshold >= {HIGH_FAN_OUT_THRESHOLD}). High outgoing "
                        "coupling indicates broad orchestration responsibilities rather than a "
                        "confirmed defect."
                    ),
                    remediation=(
                        "Consider splitting unrelated orchestration responsibilities or grouping "
                        "collaborators behind clearer module interfaces."
                    ),
                    evidence={
                        "redacted": False,
                        "context_tags": ["high_fan_out", "maintainability_indicator"],
                        "metadata": {
                            "out_degree": out_deg,
                            "threshold": HIGH_FAN_OUT_THRESHOLD,
                        },
                    },
                )
            )

    # 3. ARCH003: High dependency concentration / fan-in hub (maintainability indicator)
    for path in sorted(prepared.eligible_files):
        in_deg = prepared.in_degree[path]
        if in_deg >= HIGH_FAN_IN_THRESHOLD:
            severity = "medium" if in_deg >= CRITICAL_COUPLING_THRESHOLD else "low"
            findings.append(
                ArchitectureFindingDraft(
                    rule_id="ARCH003",
                    severity=severity,
                    confidence="medium",
                    file_path=path,
                    line_start=None,
                    line_end=None,
                    symbol_name=None,
                    title=f"High dependency concentration ({in_deg} incoming dependents)",
                    description=(
                        f"Maintainability indicator: '{path}' is imported by {in_deg} internal "
                        f"modules (heuristic threshold >= {HIGH_FAN_IN_THRESHOLD}). High "
                        "fan-in marks a high-impact shared module rather than a confirmed defect."
                    ),
                    remediation=(
                        "Ensure stable public interfaces and focused responsibilities to minimize "
                        "downstream change blast radius."
                    ),
                    evidence={
                        "redacted": False,
                        "context_tags": ["high_fan_in", "maintainability_indicator"],
                        "metadata": {
                            "in_degree": in_deg,
                            "threshold": HIGH_FAN_IN_THRESHOLD,
                        },
                    },
                )
            )

    max_findings = settings.analysis_max_findings
    findings_truncated = len(findings) > max_findings
    return metrics_summary, findings[:max_findings], findings_truncated


def build_architecture_graph(
    *,
    repository_id: str,
    parse_run: RepositoryParseRun,
    repo_files: Sequence[RepositoryFile],
    parsed_files: Sequence[ParsedFile],
    symbols: Sequence[CodeSymbol],
    dependencies: Sequence[CodeDependency],
    query: ArchitectureGraphQuery,
    settings: Settings,
    expected_parse_run_id: str | None = None,
    analysis_run_id: str | None = None,
    dependencies_truncated: bool = False,
    symbols_truncated: bool = False,
) -> ArchitectureAnalysisResult:
    """Build bounded React Flow graph, architecture metrics, and findings from M3 artifacts."""
    prepared = _prepare_graph_data(
        repository_id=repository_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=symbols,
        dependencies=dependencies,
        settings=settings,
        expected_parse_run_id=expected_parse_run_id,
        dependencies_truncated=dependencies_truncated,
        symbols_truncated=symbols_truncated,
    )

    if query.view == "file":
        nodes, edges, metrics, truncated, reason = _project_file_view(
            prepared,
            query=query,
            settings=settings,
        )
    elif query.view == "package":
        nodes, edges, metrics, truncated, reason = _project_package_view(
            prepared,
            query=query,
            settings=settings,
        )
    elif query.view == "symbol":
        nodes, edges, metrics, truncated, reason = _project_symbol_view(
            prepared,
            symbols=symbols,
            query=query,
            settings=settings,
        )
    else:
        raise InvalidGraphViewError(f"Unsupported architecture graph view '{query.view}'.")

    effective_truncated = truncated or prepared.coverage.truncated
    combined_reasons: list[str] = []
    if reason:
        combined_reasons.append(reason)
    if prepared.coverage.truncation_reasons:
        combined_reasons.extend(prepared.coverage.truncation_reasons)
    effective_reason = " ".join(combined_reasons)[:500] if effective_truncated else None

    cycles_out = [] if query.view == "symbol" else list(prepared.witness_cycles)
    sccs_out = [] if query.view == "symbol" else list(prepared.scc_groups)
    cycles_truncated_out = False if query.view == "symbol" else prepared.cycles_truncated

    graph = ArchitectureGraphResponse(
        repository_id=repository_id,
        parse_run_id=parse_run.id,
        analysis_run_id=analysis_run_id,
        view=query.view,
        focus_path=query.focus_path,
        nodes=nodes,
        edges=edges,
        cycles=cycles_out[:MAX_REPORTED_CYCLE_ITEMS],
        scc_groups=sccs_out[:MAX_REPORTED_CYCLE_ITEMS],
        cycles_truncated=cycles_truncated_out,
        metrics=metrics,
        truncated=effective_truncated,
        truncation_reason=effective_reason,
        coverage=prepared.coverage,
    )
    metrics_summary, findings, findings_truncated = _build_metrics_summary_and_findings(
        prepared,
        settings=settings,
    )
    return ArchitectureAnalysisResult(
        graph=graph,
        metrics_summary=metrics_summary,
        findings=findings,
        findings_truncated=findings_truncated,
    )


def load_architecture_graph_from_db(
    db: Session,
    *,
    repository_id: str,
    query: ArchitectureGraphQuery,
    settings: Settings,
    expected_parse_run_id: str | None = None,
    analysis_run_id: str | None = None,
    dep_limit_override: int | None = None,
) -> ArchitectureAnalysisResult:
    """Load bounded M3 artifacts from SQLite and build the requested architecture graph."""
    repository = db.get(Repository, repository_id)
    if repository is None:
        raise RepositoryNotFoundError(f"Repository '{repository_id}' was not found.")
    if repository.status != "completed":
        raise RepositoryNotParsedError(
            f"Repository '{repository_id}' has not completed ingestion and parsing."
        )

    parse_run = db.scalar(
        select(RepositoryParseRun).where(
            RepositoryParseRun.repository_id == repository_id,
            RepositoryParseRun.status == "completed",
        )
    )
    if parse_run is None:
        raise RepositoryNotParsedError(
            f"Repository '{repository_id}' has not been parsed yet."
        )
    if expected_parse_run_id is not None and parse_run.id != expected_parse_run_id:
        raise AnalysisStaleError(
            "Persisted parse run does not match the expected M3 generation."
        )

    # Bound DB reads strictly rather than loading unbounded file/symbol tables into memory.
    file_limit = settings.analysis_max_files + 1
    repo_files = db.scalars(
        select(RepositoryFile)
        .where(RepositoryFile.repository_id == repository_id)
        .order_by(RepositoryFile.path.asc())
        .limit(file_limit)
    ).all()
    parsed_files = db.scalars(
        select(ParsedFile)
        .where(ParsedFile.repository_id == repository_id)
        .order_by(ParsedFile.file_path.asc())
        .limit(file_limit)
    ).all()

    dep_limit = (
        dep_limit_override
        if dep_limit_override is not None
        else max(settings.analysis_max_files * 20, 10_000)
    )
    raw_dependencies = list(
        db.scalars(
            select(CodeDependency)
            .where(CodeDependency.repository_id == repository_id)
            .order_by(CodeDependency.source_file.asc(), CodeDependency.id.asc())
            .limit(dep_limit + 1)
        ).all()
    )
    dependencies_truncated = len(raw_dependencies) > dep_limit
    dependencies = raw_dependencies[:dep_limit]

    symbols: list[CodeSymbol] = []
    symbols_truncated = False
    if query.view == "symbol" and query.focus_path is not None:
        raw_symbols = list(
            db.scalars(
                select(CodeSymbol)
                .where(
                    CodeSymbol.repository_id == repository_id,
                    CodeSymbol.file_path == query.focus_path,
                )
                .order_by(
                    CodeSymbol.start_line.asc(),
                    CodeSymbol.end_line.asc(),
                    CodeSymbol.id.asc(),
                )
                .limit(MAX_SYMBOLS_PER_FOCUS_FILE + 1)
            ).all()
        )
        symbols_truncated = len(raw_symbols) > MAX_SYMBOLS_PER_FOCUS_FILE
        symbols = raw_symbols[:MAX_SYMBOLS_PER_FOCUS_FILE]

    return build_architecture_graph(
        repository_id=repository_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=symbols,
        dependencies=dependencies,
        query=query,
        settings=settings,
        expected_parse_run_id=expected_parse_run_id,
        analysis_run_id=analysis_run_id,
        dependencies_truncated=dependencies_truncated,
        symbols_truncated=symbols_truncated,
    )
