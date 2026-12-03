"""Dependency classification, Python import resolution, and SCC cycle detection."""

import ast
import configparser
import os
import re
import stat
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import networkx as nx

from app.analyzers.base import FileParseResult, ParsedImport

MAX_REPORTED_CYCLES = 50

_PEP503_NORMALIZE_RE = re.compile(r"[-_.]+")
_REQ_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")

# Well-known PyPI package -> import module aliases used only when declared in manifests
_PYPI_IMPORT_ALIASES: dict[str, tuple[str, ...]] = {
    "beautifulsoup4": ("bs4",),
    "faiss-cpu": ("faiss",),
    "faiss-gpu": ("faiss",),
    "gitpython": ("git",),
    "huggingface-hub": ("huggingface_hub",),
    "mysqlclient": ("mysqldb",),
    "opencv-python": ("cv2",),
    "opencv-python-headless": ("cv2",),
    "pillow": ("pil",),
    "psycopg2-binary": ("psycopg2",),
    "pycryptodome": ("crypto",),
    "pydantic-settings": ("pydantic_settings",),
    "pyjwt": ("jwt",),
    "python-dateutil": ("dateutil",),
    "python-dotenv": ("dotenv",),
    "python-jose": ("jose",),
    "python-multipart": ("multipart",),
    "pytorch": ("torch",),
    "pyyaml": ("yaml",),
    "scikit-learn": ("sklearn",),
    "sentence-transformers": ("sentence_transformers",),
}


@dataclass(frozen=True, slots=True)
class ResolvedDependency:
    """Classified and resolved import relationship for persistence and graph construction."""

    source_file: str
    target_file: str | None
    target_module: str
    imported_names: list[str]
    category: str  # internal | external | stdlib | unresolved
    resolution_status: str  # resolved | unresolved
    relative_level: int
    line_number: int


@dataclass(frozen=True, slots=True)
class FileDependencyEdge:
    """Aggregated directed dependency edge between two repository files."""

    source_file: str
    target_file: str
    imported_modules: list[str]
    line_numbers: list[int]


@dataclass(frozen=True, slots=True)
class DependencyAnalysisResult:
    """Complete repository dependency summary, file edges, and SCC-based cycles."""

    dependencies: list[ResolvedDependency]
    file_edges: list[FileDependencyEdge]
    external_packages: list[str]
    stdlib_modules: list[str]
    unresolved_imports: list[str]
    circular_cycles: list[list[str]]
    strongly_connected_groups: list[list[str]] = field(default_factory=list)
    cycles_truncated: bool = False


def _normalize_pkg_name(raw_name: str) -> str:
    return _PEP503_NORMALIZE_RE.sub("-", raw_name.strip()).lower()


def _expand_declared_import_names(pkg_name: str) -> set[str]:
    normalized = _normalize_pkg_name(pkg_name)
    candidates = {normalized, normalized.replace("-", "_")}
    if normalized in _PYPI_IMPORT_ALIASES:
        candidates.update(_PYPI_IMPORT_ALIASES[normalized])
    return candidates


def _extract_req_spec_name(spec: str) -> str | None:
    stripped = spec.strip()
    if not stripped or stripped.startswith(("#", "-", "git+", "http://", "https://")):
        return None
    if "@" in stripped and not stripped.split("@", 1)[0].strip():
        return None
    match = _REQ_NAME_RE.match(stripped)
    if not match:
        return None
    return match.group(1)


def _read_manifest_safely(file_path: Path, max_bytes: int) -> str | None:
    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(file_path, open_flags)
    except OSError:
        return None

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
    except OSError:
        os.close(fd)
        return None

    try:
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError:
        return None

    if len(raw) > max_bytes or b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        return None


