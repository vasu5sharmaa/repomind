"""Phase 2 tests for deterministic M6 architecture graph engine and findings."""

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.analyzers.architecture_graph import (
    HIGH_FAN_IN_THRESHOLD,
    HIGH_FAN_OUT_THRESHOLD,
    MAX_EDGE_IMPORTED_MODULES,
    MAX_EDGE_LINE_NUMBERS,
    build_architecture_graph,
    load_architecture_graph_from_db,
)
from app.core.config import Settings
from app.core.exceptions import (
    AnalysisStaleError,
    InvalidGraphViewError,
    RepositorySecurityError,
)
from app.database.session import create_db_engine, create_session_factory, init_db
from app.models.code_analysis import CodeDependency, CodeSymbol, ParsedFile, RepositoryParseRun
from app.models.repository import Repository, RepositoryFile
from app.schemas.architecture import ArchitectureGraphQuery


def _rf(
    repo_id: str,
    path: str,
    *,
    language: str | None = "Python",
    line_count: int = 20,
    is_important: bool = False,
) -> RepositoryFile:
    return RepositoryFile(
        repository_id=repo_id,
        path=path,
        name=path.rsplit("/", 1)[-1],
        extension=f".{path.rsplit('.', 1)[-1]}" if "." in path else "",
        language=language,
        size_bytes=line_count * 25,
        line_count=line_count,
        is_important=is_important,
        sha256="a" * 64,
    )


def _pf(
    repo_id: str,
    path: str,
    *,
    language: str | None = "Python",
    parse_status: str = "parsed",
    symbol_count: int = 1,
    import_count: int = 1,
) -> ParsedFile:
    return ParsedFile(
        repository_id=repo_id,
        file_path=path,
        language=language,
        parse_status=parse_status,
        symbol_count=symbol_count,
        import_count=import_count,
    )


def _dep(
    repo_id: str,
    src: str,
    dst: str | None,
    module: str,
    *,
    category: str = "internal",
    line: int = 1,
) -> CodeDependency:
    return CodeDependency(
        repository_id=repo_id,
        source_file=src,
        target_file=dst,
        target_module=module,
        imported_names_json="[]",
        category=category,
        resolution_status="resolved",
        relative_level=0,
        line_number=line,
    )


def _sym(
    repo_id: str,
    file_path: str,
    kind: str,
    name: str,
    qualified_name: str,
    *,
    parent_symbol: str | None = None,
    start_line: int = 1,
    end_line: int = 5,
) -> CodeSymbol:
    return CodeSymbol(
        repository_id=repo_id,
        file_path=file_path,
        kind=kind,
        name=name,
        qualified_name=qualified_name,
        parent_symbol=parent_symbol,
        start_line=start_line,
        end_line=end_line,
    )


def _parse_run(
    repo_id: str,
    *,
    run_id: str = "parse-1",
    file_edges: list[dict[str, object]] | None = None,
    cycles: list[list[str]] | None = None,
    scc_groups: list[list[str]] | None = None,
    cycles_truncated: bool = False,
) -> RepositoryParseRun:
    return RepositoryParseRun(
        id=run_id,
        repository_id=repo_id,
        status="completed",
        file_edges_json=json.dumps(file_edges or []),
        circular_cycles_json=json.dumps(cycles or []),
        scc_groups_json=json.dumps(scc_groups or []),
        cycles_truncated=cycles_truncated,
    )


