"""Unit tests for import resolution, manifest evidence, and SCC cycle detection."""

from pathlib import Path

from app.analyzers.base import FileParseResult, ImportedName, ParsedImport
from app.analyzers.dependency_analyzer import (
    MAX_REPORTED_CYCLES,
    analyze_dependencies,
    extract_declared_packages,
)


def test_dependency_resolution_src_layout_relative_manifest_and_unresolved(
    tmp_path: Path,
) -> None:
    """Resolves flat/src layouts, relative imports, declared externals, and unknown imports."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["fastapi>=0.115", "PyYAML>=6.0"]\n',
        encoding="utf-8",
    )
    (tmp_path / "requirements.txt").write_text("httpx==0.28.0\n", encoding="utf-8")

    python_files = [
        "src/mypkg/__init__.py",
        "src/mypkg/main.py",
        "src/mypkg/utils.py",
        "src/mypkg/sub/worker.py",
    ]
    declared = extract_declared_packages(
        tmp_path,
        ["pyproject.toml", "requirements.txt", *python_files],
    )
    assert {"fastapi", "yaml", "httpx"}.issubset(declared)

    parse_results = [
        FileParseResult(
            file_path="src/mypkg/main.py",
            language="Python",
            parse_status="parsed",
            imports=[
                # Absolute import via src/ layout + alias
                ParsedImport(
                    file_path="src/mypkg/main.py",
                    module="mypkg.utils",
                    names=[ImportedName(name="helper", alias="h")],
                    is_from_import=True,
                    relative_level=0,
                    start_line=1,
                    end_line=1,
                ),
                # Relative import `from . import utils`
                ParsedImport(
                    file_path="src/mypkg/main.py",
                    module=None,
                    names=[ImportedName(name="utils")],
                    is_from_import=True,
                    relative_level=1,
                    start_line=2,
                    end_line=2,
                ),
                # Stdlib
                ParsedImport(
                    file_path="src/mypkg/main.py",
                    module="pathlib",
                    names=[ImportedName(name="Path")],
                    is_from_import=True,
                    relative_level=0,
                    start_line=3,
                    end_line=3,
                ),
                # Declared third-party (PyYAML -> yaml alias)
                ParsedImport(
                    file_path="src/mypkg/main.py",
                    module="yaml",
                    names=[ImportedName(name="yaml")],
                    is_from_import=False,
                    relative_level=0,
                    start_line=4,
                    end_line=4,
                ),
                # Declared third-party (fastapi)
                ParsedImport(
                    file_path="src/mypkg/main.py",
                    module="fastapi",
                    names=[ImportedName(name="FastAPI")],
                    is_from_import=True,
                    relative_level=0,
                    start_line=5,
                    end_line=5,
                ),
                # Unknown module WITHOUT manifest evidence -> MUST be unresolved, NOT external!
                ParsedImport(
                    file_path="src/mypkg/main.py",
                    module="mystery_undeclared_pkg",
                    names=[ImportedName(name="mystery_undeclared_pkg")],
                    is_from_import=False,
                    relative_level=0,
                    start_line=6,
                    end_line=6,
                ),
            ],
        ),
        FileParseResult(
            file_path="src/mypkg/sub/worker.py",
            language="Python",
            parse_status="parsed",
            imports=[
                # Relative parent import `from ..utils import helper`
                ParsedImport(
                    file_path="src/mypkg/sub/worker.py",
                    module="utils",
                    names=[ImportedName(name="helper")],
                    is_from_import=True,
                    relative_level=2,
                    start_line=1,
                    end_line=1,
                ),
                # Escaping past package root (`from .....ghost import x`)
                ParsedImport(
                    file_path="src/mypkg/sub/worker.py",
                    module="ghost",
                    names=[ImportedName(name="x")],
                    is_from_import=True,
                    relative_level=5,
                    start_line=2,
                    end_line=2,
                ),
            ],
        ),
    ]

    analysis = analyze_dependencies(
        parse_results,
        python_file_paths=python_files,
        declared_packages=declared,
    )

    assert analysis.external_packages == ["fastapi", "yaml"]
    assert analysis.stdlib_modules == ["pathlib"]
    assert sorted(analysis.unresolved_imports) == [".....ghost", "mystery_undeclared_pkg"]

    edge_pairs = {(edge.source_file, edge.target_file) for edge in analysis.file_edges}
    assert ("src/mypkg/main.py", "src/mypkg/utils.py") in edge_pairs
    assert ("src/mypkg/sub/worker.py", "src/mypkg/utils.py") in edge_pairs
    assert analysis.circular_cycles == []


def test_scc_cycle_detection_handles_cycles_self_loops_and_limits() -> None:
    """Detects self-loops, multi-node SCC cycles, and caps reported cycles safely."""
    python_files = ["a.py", "b.py", "c.py", "self_mod.py"]
    parse_results = [
        FileParseResult(
            file_path="a.py",
            language="Python",
            parse_status="parsed",
            imports=[
                ParsedImport("a.py", "b", [ImportedName("b")], False, 0, 1, 1),
            ],
        ),
        FileParseResult(
            file_path="b.py",
            language="Python",
            parse_status="parsed",
            imports=[
                ParsedImport("b.py", "c", [ImportedName("c")], False, 0, 1, 1),
            ],
        ),
        FileParseResult(
            file_path="c.py",
            language="Python",
            parse_status="parsed",
            imports=[
                ParsedImport("c.py", "a", [ImportedName("a")], False, 0, 1, 1),
            ],
        ),
        FileParseResult(
            file_path="self_mod.py",
            language="Python",
            parse_status="parsed",
            imports=[
                ParsedImport("self_mod.py", "self_mod", [ImportedName("self_mod")], False, 0, 1, 1),
            ],
        ),
    ]

    analysis = analyze_dependencies(
        parse_results,
        python_file_paths=python_files,
        declared_packages=set(),
    )

    assert ["self_mod.py", "self_mod.py"] in analysis.circular_cycles
    assert ["a.py", "b.py", "c.py", "a.py"] in analysis.circular_cycles
    assert ["a.py", "b.py", "c.py"] in analysis.strongly_connected_groups
    assert analysis.cycles_truncated is False

    # Verify truncation cap when more than MAX_REPORTED_CYCLES self-loops exist
    many_files = [f"m_{i}.py" for i in range(MAX_REPORTED_CYCLES + 5)]
    many_results = [
        FileParseResult(
            file_path=f,
            language="Python",
            parse_status="parsed",
            imports=[ParsedImport(f, f[:-3], [ImportedName(f[:-3])], False, 0, 1, 1)],
        )
        for f in many_files
    ]
    capped = analyze_dependencies(
        many_results,
        python_file_paths=many_files,
        declared_packages=set(),
    )
    assert len(capped.circular_cycles) == MAX_REPORTED_CYCLES
    assert capped.cycles_truncated is True


def test_ambiguous_flat_vs_src_layout_prefers_exact_flat_match() -> None:
    """When both flat `pkg/mod.py` and `src/pkg/mod.py` exist, flat exact match wins."""
    python_files = ["pkg/__init__.py", "pkg/mod.py", "src/pkg/__init__.py", "src/pkg/mod.py"]
    parse_results = [
        FileParseResult(
            file_path="app.py",
            language="Python",
            parse_status="parsed",
            imports=[ParsedImport("app.py", "pkg.mod", [ImportedName("x")], True, 0, 1, 1)],
        )
    ]
    analysis = analyze_dependencies(
        parse_results,
        python_file_paths=[*python_files, "app.py"],
        declared_packages=set(),
    )
    assert [(e.source_file, e.target_file) for e in analysis.file_edges] == [
        ("app.py", "pkg/mod.py")
    ]