def extract_declared_packages(
    repo_root: Path,
    scanned_paths: list[str],
    *,
    max_file_bytes: int = 1_048_576,
) -> set[str]:
    """Extract evidence of declared third-party Python packages from repo manifests."""
    declared: set[str] = set()
    root_resolved = repo_root.resolve()

    for rel_path in scanned_paths:
        lower_path = rel_path.lower()
        filename = PurePosixPath(lower_path).name
        candidate = (root_resolved / rel_path).resolve(strict=False)
        if not candidate.is_relative_to(root_resolved):
            continue

        is_req_txt = (
            filename == "requirements.txt"
            or (filename.startswith("requirements") and filename.endswith(".txt"))
            or ("/requirements/" in f"/{lower_path}" and filename.endswith(".txt"))
        )
        if is_req_txt:
            text = _read_manifest_safely(candidate, max_file_bytes)
            if text:
                for line in text.splitlines():
                    if name := _extract_req_spec_name(line):
                        declared.update(_expand_declared_import_names(name))

        elif filename == "pyproject.toml":
            text = _read_manifest_safely(candidate, max_file_bytes)
            if text:
                try:
                    data = tomllib.loads(text)
                except tomllib.TOMLDecodeError:
                    data = {}
                project = data.get("project", {})
                if isinstance(project, dict):
                    for spec in project.get("dependencies", []) or []:
                        if isinstance(spec, str) and (name := _extract_req_spec_name(spec)):
                            declared.update(_expand_declared_import_names(name))
                    opt = project.get("optional-dependencies", {})
                    if isinstance(opt, dict):
                        for group_specs in opt.values():
                            if isinstance(group_specs, list):
                                for spec in group_specs:
                                    if isinstance(spec, str) and (
                                        name := _extract_req_spec_name(spec)
                                    ):
                                        declared.update(_expand_declared_import_names(name))
                dep_groups = data.get("dependency-groups", {})
                if isinstance(dep_groups, dict):
                    for group_specs in dep_groups.values():
                        if isinstance(group_specs, list):
                            for spec in group_specs:
                                if isinstance(spec, str) and (
                                    name := _extract_req_spec_name(spec)
                                ):
                                    declared.update(_expand_declared_import_names(name))
                poetry = data.get("tool", {}).get("poetry", {})
                if isinstance(poetry, dict):
                    for pkg_key in (poetry.get("dependencies") or {}).keys():
                        if isinstance(pkg_key, str) and pkg_key.lower() != "python":
                            declared.update(_expand_declared_import_names(pkg_key))
                    for group_val in (poetry.get("group") or {}).values():
                        if isinstance(group_val, dict):
                            for pkg_key in (group_val.get("dependencies") or {}).keys():
                                if isinstance(pkg_key, str) and pkg_key.lower() != "python":
                                    declared.update(_expand_declared_import_names(pkg_key))

        elif filename == "setup.cfg":
            text = _read_manifest_safely(candidate, max_file_bytes)
            if text:
                parser = configparser.ConfigParser()
                try:
                    parser.read_string(text)
                except configparser.Error:
                    pass
                else:
                    if parser.has_option("options", "install_requires"):
                        for line in parser.get("options", "install_requires").splitlines():
                            if name := _extract_req_spec_name(line):
                                declared.update(_expand_declared_import_names(name))
                    if parser.has_section("options.extras_require"):
                        for _, val in parser.items("options.extras_require"):
                            for line in val.splitlines():
                                if name := _extract_req_spec_name(line):
                                    declared.update(_expand_declared_import_names(name))

        elif filename == "pipfile":
            text = _read_manifest_safely(candidate, max_file_bytes)
            if text:
                try:
                    data = tomllib.loads(text)
                except tomllib.TOMLDecodeError:
                    data = {}
                for section in ("packages", "dev-packages"):
                    pkgs = data.get(section)
                    if isinstance(pkgs, dict):
                        for pkg_key in pkgs:
                            if isinstance(pkg_key, str):
                                declared.update(_expand_declared_import_names(pkg_key))

        elif filename == "setup.py":
            text = _read_manifest_safely(candidate, max_file_bytes)
            if text:
                declared.update(_extract_setup_py_requires(text))

    return declared


def _extract_setup_py_requires(source: str) -> set[str]:
    """Statically inspect setup(install_requires=[...]) literals without executing code."""
    declared: set[str] = set()
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError):
        return declared

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg in {"install_requires", "setup_requires"} and isinstance(
                    kw.value, (ast.List, ast.Tuple, ast.Set)
                ):
                    for elt in kw.value.elts:
                        if (
                            isinstance(elt, ast.Constant)
                            and isinstance(elt.value, str)
                            and (name := _extract_req_spec_name(elt.value))
                        ):
                            declared.update(_expand_declared_import_names(name))
    return declared