def test_file_view_external_toggle_isolated_files_and_id_collisions(tmp_path: Path) -> None:
    """File graph tracks fan-in/out, optional externals, non-colliding IDs, and isolated files."""
    repo_id = "repo-1"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_files = [
        _rf(repo_id, "app/main.py", is_important=True, line_count=80),
        _rf(repo_id, "app/requests.py", line_count=30),
        _rf(repo_id, "scripts/standalone.py", line_count=15),
    ]
    parsed_files = [
        _pf(repo_id, "app/main.py", symbol_count=4),
        _pf(repo_id, "app/requests.py", symbol_count=2),
        _pf(repo_id, "scripts/standalone.py", symbol_count=1),
    ]
    dependencies = [
        _dep(repo_id, "app/main.py", "app/requests.py", "app.requests", line=2),
        _dep(repo_id, "app/main.py", None, "requests", category="external", line=3),
    ]
    parse_run = _parse_run(
        repo_id,
        file_edges=[
            {
                "source_file": "app/main.py",
                "target_file": "app/requests.py",
                "imported_modules": ["app.requests"],
                "line_numbers": [2],
            }
        ],
    )

    no_ext = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=dependencies,
        query=ArchitectureGraphQuery(view="file", include_external=False),
        settings=settings,
    )
    node_ids_no_ext = {n.id for n in no_ext.graph.nodes}
    assert node_ids_no_ext == {
        "file:app/main.py",
        "file:app/requests.py",
        "file:scripts/standalone.py",
    }
    assert no_ext.metrics_summary.isolated_file_count == 1
    assert no_ext.metrics_summary.isolated_files == ["scripts/standalone.py"]
    assert no_ext.findings == []  # Isolated files are never penalized as dead code

    with_ext = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=dependencies,
        query=ArchitectureGraphQuery(view="file", include_external=True),
        settings=settings,
    )
    by_id = {n.id: n for n in with_ext.graph.nodes}
    assert "file:app/requests.py" in by_id
    assert "ext:requests" in by_id
    assert by_id["ext:requests"].type == "external_package"
    assert by_id["file:app/main.py"].data.out_degree == 1
    assert by_id["file:app/requests.py"].data.in_degree == 1
    assert with_ext.graph.metrics.full_node_count == 4
    assert with_ext.graph.metrics.full_edge_count == 2


def test_package_aggregation_distinguishes_packages_and_prevents_false_cycles(
    tmp_path: Path,
) -> None:
    """Package view distinguishes __init__.py packages from dirs and avoids aggregation cycles."""
    repo_id = "repo-pkg"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_files = [
        _rf(repo_id, "pkg_a/__init__.py"),
        _rf(repo_id, "pkg_a/x.py"),
        _rf(repo_id, "pkg_a/w.py"),
        _rf(repo_id, "pkg_b/y.py"),
        _rf(repo_id, "pkg_b/z.py"),
    ]
    parsed_files = [_pf(repo_id, rf.path) for rf in repo_files]
    # File graph is acyclic: x -> y and z -> w, which crosses pkg_a <-> pkg_b on aggregation
    parse_run = _parse_run(
        repo_id,
        file_edges=[
            {
                "source_file": "pkg_a/x.py",
                "target_file": "pkg_b/y.py",
                "imported_modules": ["pkg_b.y"],
                "line_numbers": [1, 2],
            },
            {
                "source_file": "pkg_b/z.py",
                "target_file": "pkg_a/w.py",
                "imported_modules": ["pkg_a.w"],
                "line_numbers": [4],
            },
        ],
        cycles=[],
        scc_groups=[],
    )

    result = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="package"),
        settings=settings,
    )
    by_id = {n.id: n for n in result.graph.nodes}
    assert "pkg:pkg_a" in by_id
    assert by_id["pkg:pkg_a"].data.group_kind == "python_package"
    assert by_id["pkg:pkg_a"].data.member_count == 3
    assert "dir:pkg_b" in by_id
    assert by_id["dir:pkg_b"].data.group_kind == "directory_group"
    assert by_id["dir:pkg_b"].data.member_count == 2

    # Mutual aggregated edges must NOT falsely report a cycle when M3 has no cyclic SCC
    assert len(result.graph.edges) == 2
    for edge in result.graph.edges:
        assert edge.type == "package_dependency"
        assert edge.relationship_kind == "aggregation"
        assert edge.data.is_cycle is False
        assert edge.animated is False
    assert all(not n.data.in_cycle for n in result.graph.nodes)
    assert result.metrics_summary.verified_package_count == 1
    assert result.metrics_summary.directory_group_count == 1