class _ModuleIndex:
    """Maps Python module dotted paths across flat and src/ layouts to repo file paths."""

    def __init__(self, python_files: list[str]) -> None:
        self.exact_modules: dict[str, str] = {}
        self.src_modules: dict[str, str] = {}
        self.top_level_packages: set[str] = set()

        for rel_path in sorted(python_files):
            posix = PurePosixPath(rel_path)
            parts = list(posix.parts)
            if not parts:
                continue

            if parts[-1] == "__init__.py":
                mod_parts = parts[:-1]
            else:
                mod_parts = [*parts[:-1], posix.stem]

            if not mod_parts:
                continue

            dotted = ".".join(mod_parts)
            self.exact_modules.setdefault(dotted, rel_path)
            self.top_level_packages.add(mod_parts[0])

            if len(mod_parts) >= 2 and mod_parts[0] == "src":
                stripped = ".".join(mod_parts[1:])
                self.src_modules.setdefault(stripped, rel_path)
                self.top_level_packages.add(mod_parts[1])

    def lookup_absolute(self, dotted_module: str) -> str | None:
        """Resolve an absolute dotted module path using flat then src/ layout maps."""
        if dotted_module in self.exact_modules:
            return self.exact_modules[dotted_module]
        if dotted_module in self.src_modules:
            return self.src_modules[dotted_module]
        return None

    def lookup_repo_relative(self, parts: list[str]) -> str | None:
        """Resolve an exact repo-coordinate module path (used for relative imports)."""
        if not parts:
            return None
        dotted = ".".join(parts)
        return self.exact_modules.get(dotted)

    def has_internal_root(self, top_level: str) -> bool:
        return top_level in self.top_level_packages


def _package_parts_for_file(rel_path: str) -> list[str]:
    posix = PurePosixPath(rel_path)
    parts = list(posix.parts)
    if parts and parts[-1] == "__init__.py":
        return parts[:-1]
    return parts[:-1]


def _detect_cycles_scc(
    file_edges: list[FileDependencyEdge],
) -> tuple[list[list[str]], list[list[str]], bool]:
    """Detect self-loops and strongly connected cycle components without exponential blowup."""
    graph = nx.DiGraph()
    for edge in file_edges:
        graph.add_edge(edge.source_file, edge.target_file)

    cycles: list[list[str]] = []
    scc_groups: list[list[str]] = []
    truncated = False

    # 1. Self-loops (a -> a)
    for node in sorted(nx.nodes_with_selfloops(graph)):
        if len(cycles) >= MAX_REPORTED_CYCLES:
            truncated = True
            break
        cycles.append([node, node])
        scc_groups.append([node])

    # 2. Non-trivial Strongly Connected Components in O(V + E)
    nontrivial_sccs = [
        sorted(scc)
        for scc in nx.strongly_connected_components(graph)
        if len(scc) > 1
    ]
    nontrivial_sccs.sort(key=lambda group: (len(group), group[0]))

    for scc in nontrivial_sccs:
        scc_groups.append(scc)
        if len(cycles) >= MAX_REPORTED_CYCLES:
            truncated = True
            continue

        subgraph = graph.subgraph(scc)
        start = scc[0]
        witness_cycle: list[str] | None = None
        for succ in sorted(subgraph.successors(start)):
            try:
                back_path = nx.shortest_path(subgraph, source=succ, target=start)
                witness_cycle = [start, *back_path]
                break
            except nx.NetworkXNoPath:
                continue

        if witness_cycle is not None:
            cycles.append(witness_cycle)

    return cycles, scc_groups, truncated


def analyze_dependencies(
    parse_results: list[FileParseResult],
    *,
    python_file_paths: list[str],
    declared_packages: set[str],
) -> DependencyAnalysisResult:
    """Resolve extracted imports into internal, stdlib, external, and unresolved dependencies."""
    module_index = _ModuleIndex(python_file_paths)
    stdlib_names = sys.stdlib_module_names

    resolved_deps: list[ResolvedDependency] = []
    edge_map: dict[tuple[str, str], dict[str, set[object]]] = {}
    external_set: set[str] = set()
    stdlib_set: set[str] = set()
    unresolved_set: set[str] = set()

    for file_result in parse_results:
        for imp in file_result.imports:
            file_deps = _resolve_single_import(
                imp,
                module_index=module_index,
                stdlib_names=stdlib_names,
                declared_packages=declared_packages,
            )
            for dep in file_deps:
                resolved_deps.append(dep)
                if dep.category == "internal" and dep.target_file is not None:
                    bucket = edge_map.setdefault(
                        (dep.source_file, dep.target_file),
                        {"modules": set(), "lines": set()},
                    )
                    bucket["modules"].add(dep.target_module)
                    bucket["lines"].add(dep.line_number)
                elif dep.category == "external":
                    external_set.add(dep.target_module.split(".", 1)[0])
                elif dep.category == "stdlib":
                    stdlib_set.add(dep.target_module.split(".", 1)[0])
                elif dep.category == "unresolved":
                    unresolved_set.add(dep.target_module)

    file_edges = [
        FileDependencyEdge(
            source_file=src,
            target_file=dst,
            imported_modules=sorted(str(m) for m in data["modules"]),
            line_numbers=sorted(int(ln) for ln in data["lines"]),
        )
        for (src, dst), data in sorted(edge_map.items())
    ]

    circular_cycles, scc_groups, cycles_truncated = _detect_cycles_scc(file_edges)

    return DependencyAnalysisResult(
        dependencies=resolved_deps,
        file_edges=file_edges,
        external_packages=sorted(external_set),
        stdlib_modules=sorted(stdlib_set),
        unresolved_imports=sorted(unresolved_set),
        circular_cycles=circular_cycles,
        strongly_connected_groups=scc_groups,
        cycles_truncated=cycles_truncated,
    )