def test_symbol_view_containment_duplicate_names_and_determinism(tmp_path: Path) -> None:
    """Symbol view preserves line ranges, duplicate symbol names, containment, and ordering."""
    repo_id = "repo-sym"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_files = [_rf(repo_id, "src/worker.py", line_count=50)]
    parsed_files = [_pf(repo_id, "src/worker.py", symbol_count=5)]
    symbols = [
        _sym(repo_id, "src/worker.py", "class", "Worker", "Worker", start_line=1, end_line=20),
        _sym(
            repo_id,
            "src/worker.py",
            "async_function",
            "run",
            "Worker.run",
            parent_symbol="Worker",
            start_line=5,
            end_line=18,
        ),
        _sym(repo_id, "src/worker.py", "function", "helper", "helper", start_line=22, end_line=28),
        _sym(repo_id, "src/worker.py", "function", "helper", "helper", start_line=32, end_line=38),
        _sym(
            repo_id,
            "src/worker.py",
            "module_variable",
            "DEFAULT_TIMEOUT",
            "DEFAULT_TIMEOUT",
            start_line=40,
            end_line=40,
        ),
    ]
    parse_run = _parse_run(repo_id)

    res_a = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=symbols,
        dependencies=[],
        query=ArchitectureGraphQuery(view="symbol", focus_path="src/worker.py"),
        settings=settings,
    )
    # Reverse input order to prove deterministic IDs, ordering, and coordinates
    res_b = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=list(reversed(repo_files)),
        parsed_files=list(reversed(parsed_files)),
        symbols=list(reversed(symbols)),
        dependencies=[],
        query=ArchitectureGraphQuery(view="symbol", focus_path="src/worker.py"),
        settings=settings,
    )
    assert res_a.graph.model_dump_json() == res_b.graph.model_dump_json()

    sym_nodes = [n for n in res_a.graph.nodes if n.type == "symbol"]
    assert len(sym_nodes) == 5
    helper_nodes = [n for n in sym_nodes if n.label == "helper"]
    assert len(helper_nodes) == 2
    assert helper_nodes[0].id != helper_nodes[1].id
    assert {(n.data.line_start, n.data.line_end) for n in helper_nodes} == {(22, 28), (32, 38)}

    for edge in res_a.graph.edges:
        assert edge.type == "contains_symbol"
        assert edge.relationship_kind == "containment"
        assert edge.data.is_cycle is False
        assert edge.animated is False


def test_cycles_self_loops_cycle_only_filter_and_truncation_preserved(tmp_path: Path) -> None:
    """Genuine self-loops and cyclic SCCs are highlighted; cycle-only filters cleanly."""
    repo_id = "repo-cyc"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_files = [
        _rf(repo_id, "a.py"),
        _rf(repo_id, "b.py"),
        _rf(repo_id, "self_mod.py"),
        _rf(repo_id, "clean.py"),
    ]
    parsed_files = [_pf(repo_id, rf.path) for rf in repo_files]
    parse_run = _parse_run(
        repo_id,
        file_edges=[
            {
                "source_file": "a.py",
                "target_file": "b.py",
                "imported_modules": ["b"],
                "line_numbers": [1],
            },
            {
                "source_file": "b.py",
                "target_file": "a.py",
                "imported_modules": ["a"],
                "line_numbers": [1],
            },
            {
                "source_file": "self_mod.py",
                "target_file": "self_mod.py",
                "imported_modules": ["self_mod"],
                "line_numbers": [2],
            },
            {
                "source_file": "clean.py",
                "target_file": "a.py",
                "imported_modules": ["a"],
                "line_numbers": [1],
            },
        ],
        cycles=[["self_mod.py", "self_mod.py"], ["a.py", "b.py", "a.py"]],
        scc_groups=[["self_mod.py"], ["a.py", "b.py"]],
        cycles_truncated=True,
    )

    full = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="file", include_cycles_only=False),
        settings=settings,
    )
    assert full.graph.cycles_truncated is True
    assert len(full.graph.scc_groups) == 2
    assert len(full.graph.cycles) == 2
    edge_flags = {f"{e.source}->{e.target}": e.data.is_cycle for e in full.graph.edges}
    assert edge_flags["file:a.py->file:b.py"] is True
    assert edge_flags["file:self_mod.py->file:self_mod.py"] is True
    assert edge_flags["file:clean.py->file:a.py"] is False

    cycles_only = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="file", include_cycles_only=True),
        settings=settings,
    )
    assert {n.id for n in cycles_only.graph.nodes} == {
        "file:a.py",
        "file:b.py",
        "file:self_mod.py",
    }
    assert all(e.data.is_cycle for e in cycles_only.graph.edges)


def test_focus_prefix_boundaries_empty_neighborhood_and_invalid_targets(tmp_path: Path) -> None:
    """Focus filtering enforces path-component boundaries and distinguishes missing vs isolated."""
    repo_id = "repo-focus"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_files = [
        _rf(repo_id, "app/__init__.py"),
        _rf(repo_id, "app/main.py"),
        _rf(repo_id, "app_extra/extra.py"),
        _rf(repo_id, "shared/util.py"),
        _rf(repo_id, "isolated.py"),
    ]
    parsed_files = [_pf(repo_id, rf.path) for rf in repo_files]
    parse_run = _parse_run(
        repo_id,
        file_edges=[
            {
                "source_file": "app/main.py",
                "target_file": "shared/util.py",
                "imported_modules": ["shared.util"],
                "line_numbers": [1],
            },
            {
                "source_file": "app_extra/extra.py",
                "target_file": "shared/util.py",
                "imported_modules": ["shared.util"],
                "line_numbers": [1],
            },
        ],
    )

    focused_dir = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="file", focus_path="app"),
        settings=settings,
    )
    returned_ids = {n.id for n in focused_dir.graph.nodes}
    assert "file:app/main.py" in returned_ids
    assert "file:shared/util.py" in returned_ids
    assert "file:app_extra/extra.py" not in returned_ids

    # Valid isolated focus target produces 1 node, 0 edges (empty neighborhood, not an error)
    isolated_focus = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="file", focus_path="isolated.py"),
        settings=settings,
    )
    assert [n.id for n in isolated_focus.graph.nodes] == ["file:isolated.py"]
    assert isolated_focus.graph.edges == []

    # Nonexistent focus target raises 422 InvalidGraphViewError
    with pytest.raises(InvalidGraphViewError):
        build_architecture_graph(
            repository_id=repo_id,
            parse_run=parse_run,
            repo_files=repo_files,
            parsed_files=parsed_files,
            symbols=[],
            dependencies=[],
            query=ArchitectureGraphQuery(view="file", focus_path="app_nonexistent"),
            settings=settings,
        )

    # Directory focus target in symbol view is ambiguous -> raises InvalidGraphViewError
    with pytest.raises(InvalidGraphViewError):
        build_architecture_graph(
            repository_id=repo_id,
            parse_run=parse_run,
            repo_files=repo_files,
            parsed_files=parsed_files,
            symbols=[],
            dependencies=[],
            query=ArchitectureGraphQuery(view="symbol", focus_path="app"),
            settings=settings,
        )

    # Path traversal rejected
    for unsafe_path in ("../secret.py", "/etc/passwd", "C:\\win\\a.py"):
        with pytest.raises(ValidationError):
            ArchitectureGraphQuery(view="file", focus_path=unsafe_path)