def _format_imported_names(imp: ParsedImport) -> list[str]:
    return [
        f"{item.name} as {item.alias}" if item.alias else item.name
        for item in imp.names
    ]


def _resolve_single_import(
    imp: ParsedImport,
    *,
    module_index: _ModuleIndex,
    stdlib_names: frozenset[str],
    declared_packages: set[str],
) -> list[ResolvedDependency]:
    """Resolve one ParsedImport statement into one or more ResolvedDependency entries."""
    if imp.relative_level > 0:
        return _resolve_relative_import(imp, module_index=module_index)

    module_name = imp.module or ""
    if not module_name:
        return []

    formatted_names = _format_imported_names(imp)

    # For `from pkg.sub import item1, item2`, check if any imported name is a submodule
    if imp.is_from_import:
        submodule_deps: list[ResolvedDependency] = []
        non_submodule_names: list[str] = []

        for item in imp.names:
            if item.name == "*":
                non_submodule_names.append("*")
                continue
            candidate_submod = f"{module_name}.{item.name}"
            submod_target = module_index.lookup_absolute(candidate_submod)
            if submod_target is not None:
                label = f"{item.name} as {item.alias}" if item.alias else item.name
                submodule_deps.append(
                    ResolvedDependency(
                        source_file=imp.file_path,
                        target_file=submod_target,
                        target_module=candidate_submod,
                        imported_names=[label],
                        category="internal",
                        resolution_status="resolved",
                        relative_level=0,
                        line_number=imp.start_line,
                    )
                )
            else:
                label = f"{item.name} as {item.alias}" if item.alias else item.name
                non_submodule_names.append(label)

        if submodule_deps and not non_submodule_names:
            return submodule_deps

        target_file = module_index.lookup_absolute(module_name)
        if target_file is not None:
            submodule_deps.append(
                ResolvedDependency(
                    source_file=imp.file_path,
                    target_file=target_file,
                    target_module=module_name,
                    imported_names=non_submodule_names or formatted_names,
                    category="internal",
                    resolution_status="resolved",
                    relative_level=0,
                    line_number=imp.start_line,
                )
            )
            return submodule_deps

        if submodule_deps:
            # Package directory had no __init__.py (namespace pkg), remaining names unresolved
            submodule_deps.append(
                ResolvedDependency(
                    source_file=imp.file_path,
                    target_file=None,
                    target_module=module_name,
                    imported_names=non_submodule_names,
                    category="unresolved",
                    resolution_status="unresolved",
                    relative_level=0,
                    line_number=imp.start_line,
                )
            )
            return submodule_deps

    else:
        target_file = module_index.lookup_absolute(module_name)
        if target_file is not None:
            return [
                ResolvedDependency(
                    source_file=imp.file_path,
                    target_file=target_file,
                    target_module=module_name,
                    imported_names=formatted_names,
                    category="internal",
                    resolution_status="resolved",
                    relative_level=0,
                    line_number=imp.start_line,
                )
            ]

    top_level = module_name.split(".", 1)[0]
    if top_level in stdlib_names:
        return [
            ResolvedDependency(
                source_file=imp.file_path,
                target_file=None,
                target_module=module_name,
                imported_names=formatted_names,
                category="stdlib",
                resolution_status="resolved",
                relative_level=0,
                line_number=imp.start_line,
            )
        ]

    # Classify as external ONLY with declared manifest evidence
    if top_level.lower() in declared_packages:
        return [
            ResolvedDependency(
                source_file=imp.file_path,
                target_file=None,
                target_module=module_name,
                imported_names=formatted_names,
                category="external",
                resolution_status="resolved",
                relative_level=0,
                line_number=imp.start_line,
            )
        ]

    # Unknown import without internal match, stdlib membership, or manifest evidence
    return [
        ResolvedDependency(
            source_file=imp.file_path,
            target_file=None,
            target_module=module_name,
            imported_names=formatted_names,
            category="unresolved",
            resolution_status="unresolved",
            relative_level=0,
            line_number=imp.start_line,
        )
    ]