def test_isolation_and_tampered_persisted_paths_rejected(tmp_path: Path) -> None:
    """Reject cross-repository artifacts, mismatched parse runs, and unsafe persisted paths."""
    repo_id = "repo-iso"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    valid_run = _parse_run(repo_id, run_id="parse-expected")

    with pytest.raises(RepositorySecurityError):
        build_architecture_graph(
            repository_id=repo_id,
            parse_run=valid_run,
            repo_files=[_rf("other-repo", "a.py")],
            parsed_files=[],
            symbols=[],
            dependencies=[],
            query=ArchitectureGraphQuery(view="file"),
            settings=settings,
        )

    with pytest.raises(AnalysisStaleError):
        build_architecture_graph(
            repository_id=repo_id,
            parse_run=valid_run,
            repo_files=[],
            parsed_files=[],
            symbols=[],
            dependencies=[],
            query=ArchitectureGraphQuery(view="file"),
            settings=settings,
            expected_parse_run_id="parse-older",
        )

    with pytest.raises(RepositorySecurityError):
        build_architecture_graph(
            repository_id=repo_id,
            parse_run=valid_run,
            repo_files=[_rf(repo_id, "../../escape.py")],
            parsed_files=[],
            symbols=[],
            dependencies=[],
            query=ArchitectureGraphQuery(view="file"),
            settings=settings,
        )


def test_truncation_bounded_metadata_no_dangling_edges_and_metrics_split(
    tmp_path: Path,
) -> None:
    """Enforce node/edge limits, bound edge metadata lists, and prevent dangling edges."""
    repo_id = "repo-trunc"
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        analysis_hard_graph_max_nodes=12,
        analysis_hard_graph_max_edges=12,
        analysis_default_graph_max_nodes=10,
        analysis_default_graph_max_edges=10,
    )
    repo_files = [_rf(repo_id, f"mod_{i:02d}.py", is_important=(i == 0)) for i in range(15)]
    parsed_files = [_pf(repo_id, rf.path) for rf in repo_files]

    many_modules = [f"mod_00.sym_{j:03d}" for j in range(80)]
    many_lines = list(range(1, 85))
    edges = [
        {
            "source_file": f"mod_{i:02d}.py",
            "target_file": "mod_00.py",
            "imported_modules": many_modules if i == 1 else [f"mod_{i:02d}"],
            "line_numbers": many_lines if i == 1 else [i],
        }
        for i in range(1, 15)
    ]
    parse_run = _parse_run(repo_id, file_edges=edges)

    res = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="file", max_nodes=5, max_edges=3),
        settings=settings,
    )
    g = res.graph
    assert g.truncated is True
    assert g.truncation_reason is not None
    assert g.metrics.full_node_count == 15
    assert g.metrics.full_edge_count == 14
    assert g.metrics.returned_node_count == 5
    assert g.metrics.returned_edge_count == 3

    returned_ids = {n.id for n in g.nodes}
    assert "file:mod_00.py" in returned_ids  # Important high-fan-in hub preserved
    for edge in g.edges:
        assert edge.source in returned_ids
        assert edge.target in returned_ids
        assert len(edge.data.imported_modules) <= MAX_EDGE_IMPORTED_MODULES
        assert len(edge.data.line_numbers) <= MAX_EDGE_LINE_NUMBERS


def test_empty_repo_unsupported_languages_and_architecture_findings(tmp_path: Path) -> None:
    """Empty repos and unsupported languages report honest coverage; coupling heuristics work."""
    repo_id = "repo-empty"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    empty_res = build_architecture_graph(
        repository_id=repo_id,
        parse_run=_parse_run(repo_id),
        repo_files=[],
        parsed_files=[],
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="file"),
        settings=settings,
    )
    assert empty_res.graph.nodes == []
    assert empty_res.graph.coverage.total_repo_files == 0
    assert empty_res.graph.coverage.coverage_ratio is None
    assert empty_res.graph.coverage.is_complete_coverage is False

    # High fan-out, high fan-in, and unsupported language coverage
    mixed_id = "repo-mixed"
    target_count = max(HIGH_FAN_OUT_THRESHOLD, HIGH_FAN_IN_THRESHOLD)
    mixed_files = [
        _rf(mixed_id, "orchestrator.py"),
        _rf(mixed_id, "core_hub.py"),
        _rf(mixed_id, "README.md", language="Markdown"),
        *[_rf(mixed_id, f"leaf_{i:02d}.py") for i in range(target_count)],
    ]
    mixed_parsed = [
        _pf(mixed_id, "orchestrator.py"),
        _pf(mixed_id, "core_hub.py"),
        _pf(mixed_id, "README.md", language="Markdown", parse_status="unsupported", symbol_count=0),
        *[_pf(mixed_id, f"leaf_{i:02d}.py") for i in range(target_count)],
    ]
    edges = [
        {
            "source_file": "orchestrator.py",
            "target_file": f"leaf_{i:02d}.py",
            "imported_modules": [f"leaf_{i:02d}"],
            "line_numbers": [i + 1],
        }
        for i in range(target_count)
    ] + [
        {
            "source_file": f"leaf_{i:02d}.py",
            "target_file": "core_hub.py",
            "imported_modules": ["core_hub"],
            "line_numbers": [1],
        }
        for i in range(target_count)
    ]

    mixed_res = build_architecture_graph(
        repository_id=mixed_id,
        parse_run=_parse_run(mixed_id, file_edges=edges),
        repo_files=mixed_files,
        parsed_files=mixed_parsed,
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="file"),
        settings=settings,
    )
    assert mixed_res.graph.coverage.unsupported_language_files == 1
    assert mixed_res.graph.coverage.is_complete_coverage is False
    rule_ids = {f.rule_id for f in mixed_res.findings}
    assert {"ARCH002", "ARCH003"}.issubset(rule_ids)
    for finding in mixed_res.findings:
        if finding.rule_id in {"ARCH002", "ARCH003"}:
            assert "maintainability indicator" in finding.description.lower()
            assert "confirmed defect" in finding.description.lower()