def _resolve_relative_import(
    imp: ParsedImport,
    *,
    module_index: _ModuleIndex,
) -> list[ResolvedDependency]:
    """Resolve relative Python imports (`.`, `..`) strictly within repository boundaries."""
    package_parts = _package_parts_for_file(imp.file_path)
    levels_up = imp.relative_level - 1
    dots = "." * imp.relative_level
    display_mod = f"{dots}{imp.module}" if imp.module else dots
    formatted_names = _format_imported_names(imp)

    if levels_up > len(package_parts):
        return [
            ResolvedDependency(
                source_file=imp.file_path,
                target_file=None,
                target_module=display_mod,
                imported_names=formatted_names,
                category="unresolved",
                resolution_status="unresolved",
                relative_level=imp.relative_level,
                line_number=imp.start_line,
            )
        ]

    base_parts = package_parts[: len(package_parts) - levels_up]
    if imp.module:
        target_parts = [*base_parts, *imp.module.split(".")]
        sub_deps: list[ResolvedDependency] = []
        remaining_names: list[str] = []
        for item in imp.names:
            label = f"{item.name} as {item.alias}" if item.alias else item.name
            if item.name != "*":
                sub_target = module_index.lookup_repo_relative([*target_parts, item.name])
                if sub_target is not None:
                    sub_deps.append(
                        ResolvedDependency(
                            source_file=imp.file_path,
                            target_file=sub_target,
                            target_module=f"{display_mod}.{item.name}",
                            imported_names=[label],
                            category="internal",
                            resolution_status="resolved",
                            relative_level=imp.relative_level,
                            line_number=imp.start_line,
                        )
                    )
                    continue
            remaining_names.append(label)

        if sub_deps and not remaining_names:
            return sub_deps

        target_file = module_index.lookup_repo_relative(target_parts)
        if target_file is not None:
            sub_deps.append(
                ResolvedDependency(
                    source_file=imp.file_path,
                    target_file=target_file,
                    target_module=display_mod,
                    imported_names=remaining_names or formatted_names,
                    category="internal",
                    resolution_status="resolved",
                    relative_level=imp.relative_level,
                    line_number=imp.start_line,
                )
            )
            return sub_deps

        if sub_deps:
            sub_deps.append(
                ResolvedDependency(
                    source_file=imp.file_path,
                    target_file=None,
                    target_module=display_mod,
                    imported_names=remaining_names,
                    category="unresolved",
                    resolution_status="unresolved",
                    relative_level=imp.relative_level,
                    line_number=imp.start_line,
                )
            )
            return sub_deps

        return [
            ResolvedDependency(
                source_file=imp.file_path,
                target_file=None,
                target_module=display_mod,
                imported_names=formatted_names,
                category="unresolved",
                resolution_status="unresolved",
                relative_level=imp.relative_level,
                line_number=imp.start_line,
            )
        ]

    # `from . import a, b` (module is None)
    results: list[ResolvedDependency] = []
    pkg_init_names: list[str] = []
    for item in imp.names:
        label = f"{item.name} as {item.alias}" if item.alias else item.name
        if item.name != "*":
            sub_target = module_index.lookup_repo_relative([*base_parts, item.name])
            if sub_target is not None:
                results.append(
                    ResolvedDependency(
                        source_file=imp.file_path,
                        target_file=sub_target,
                        target_module=f"{dots}{item.name}",
                        imported_names=[label],
                        category="internal",
                        resolution_status="resolved",
                        relative_level=imp.relative_level,
                        line_number=imp.start_line,
                    )
                )
                continue
        pkg_init_names.append(label)

    if pkg_init_names:
        pkg_init_file = module_index.lookup_repo_relative(base_parts)
        if pkg_init_file is not None:
            results.append(
                ResolvedDependency(
                    source_file=imp.file_path,
                    target_file=pkg_init_file,
                    target_module=dots,
                    imported_names=pkg_init_names,
                    category="internal",
                    resolution_status="resolved",
                    relative_level=imp.relative_level,
                    line_number=imp.start_line,
                )
            )
        else:
            results.append(
                ResolvedDependency(
                    source_file=imp.file_path,
                    target_file=None,
                    target_module=dots,
                    imported_names=pkg_init_names,
                    category="unresolved",
                    resolution_status="unresolved",
                    relative_level=imp.relative_level,
                    line_number=imp.start_line,
                )
            )

    return results