def test_db_loader_and_zero_execution_network_or_ml_side_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounded DB loader works end-to-end with zero subprocess, network, or ML imports."""
    def forbid(*_args, **_kwargs):
        raise AssertionError("Architecture graph must never call subprocess or HTTP clients.")

    monkeypatch.setattr(subprocess, "run", forbid)
    monkeypatch.setattr(subprocess, "Popen", forbid)
    monkeypatch.setattr(httpx, "get", forbid)
    monkeypatch.setattr(httpx.Client, "request", forbid)

    before_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)

    with sf() as db:
        db.add(
            Repository(
                id="repo-db",
                url="https://github.com/octocat/repo-db",
                owner="octocat",
                name="repo-db",
                status="completed",
            )
        )
        db.flush()
        db.add(_rf("repo-db", "app/mod.py", line_count=12))
        db.add(_pf("repo-db", "app/mod.py", symbol_count=1))
        db.add(
            _sym("repo-db", "app/mod.py", "function", "greet", "greet", start_line=1, end_line=3)
        )
        db.add(_parse_run("repo-db", run_id="parse-db"))
        db.commit()

        loaded = load_architecture_graph_from_db(
            db,
            repository_id="repo-db",
            query=ArchitectureGraphQuery(view="symbol", focus_path="app/mod.py"),
            settings=settings,
            expected_parse_run_id="parse-db",
        )
        assert [n.id for n in loaded.graph.nodes] == [
            "file:app/mod.py",
            "sym:app/mod.py:greet@L1-3#function#0",
        ]

    engine.dispose()
    after_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    assert after_ml == before_ml


def test_graph_delimiter_id_collision_resistance_and_db_dep_truncation(tmp_path: Path) -> None:
    """Escaped IDs prevent delimiter collisions and DB dependency caps mark incomplete metrics."""
    repo_id = "repo-hard"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_files = [
        _rf(repo_id, "a->b.py"),
        _rf(repo_id, "c.py"),
        _rf(repo_id, "a.py"),
        _rf(repo_id, "b->c.py"),
    ]
    parsed_files = [_pf(repo_id, rf.path) for rf in repo_files]
    parse_run = _parse_run(
        repo_id,
        file_edges=[
            {
                "source_file": "a->b.py",
                "target_file": "c.py",
                "imported_modules": ["c"],
                "line_numbers": [1],
            },
            {
                "source_file": "a.py",
                "target_file": "b->c.py",
                "imported_modules": ["b"],
                "line_numbers": [2],
            },
        ],
    )
    res = build_architecture_graph(
        repository_id=repo_id,
        parse_run=parse_run,
        repo_files=repo_files,
        parsed_files=parsed_files,
        symbols=[],
        dependencies=[],
        query=ArchitectureGraphQuery(view="file"),
        settings=settings,
    )
    node_ids = [n.id for n in res.graph.nodes]
    edge_ids = [e.id for e in res.graph.edges]
    assert len(node_ids) == len(set(node_ids)) == 4
    assert len(edge_ids) == len(set(edge_ids)) == 2

    # Verify DB loader reports partial coverage/metrics when CodeDependency cap omits rows
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    with sf() as db:
        db.add(
            Repository(
                id="repo-cap",
                url="https://github.com/octocat/repo-cap",
                owner="octocat",
                name="repo-cap",
                status="completed",
            )
        )
        db.flush()
        db.add(_rf("repo-cap", "main.py"))
        db.add(_pf("repo-cap", "main.py"))
        db.add(_parse_run("repo-cap", run_id="p-cap"))
        for idx in range(4):
            db.add(
                _dep(
                    "repo-cap",
                    "main.py",
                    None,
                    f"ext_pkg_{idx}",
                    category="external",
                    line=idx + 1,
                )
            )
        db.commit()

        loaded = load_architecture_graph_from_db(
            db,
            repository_id="repo-cap",
            query=ArchitectureGraphQuery(view="file", include_external=True),
            settings=settings,
            dep_limit_override=2,
        )
        assert loaded.graph.truncated is True
        assert loaded.graph.coverage.truncated is True
        assert loaded.metrics_summary.metrics_incomplete is True
    engine.dispose()


def test_external_package_id_single_encoding_and_unicode_safety(tmp_path: Path) -> None:
    """External package identifiers encode delimiters/percent/Unicode exactly once."""
    repo_id = "repo-ext-enc"
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_files = [_rf(repo_id, "pkg/mod.py")]
    parsed_files = [_pf(repo_id, "pkg/mod.py")]
    dependencies = [
        _dep(repo_id, "pkg/mod.py", None, "pkg%20name.sub", category="external", line=1),
        _dep(repo_id, "pkg/mod.py", None, "bad:dep->edge.client", category="external", line=2),
        _dep(repo_id, "pkg/mod.py", None, "café_lib.api", category="external", line=3),
    ]
    parse_run = _parse_run(repo_id)

    for view in ("file", "package"):
        res = build_architecture_graph(
            repository_id=repo_id,
            parse_run=parse_run,
            repo_files=repo_files,
            parsed_files=parsed_files,
            symbols=[],
            dependencies=dependencies,
            query=ArchitectureGraphQuery(view=view, include_external=True),
            settings=settings,
        )
        ext_nodes = {
            n.data.package_name: n
            for n in res.graph.nodes
            if n.type == "external_package"
        }
        assert "pkg%20name" in ext_nodes
        assert ext_nodes["pkg%20name"].id == "ext:pkg%2520name"  # Encoded once, never %252520
        assert ext_nodes["pkg%20name"].label == "pkg%20name"

        assert "bad:dep->edge" in ext_nodes
        assert ext_nodes["bad:dep->edge"].id == "ext:bad%3Adep-%3Eedge"
        assert ext_nodes["bad:dep->edge"].label == "bad:dep->edge"

        assert "café_lib" in ext_nodes
        assert ext_nodes["café_lib"].label == "café_lib"

        node_ids = {n.id for n in res.graph.nodes}
        for edge in res.graph.edges:
            assert edge.source in node_ids
            assert edge.target in node_ids
        ext_targets = {e.target for e in res.graph.edges if e.type == "external_import"}
        assert ext_targets == {n.id for n in ext_nodes.values()}
