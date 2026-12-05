"""Deterministic Python AST quality & security analyzer and finding normalization."""

import ast
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from app.analyzers.source_snapshot import SnapshotFile, SourceSnapshot
from app.core.config import Settings
from app.core.exceptions import RepositorySecurityError
from app.schemas.architecture import (
    AnalysisCoverageSchema,
    ScannerExecutionStatusSchema,
)

# Documented AST quality thresholds
QUAL_COMPLEXITY_LOW_THRESHOLD = 12
QUAL_COMPLEXITY_MEDIUM_THRESHOLD = 20
QUAL_FUNC_LENGTH_LOW_THRESHOLD = 60
QUAL_FUNC_LENGTH_MEDIUM_THRESHOLD = 120
QUAL_NESTING_LOW_THRESHOLD = 5
QUAL_NESTING_MEDIUM_THRESHOLD = 7
QUAL_PARAM_COUNT_LOW_THRESHOLD = 7
QUAL_PARAM_COUNT_MEDIUM_THRESHOLD = 10

MAX_AST_NODES_PER_FILE = 25_000
MAX_RULE_FINDINGS_PER_FILE = 100

SEVERITY_RANK: dict[str, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}
CONFIDENCE_RANK: dict[str, int] = {
    "high": 0,
    "medium": 1,
    "low": 2,
}
SOURCE_PRIORITY: dict[str, int] = {
    "ast_security": 0,
    "ast_quality": 1,
    "architecture": 2,
    "ruff": 3,
}

# Canonical rule family mapping for deterministic cross-scanner deduplication
RULE_FAMILY_MAP: dict[str, str] = {
    "SEC_EVAL_EXEC": "dynamic_code_exec",
    "S102": "dynamic_code_exec",
    "S307": "dynamic_code_exec",
    "SEC_UNSAFE_PICKLE": "unsafe_deserialization",
    "S301": "unsafe_deserialization",
    "S302": "unsafe_deserialization",
    "SEC_SUBPROCESS_SHELL": "subprocess_shell",
    "S602": "subprocess_shell",
    "S605": "subprocess_shell",
    "SEC_SQL_INJECTION": "sql_string_construction",
    "S608": "sql_string_construction",
    "SEC_HARDCODED_SECRET": "hardcoded_credential",
    "S105": "hardcoded_credential",
    "S106": "hardcoded_credential",
    "S107": "hardcoded_credential",
    "SEC_TLS_VERIFY_DISABLED": "tls_verification_disabled",
    "S501": "tls_verification_disabled",
    "SEC_WEAK_CRYPTO": "weak_cryptography",
    "S303": "weak_cryptography",
    "S304": "weak_cryptography",
    "S324": "weak_cryptography",
    "SEC_UNSAFE_YAML": "unsafe_yaml_load",
    "S506": "unsafe_yaml_load",
    "QUAL_MUTABLE_DEFAULT": "mutable_default_argument",
    "B006": "mutable_default_argument",
    "QUAL_BROAD_EXCEPT": "broad_exception_handler",
    "E722": "broad_exception_handler",
    "B001": "broad_exception_handler",
    "QUAL_COMPLEXITY": "cyclomatic_complexity",
    "QUAL_FUNC_LENGTH": "function_length",
    "QUAL_NESTING_DEPTH": "nesting_depth",
    "QUAL_PARAM_COUNT": "parameter_count",
    "QUAL_MISSING_DOCSTRING": "missing_docstring",
}

AST_RULE_CATALOG: dict[str, dict[str, str]] = {
    "QUAL_COMPLEXITY": {"category": "quality", "family": "cyclomatic_complexity"},
    "QUAL_FUNC_LENGTH": {"category": "quality", "family": "function_length"},
    "QUAL_NESTING_DEPTH": {"category": "quality", "family": "nesting_depth"},
    "QUAL_PARAM_COUNT": {"category": "quality", "family": "parameter_count"},
    "QUAL_BROAD_EXCEPT": {"category": "quality", "family": "broad_exception_handler"},
    "QUAL_MUTABLE_DEFAULT": {"category": "quality", "family": "mutable_default_argument"},
    "QUAL_MISSING_DOCSTRING": {"category": "quality", "family": "missing_docstring"},
    "SEC_EVAL_EXEC": {"category": "security", "family": "dynamic_code_exec"},
    "SEC_UNSAFE_PICKLE": {"category": "security", "family": "unsafe_deserialization"},
    "SEC_SUBPROCESS_SHELL": {"category": "security", "family": "subprocess_shell"},
    "SEC_SQL_INJECTION": {"category": "security", "family": "sql_string_construction"},
    "SEC_HARDCODED_SECRET": {"category": "security", "family": "hardcoded_credential"},
    "SEC_TLS_VERIFY_DISABLED": {"category": "security", "family": "tls_verification_disabled"},
    "SEC_WEAK_CRYPTO": {"category": "security", "family": "weak_cryptography"},
    "SEC_UNSAFE_YAML": {"category": "security", "family": "unsafe_yaml_load"},
}

_SENSITIVE_IDENTIFIERS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "secret_key",
        "client_secret",
        "api_key",
        "apikey",
        "access_token",
        "auth_token",
        "bearer_token",
        "private_key",
        "signing_key",
        "jwt_secret",
        "db_password",
        "database_password",
        "token",
    }
)
_IGNORED_PLACEHOLDER_LITERALS: frozenset[str] = frozenset({"***", "<redacted>", "redacted"})
_SQL_KEYWORD_RE = re.compile(
    r"(?i)\b(?:SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|DROP\s+TABLE|ALTER\s+TABLE)\b"
)
_PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")

_PICKLE_TARGETS: frozenset[str] = frozenset(
    {
        "pickle.load",
        "pickle.loads",
        "_pickle.load",
        "_pickle.loads",
        "cPickle.load",
        "cPickle.loads",
        "marshal.load",
        "marshal.loads",
        "shelve.open",
    }
)
_SUBPROCESS_SHELL_TARGETS: frozenset[str] = frozenset(
    {
        "subprocess.run",
        "subprocess.Popen",
        "subprocess.call",
        "subprocess.check_call",
        "subprocess.check_output",
        "subprocess.getoutput",
        "subprocess.getstatusoutput",
    }
)
_HTTP_CLIENT_MODULES: frozenset[str] = frozenset({"requests", "httpx", "urllib3", "aiohttp"})
_WEAK_HASH_TARGETS: frozenset[str] = frozenset(
    {
        "hashlib.md5",
        "hashlib.sha1",
        "Crypto.Hash.MD5.new",
        "Crypto.Hash.SHA.new",
        "Cryptodome.Hash.MD5.new",
        "Cryptodome.Hash.SHA.new",
    }
)
_MUTABLE_CTOR_NAMES: frozenset[str] = frozenset({"list", "dict", "set", "defaultdict", "deque"})


@dataclass(frozen=True)
class AnalysisFindingDraft:
    """Normalized finding draft produced by AST, Ruff, or Architecture analyzers."""

    rule_id: str
    source: str  # "architecture" | "ast_quality" | "ast_security" | "ruff"
    category: str  # "architecture" | "quality" | "security"
    severity: str  # "critical" | "high" | "medium" | "low" | "info"
    confidence: str  # "high" | "medium" | "low"
    file_path: str | None
    line_start: int | None
    line_end: int | None
    symbol_name: str | None
    title: str
    description: str
    remediation: str
    evidence: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class AstAnalysisResult:
    """Result of deterministic Python AST quality & security scanning on a snapshot."""

    findings: tuple[AnalysisFindingDraft, ...]
    scanner_statuses: tuple[ScannerExecutionStatusSchema, ...]
    analyzed_files: tuple[str, ...]
    failed_files: tuple[str, ...]
    truncated: bool


@dataclass(frozen=True)
class FindingNormalizationResult:
    """Normalized, deduplicated, severity-prioritized findings and truncation counts."""

    findings: tuple[AnalysisFindingDraft, ...]
    total_observed_count: int
    retained_count: int
    deduplicated_count: int
    truncated: bool


@dataclass
class _ScopeEnv:
    aliases: dict[str, str] = field(default_factory=dict)
    direct_imports: dict[str, str] = field(default_factory=dict)
    shadowed: set[str] = field(default_factory=set)
    ambiguous: set[str] = field(default_factory=set)

    def copy(self) -> "_ScopeEnv":
        return _ScopeEnv(
            aliases=dict(self.aliases),
            direct_imports=dict(self.direct_imports),
            shadowed=set(self.shadowed),
            ambiguous=set(self.ambiguous),
        )


def canonical_rule_family(rule_id: str) -> str:
    """Return canonical deduplication rule family for an AST, Ruff, or ARCH rule ID."""
    return RULE_FAMILY_MAP.get(rule_id, rule_id.lower())


def _safe_end_line(node: ast.AST) -> tuple[int, int]:
    start = max(1, int(getattr(node, "lineno", 1)))
    end = max(start, int(getattr(node, "end_lineno", start) or start))
    return start, end


def _extract_target_names(target: ast.AST) -> set[str]:
    names: set[str] = set()
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            names.update(_extract_target_names(elt))
    elif isinstance(target, ast.Starred):
        names.update(_extract_target_names(target.value))
    return names


def _collect_local_scope_bindings(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    parent_scope: _ScopeEnv,
) -> _ScopeEnv:
    """Build a child lexical scope honoring parameters, local assignments, and local imports."""
    scope = parent_scope.copy()
    param_names = (
        [arg.arg for arg in fn_node.args.posonlyargs]
        + [arg.arg for arg in fn_node.args.args]
        + [arg.arg for arg in fn_node.args.kwonlyargs]
    )
    if fn_node.args.vararg is not None:
        param_names.append(fn_node.args.vararg.arg)
    if fn_node.args.kwarg is not None:
        param_names.append(fn_node.args.kwarg.arg)

    for pname in param_names:
        scope.shadowed.add(pname)
        scope.aliases.pop(pname, None)
        scope.direct_imports.pop(pname, None)

    globals_set: set[str] = set()
    assigned_names: set[str] = set()
    imported_locals: dict[str, tuple[str, str]] = {}

    def _walk_scope_stmts(stmts: Sequence[ast.stmt]) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                assigned_names.add(stmt.name)
                continue
            if isinstance(stmt, ast.Global):
                globals_set.update(stmt.names)
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    local_name = alias.asname or alias.name.split(".", 1)[0]
                    target = alias.name if alias.asname else alias.name.split(".", 1)[0]
                    imported_locals[local_name] = ("alias", target)
            elif isinstance(stmt, ast.ImportFrom) and stmt.module and stmt.level == 0:
                for alias in stmt.names:
                    if alias.name != "*":
                        local_name = alias.asname or alias.name
                        imported_locals[local_name] = ("direct", f"{stmt.module}.{alias.name}")
            elif isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    assigned_names.update(_extract_target_names(target))
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                assigned_names.update(_extract_target_names(stmt.target))
            elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                assigned_names.update(_extract_target_names(stmt.target))
                _walk_scope_stmts(stmt.body)
                _walk_scope_stmts(stmt.orelse)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    if item.optional_vars is not None:
                        assigned_names.update(_extract_target_names(item.optional_vars))
                _walk_scope_stmts(stmt.body)
            elif isinstance(stmt, ast.If):
                _walk_scope_stmts(stmt.body)
                _walk_scope_stmts(stmt.orelse)
            elif isinstance(stmt, ast.While):
                _walk_scope_stmts(stmt.body)
                _walk_scope_stmts(stmt.orelse)
            elif isinstance(stmt, ast.Try):
                _walk_scope_stmts(stmt.body)
                for handler in stmt.handlers:
                    if handler.name:
                        assigned_names.add(handler.name)
                    _walk_scope_stmts(handler.body)
                _walk_scope_stmts(stmt.orelse)
                _walk_scope_stmts(stmt.finalbody)
            elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    _walk_scope_stmts(case.body)

    _walk_scope_stmts(fn_node.body)

    for local_name, (kind, target) in imported_locals.items():
        scope.shadowed.discard(local_name)
        if kind == "alias":
            scope.aliases[local_name] = target
            scope.direct_imports.pop(local_name, None)
        else:
            scope.direct_imports[local_name] = target
            scope.aliases.pop(local_name, None)

    for name in assigned_names - globals_set:
        if name in imported_locals:
            scope.ambiguous.add(name)
        else:
            scope.shadowed.add(name)
            scope.aliases.pop(name, None)
            scope.direct_imports.pop(name, None)

    return scope


def _bind_stmt_in_module_scope(stmt: ast.stmt, scope: _ScopeEnv, *, conditional: bool) -> None:
    """Update module-level scope bindings sequentially as statements execute top-to-bottom."""
    if isinstance(stmt, ast.Import):
        for alias in stmt.names:
            local_name = alias.asname or alias.name.split(".", 1)[0]
            target = alias.name if alias.asname else alias.name.split(".", 1)[0]
            if conditional and local_name in scope.shadowed:
                scope.ambiguous.add(local_name)
            else:
                scope.shadowed.discard(local_name)
                scope.aliases[local_name] = target
                scope.direct_imports.pop(local_name, None)
    elif isinstance(stmt, ast.ImportFrom) and stmt.module and stmt.level == 0:
        for alias in stmt.names:
            if alias.name == "*":
                continue
            local_name = alias.asname or alias.name
            if conditional and local_name in scope.shadowed:
                scope.ambiguous.add(local_name)
            else:
                scope.shadowed.discard(local_name)
                scope.direct_imports[local_name] = f"{stmt.module}.{alias.name}"
                scope.aliases.pop(local_name, None)
    elif isinstance(stmt, ast.Assign):
        assigned: set[str] = set()
        for target in stmt.targets:
            assigned.update(_extract_target_names(target))
        for name in assigned:
            if conditional:
                scope.ambiguous.add(name)
            else:
                scope.shadowed.add(name)
                scope.aliases.pop(name, None)
                scope.direct_imports.pop(name, None)
    elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        for name in _extract_target_names(stmt.target):
            if conditional:
                scope.ambiguous.add(name)
            else:
                scope.shadowed.add(name)
                scope.aliases.pop(name, None)
                scope.direct_imports.pop(name, None)


def _resolve_dotted_target(func_node: ast.AST, scope: _ScopeEnv) -> tuple[str | None, bool]:
    """Resolve call target against lexical scope; return (target, is_ambiguous)."""
    if isinstance(func_node, ast.Name):
        name = func_node.id
        if name in scope.shadowed:
            return None, False
        is_ambig = name in scope.ambiguous
        if name in scope.direct_imports:
            return scope.direct_imports[name], is_ambig
        if name in {"eval", "exec"}:
            return f"builtins.{name}", is_ambig
        return None, False

    parts: list[str] = []
    cur: ast.AST = func_node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None, False

    root = cur.id
    if root in scope.shadowed:
        return None, False
    is_ambig = root in scope.ambiguous
    parts.reverse()
    if root in scope.aliases:
        return f"{scope.aliases[root]}.{'.'.join(parts)}", is_ambig
    if root in scope.direct_imports:
        return f"{scope.direct_imports[root]}.{'.'.join(parts)}", is_ambig
    return None, False


def _compute_cyclomatic_complexity(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """Calculate McCabe-style branch complexity without entering nested functions/classes."""
    complexity = 1

    def _visit(node: ast.AST) -> None:
        nonlocal complexity
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(
                child,
                (
                    ast.If,
                    ast.While,
                    ast.For,
                    ast.AsyncFor,
                    ast.ExceptHandler,
                    ast.With,
                    ast.AsyncWith,
                    ast.IfExp,
                ),
            ):
                complexity += 1
            elif isinstance(child, ast.BoolOp):
                complexity += max(0, len(child.values) - 1)
            elif isinstance(child, ast.comprehension):
                complexity += len(child.ifs)
            elif hasattr(ast, "Match") and isinstance(child, ast.Match):
                complexity += len(child.cases)
            _visit(child)

    _visit(fn_node)
    return complexity


def _compute_nesting_depth(stmts: Sequence[ast.stmt], current_depth: int = 0) -> int:
    """Measure deepest control-flow nesting within a single function scope."""
    max_depth = current_depth
    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, ast.If):
            branch_depth = current_depth + 1
            max_depth = max(max_depth, _compute_nesting_depth(stmt.body, branch_depth))
            # Treat `elif` chains as sibling branches at the same logical depth
            if len(stmt.orelse) == 1 and isinstance(stmt.orelse[0], ast.If):
                max_depth = max(max_depth, _compute_nesting_depth(stmt.orelse, current_depth))
            elif stmt.orelse:
                max_depth = max(max_depth, _compute_nesting_depth(stmt.orelse, branch_depth))
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
            inner = current_depth + 1
            max_depth = max(max_depth, _compute_nesting_depth(stmt.body, inner))
            if stmt.orelse:
                max_depth = max(max_depth, _compute_nesting_depth(stmt.orelse, inner))
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            inner = current_depth + 1
            max_depth = max(max_depth, _compute_nesting_depth(stmt.body, inner))
        elif isinstance(stmt, ast.Try):
            inner = current_depth + 1
            max_depth = max(max_depth, _compute_nesting_depth(stmt.body, inner))
            for handler in stmt.handlers:
                max_depth = max(max_depth, _compute_nesting_depth(handler.body, inner))
            if stmt.orelse:
                max_depth = max(max_depth, _compute_nesting_depth(stmt.orelse, inner))
            if stmt.finalbody:
                max_depth = max(max_depth, _compute_nesting_depth(stmt.finalbody, inner))
        elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
            inner = current_depth + 1
            for case in stmt.cases:
                max_depth = max(max_depth, _compute_nesting_depth(case.body, inner))
    return max_depth


def _count_explicit_parameters(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    is_method: bool,
) -> int:
    named = [arg.arg for arg in fn_node.args.posonlyargs] + [arg.arg for arg in fn_node.args.args]
    if is_method and named and named[0] in {"self", "cls"}:
        named = named[1:]
    return len(named) + len(fn_node.args.kwonlyargs)


def _is_mutable_default_expr(expr: ast.expr | None) -> bool:
    if expr is None:
        return False
    if isinstance(expr, (ast.List, ast.Dict, ast.Set)):
        return True
    if isinstance(expr, ast.Call):
        if isinstance(expr.func, ast.Name) and expr.func.id in _MUTABLE_CTOR_NAMES:
            return True
        if isinstance(expr.func, ast.Attribute) and expr.func.attr in _MUTABLE_CTOR_NAMES:
            return True
    return False


def _is_sensitive_identifier(name: str) -> bool:
    lower = name.lower()
    if lower in _SENSITIVE_IDENTIFIERS:
        return True
    return any(
        lower.endswith(suffix)
        for suffix in ("_password", "_passwd", "_secret", "_api_key", "_token", "_private_key")
    )


def _looks_like_secret_literal(value: object) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if len(stripped) < 4 or stripped.lower() in _IGNORED_PLACEHOLDER_LITERALS:
        return False
    if set(stripped) <= {"*", "x", "X", "."}:
        return False
    return True


def _is_dynamic_sql_expression(expr: ast.expr, *, dynamic_vars: set[str]) -> bool:
    """Detect conservative dynamic SQL string formatting without runtime taint tracking."""
    if isinstance(expr, ast.JoinedStr):
        text_parts = "".join(
            val.value
            for val in expr.values
            if isinstance(val, ast.Constant) and isinstance(val.value, str)
        )
        return bool(_SQL_KEYWORD_RE.search(text_parts))
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Add, ast.Mod)):
        if isinstance(expr.left, ast.Constant) and isinstance(expr.left.value, str):
            return bool(_SQL_KEYWORD_RE.search(expr.left.value))
        if isinstance(expr.right, ast.Constant) and isinstance(expr.right.value, str):
            return bool(_SQL_KEYWORD_RE.search(expr.right.value))
        return True
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == "format"
        and isinstance(expr.func.value, ast.Constant)
        and isinstance(expr.func.value.value, str)
    ):
        return bool(_SQL_KEYWORD_RE.search(expr.func.value.value))
    if isinstance(expr, ast.Name) and expr.id in dynamic_vars:
        return True
    return False


def _yaml_loader_is_safe(call_node: ast.Call, scope: _ScopeEnv) -> bool:
    for kw in call_node.keywords:
        if kw.arg == "Loader":
            resolved, _ = _resolve_dotted_target(kw.value, scope)
            if resolved in {"yaml.SafeLoader", "yaml.CSafeLoader"}:
                return True
            if isinstance(kw.value, ast.Attribute) and kw.value.attr in {
                "SafeLoader",
                "CSafeLoader",
            }:
                return True
            return False
    return False


def _kw_literal_bool(call_node: ast.Call, name: str) -> bool | None:
    for kw in call_node.keywords:
        if kw.arg == name and isinstance(kw.value, ast.Constant):
            if isinstance(kw.value.value, bool):
                return kw.value.value
    return None


def _analyze_single_file(snapshot: SnapshotFile) -> list[AnalysisFindingDraft]:
    tree = ast.parse(snapshot.content, filename=snapshot.file_path)
    total_nodes = sum(1 for _ in ast.walk(tree))
    if total_nodes > MAX_AST_NODES_PER_FILE:
        raise RecursionError("AST node count exceeds analysis_max AST node budget.")

    module_scope = _ScopeEnv()
    for top_stmt in tree.body:
        if isinstance(top_stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            module_scope.shadowed.add(top_stmt.name)
    findings: list[AnalysisFindingDraft] = []

    def _add(item: AnalysisFindingDraft) -> None:
        if len(findings) < MAX_RULE_FINDINGS_PER_FILE:
            findings.append(item)

    def _inspect_function(
        fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
        *,
        qual_name: str,
        is_method: bool,
        is_top_level: bool,
        scope: _ScopeEnv,
    ) -> None:
        fn_scope = _collect_local_scope_bindings(fn_node, parent_scope=scope)
        start_line, end_line = _safe_end_line(fn_node)
        fn_len = end_line - start_line + 1

        # Quality 1: Cyclomatic complexity
        complexity = _compute_cyclomatic_complexity(fn_node)
        if complexity >= QUAL_COMPLEXITY_LOW_THRESHOLD:
            sev = "medium" if complexity >= QUAL_COMPLEXITY_MEDIUM_THRESHOLD else "low"
            _add(
                AnalysisFindingDraft(
                    rule_id="QUAL_COMPLEXITY",
                    source="ast_quality",
                    category="quality",
                    severity=sev,
                    confidence="high",
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=end_line,
                    symbol_name=qual_name,
                    title=f"High cyclomatic complexity ({complexity}) in function",
                    description=(
                        f"Static AST branch count is {complexity} "
                        f"(threshold >= {QUAL_COMPLEXITY_LOW_THRESHOLD}). High branching "
                        "complexity can hinder readability and testability."
                    ),
                    remediation="Decompose conditional branches into smaller helper functions.",
                    evidence={
                        "redacted": False,
                        "context_tags": ["cyclomatic_complexity"],
                        "metadata": {
                            "complexity": complexity,
                            "threshold": QUAL_COMPLEXITY_LOW_THRESHOLD,
                        },
                    },
                )
            )

        # Quality 2: Function length
        if fn_len >= QUAL_FUNC_LENGTH_LOW_THRESHOLD:
            sev = "medium" if fn_len >= QUAL_FUNC_LENGTH_MEDIUM_THRESHOLD else "low"
            _add(
                AnalysisFindingDraft(
                    rule_id="QUAL_FUNC_LENGTH",
                    source="ast_quality",
                    category="quality",
                    severity=sev,
                    confidence="high",
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=end_line,
                    symbol_name=qual_name,
                    title=f"Long function definition ({fn_len} lines)",
                    description=(
                        f"Function spans {fn_len} source lines "
                        f"(threshold >= {QUAL_FUNC_LENGTH_LOW_THRESHOLD})."
                    ),
                    remediation="Extract cohesive sub-steps into well-named functions.",
                    evidence={
                        "redacted": False,
                        "context_tags": ["function_length"],
                        "metadata": {
                            "line_count": fn_len,
                            "threshold": QUAL_FUNC_LENGTH_LOW_THRESHOLD,
                        },
                    },
                )
            )

        # Quality 3: Nesting depth
        depth = _compute_nesting_depth(fn_node.body)
        if depth >= QUAL_NESTING_LOW_THRESHOLD:
            sev = "medium" if depth >= QUAL_NESTING_MEDIUM_THRESHOLD else "low"
            _add(
                AnalysisFindingDraft(
                    rule_id="QUAL_NESTING_DEPTH",
                    source="ast_quality",
                    category="quality",
                    severity=sev,
                    confidence="high",
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=end_line,
                    symbol_name=qual_name,
                    title=f"Deep control-flow nesting (depth {depth})",
                    description=(
                        f"Control-flow nesting depth reaches {depth} "
                        f"(threshold >= {QUAL_NESTING_LOW_THRESHOLD})."
                    ),
                    remediation="Use early returns or guard clauses to flatten nested blocks.",
                    evidence={
                        "redacted": False,
                        "context_tags": ["nesting_depth"],
                        "metadata": {
                            "nesting_depth": depth,
                            "threshold": QUAL_NESTING_LOW_THRESHOLD,
                        },
                    },
                )
            )

        # Quality 4: Parameter count
        param_count = _count_explicit_parameters(fn_node, is_method=is_method)
        if param_count >= QUAL_PARAM_COUNT_LOW_THRESHOLD:
            sev = "medium" if param_count >= QUAL_PARAM_COUNT_MEDIUM_THRESHOLD else "low"
            _add(
                AnalysisFindingDraft(
                    rule_id="QUAL_PARAM_COUNT",
                    source="ast_quality",
                    category="quality",
                    severity=sev,
                    confidence="high",
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=start_line,
                    symbol_name=qual_name,
                    title=f"Excessive function parameter count ({param_count})",
                    description=(
                        f"Signature defines {param_count} explicit parameters "
                        f"(threshold >= {QUAL_PARAM_COUNT_LOW_THRESHOLD})."
                    ),
                    remediation="Group related parameters into a typed dataclass or config object.",
                    evidence={
                        "redacted": False,
                        "context_tags": ["parameter_count"],
                        "metadata": {
                            "parameter_count": param_count,
                            "threshold": QUAL_PARAM_COUNT_LOW_THRESHOLD,
                        },
                    },
                )
            )

        # Quality 6: Mutable default arguments
        all_defaults: list[ast.expr | None] = list(fn_node.args.defaults) + list(
            fn_node.args.kw_defaults
        )
        if any(_is_mutable_default_expr(d) for d in all_defaults):
            _add(
                AnalysisFindingDraft(
                    rule_id="QUAL_MUTABLE_DEFAULT",
                    source="ast_quality",
                    category="quality",
                    severity="medium",
                    confidence="high",
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=start_line,
                    symbol_name=qual_name,
                    title="Mutable default argument in function signature",
                    description=(
                        "Default parameter uses a mutable container or constructor, which is "
                        "shared across calls in Python."
                    ),
                    remediation="Default to None and initialize a fresh object inside the body.",
                    evidence={
                        "redacted": False,
                        "context_tags": ["mutable_default_argument"],
                    },
                )
            )

        # Quality 7: Missing public function docstring
        if (
            is_top_level
            and not fn_node.name.startswith("_")
            and ast.get_docstring(fn_node, clean=True) is None
        ):
            _add(
                AnalysisFindingDraft(
                    rule_id="QUAL_MISSING_DOCSTRING",
                    source="ast_quality",
                    category="quality",
                    severity="info",
                    confidence="high",
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=start_line,
                    symbol_name=qual_name,
                    title="Public function missing docstring",
                    description="Public function has no leading docstring summarizing behavior.",
                    remediation="Add a concise docstring describing inputs, output, and behavior.",
                    evidence={
                        "redacted": False,
                        "context_tags": ["documentation", "style_advisory"],
                    },
                )
            )

        # Intra-function dynamic SQL construction tracking + body scan
        dynamic_sql_vars: set[str] = set()
        _scan_block_statements(
            fn_node.body,
            dynamic_sql_vars=dynamic_sql_vars,
            scope_name=qual_name,
            scope=fn_scope,
        )

    def _scan_block_statements(
        stmts: Sequence[ast.stmt],
        *,
        dynamic_sql_vars: set[str],
        scope_name: str | None,
        scope: _ScopeEnv,
        is_module_scope: bool = False,
        in_conditional: bool = False,
    ) -> None:
        work_scope = scope if is_module_scope and not in_conditional else scope.copy()
        for stmt in stmts:
            if isinstance(stmt, ast.Assign):
                if isinstance(stmt.value, ast.AST) and _is_dynamic_sql_expression(
                    stmt.value, dynamic_vars=dynamic_sql_vars
                ):
                    for target in stmt.targets:
                        if isinstance(target, ast.Name):
                            dynamic_sql_vars.add(target.id)
                _check_sensitive_assignment(stmt, scope_name=scope_name)
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                if _is_dynamic_sql_expression(stmt.value, dynamic_vars=dynamic_sql_vars):
                    if isinstance(stmt.target, ast.Name):
                        dynamic_sql_vars.add(stmt.target.id)
                _check_sensitive_ann_assignment(stmt, scope_name=scope_name)

            # Inspect expressions in this statement BEFORE any same-line reassignment takes effect,
            # skipping nested def/class blocks which are scanned under their own child scope.
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                _scan_expr_subtree(
                    stmt,
                    dynamic_sql_vars=dynamic_sql_vars,
                    scope_name=scope_name,
                    scope=work_scope,
                )

            if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign)):
                _bind_stmt_in_module_scope(stmt, work_scope, conditional=in_conditional)

            # Check broad exception handlers directly on Try
            if isinstance(stmt, ast.Try):
                for handler in stmt.handlers:
                    h_start, h_end = _safe_end_line(handler)
                    is_bare = handler.type is None
                    is_broad_pass = (
                        isinstance(handler.type, ast.Name)
                        and handler.type.id in {"Exception", "BaseException"}
                        and len(handler.body) == 1
                        and isinstance(handler.body[0], ast.Pass)
                    )
                    if is_bare or is_broad_pass:
                        _add(
                            AnalysisFindingDraft(
                                rule_id="QUAL_BROAD_EXCEPT",
                                source="ast_quality",
                                category="quality",
                                severity="low",
                                confidence="high",
                                file_path=snapshot.file_path,
                                line_start=h_start,
                                line_end=h_end,
                                symbol_name=scope_name,
                                title=(
                                    "Bare except clause catches all exceptions"
                                    if is_bare
                                    else "Silent broad exception swallowing with pass"
                                ),
                                description=(
                                    "Overly broad exception handler may obscure unexpected errors "
                                    "or mask system-exit signals."
                                ),
                                remediation=(
                                    "Catch specific exception subclasses and handle or log errors "
                                    "explicitly."
                                ),
                                evidence={
                                    "redacted": False,
                                    "context_tags": ["broad_exception_handler"],
                                },
                            )
                        )
                _scan_block_statements(
                    stmt.body,
                    dynamic_sql_vars=dynamic_sql_vars,
                    scope_name=scope_name,
                    scope=work_scope,
                    in_conditional=True,
                )
                for handler in stmt.handlers:
                    _scan_block_statements(
                        handler.body,
                        dynamic_sql_vars=dynamic_sql_vars,
                        scope_name=scope_name,
                        scope=work_scope,
                        in_conditional=True,
                    )
                _scan_block_statements(
                    stmt.orelse,
                    dynamic_sql_vars=dynamic_sql_vars,
                    scope_name=scope_name,
                    scope=work_scope,
                    in_conditional=True,
                )
                _scan_block_statements(
                    stmt.finalbody,
                    dynamic_sql_vars=dynamic_sql_vars,
                    scope_name=scope_name,
                    scope=work_scope,
                    in_conditional=True,
                )
            elif isinstance(stmt, ast.If):
                _scan_block_statements(
                    stmt.body,
                    dynamic_sql_vars=dynamic_sql_vars,
                    scope_name=scope_name,
                    scope=work_scope,
                    in_conditional=True,
                )
                _scan_block_statements(
                    stmt.orelse,
                    dynamic_sql_vars=dynamic_sql_vars,
                    scope_name=scope_name,
                    scope=work_scope,
                    in_conditional=True,
                )
            elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
                _scan_block_statements(
                    stmt.body,
                    dynamic_sql_vars=dynamic_sql_vars,
                    scope_name=scope_name,
                    scope=work_scope,
                    in_conditional=True,
                )
                if hasattr(stmt, "orelse") and stmt.orelse:
                    _scan_block_statements(
                        stmt.orelse,
                        dynamic_sql_vars=dynamic_sql_vars,
                        scope_name=scope_name,
                        scope=work_scope,
                        in_conditional=True,
                    )
            elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    _scan_block_statements(
                        case.body,
                        dynamic_sql_vars=dynamic_sql_vars,
                        scope_name=scope_name,
                        scope=work_scope,
                        in_conditional=True,
                    )
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                nested_qual = f"{scope_name}.{stmt.name}" if scope_name else stmt.name
                _inspect_function(
                    stmt,
                    qual_name=nested_qual,
                    is_method=False,
                    is_top_level=is_module_scope,
                    scope=work_scope,
                )
            elif isinstance(stmt, ast.ClassDef):
                cls_qual = f"{scope_name}.{stmt.name}" if scope_name else stmt.name
                _inspect_class(
                    stmt,
                    qual_name=cls_qual,
                    is_top_level=is_module_scope,
                    scope=work_scope,
                )

    def _check_sensitive_assignment(stmt: ast.Assign, *, scope_name: str | None) -> None:
        if not isinstance(stmt.value, ast.Constant) or not isinstance(stmt.value.value, str):
            return
        line_start, line_end = _safe_end_line(stmt)
        raw_val = stmt.value.value
        has_priv_key = bool(_PRIVATE_KEY_HEADER_RE.search(raw_val))
        for target in stmt.targets:
            target_name = target.id if isinstance(target, ast.Name) else (
                target.attr if isinstance(target, ast.Attribute) else None
            )
            if target_name and (
                (_is_sensitive_identifier(target_name) and _looks_like_secret_literal(raw_val))
                or has_priv_key
            ):
                _emit_secret_finding(
                    line_start=line_start,
                    line_end=line_end,
                    symbol_name=scope_name,
                    identifier_kind="assignment",
                )
                return

    def _check_sensitive_ann_assignment(stmt: ast.AnnAssign, *, scope_name: str | None) -> None:
        if not isinstance(stmt.value, ast.Constant) or not isinstance(stmt.value.value, str):
            return
        line_start, line_end = _safe_end_line(stmt)
        raw_val = stmt.value.value
        target_name = stmt.target.id if isinstance(stmt.target, ast.Name) else None
        if target_name and (
            (_is_sensitive_identifier(target_name) and _looks_like_secret_literal(raw_val))
            or bool(_PRIVATE_KEY_HEADER_RE.search(raw_val))
        ):
            _emit_secret_finding(
                line_start=line_start,
                line_end=line_end,
                symbol_name=scope_name,
                identifier_kind="annotated_assignment",
            )

    def _emit_secret_finding(
        *,
        line_start: int,
        line_end: int,
        symbol_name: str | None,
        identifier_kind: str,
    ) -> None:
        # Strict secret protection: fixed template only, never embed values or source text.
        _add(
            AnalysisFindingDraft(
                rule_id="SEC_HARDCODED_SECRET",
                source="ast_security",
                category="security",
                severity="medium",
                confidence="medium",
                file_path=snapshot.file_path,
                line_start=line_start,
                line_end=line_end,
                symbol_name=symbol_name,
                title="Potential hardcoded credential literal",
                description=(
                    "Potential security finding: string literal assigned to a sensitive "
                    "credential identifier or matching a private key header. Verify whether "
                    "it is a live secret or benign fixture."
                ),
                remediation=(
                    "Load secrets from environment variables or a dedicated secret manager "
                    "instead of embedding literals in source code."
                ),
                evidence={
                    "redacted": True,
                    "context_tags": ["credential_redacted", "potential_security_finding"],
                    "metadata": {"identifier_kind": identifier_kind},
                },
            )
        )

    def _scan_expr_subtree(
        root_stmt: ast.stmt,
        *,
        dynamic_sql_vars: set[str],
        scope_name: str | None,
        scope: _ScopeEnv,
    ) -> None:
        """Walk expressions in one statement without entering nested def/class/control blocks."""
        stack: list[ast.AST] = list(ast.iter_child_nodes(root_stmt))
        while stack:
            node = stack.pop()
            if isinstance(
                node,
                (
                    ast.FunctionDef,
                    ast.AsyncFunctionDef,
                    ast.ClassDef,
                    ast.If,
                    ast.For,
                    ast.AsyncFor,
                    ast.While,
                    ast.With,
                    ast.AsyncWith,
                    ast.Try,
                ),
            ):
                continue
            if hasattr(ast, "Match") and isinstance(node, ast.Match):
                continue
            if isinstance(node, ast.Call):
                _inspect_call(
                    node,
                    dynamic_sql_vars=dynamic_sql_vars,
                    scope_name=scope_name,
                    scope=scope,
                )
            stack.extend(ast.iter_child_nodes(node))

    def _inspect_call(
        call_node: ast.Call,
        *,
        dynamic_sql_vars: set[str],
        scope_name: str | None,
        scope: _ScopeEnv,
    ) -> None:
        start_line, end_line = _safe_end_line(call_node)
        resolved, is_ambiguous = _resolve_dotted_target(call_node.func, scope)

        def _conf(base: str) -> str:
            return "low" if is_ambiguous else base

        def _meta(extra: dict[str, object]) -> dict[str, object]:
            if is_ambiguous:
                return {**extra, "resolution_ambiguous": True}
            return extra

        # Keyword secret literals in calls (e.g., connect(password="..."))
        for kw in call_node.keywords:
            if (
                kw.arg
                and _is_sensitive_identifier(kw.arg)
                and isinstance(kw.value, ast.Constant)
                and _looks_like_secret_literal(kw.value.value)
            ):
                _emit_secret_finding(
                    line_start=start_line,
                    line_end=end_line,
                    symbol_name=scope_name,
                    identifier_kind="keyword_argument",
                )
                break

        # Security 1: eval / exec
        if resolved in {"builtins.eval", "builtins.exec"}:
            is_literal = bool(
                call_node.args
                and isinstance(call_node.args[0], ast.Constant)
                and isinstance(call_node.args[0].value, str)
            )
            _add(
                AnalysisFindingDraft(
                    rule_id="SEC_EVAL_EXEC",
                    source="ast_security",
                    category="security",
                    severity="medium" if is_literal else "high",
                    confidence=_conf("medium" if is_literal else "high"),
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=end_line,
                    symbol_name=scope_name,
                    title=f"Potential unsafe dynamic execution via {resolved}",
                    description=(
                        f"Potential security finding: {resolved}() evaluates Python code at "
                        f"runtime ({'constant literal' if is_literal else 'dynamic expression'})."
                    ),
                    remediation=(
                        "Avoid eval/exec; use ast.literal_eval() for literals or explicit parsing."
                    ),
                    evidence={
                        "redacted": False,
                        "context_tags": ["dynamic_code_exec", "potential_security_finding"],
                        "metadata": _meta({"target": resolved, "literal_argument": is_literal}),
                    },
                )
            )
            return

        # Security 2: unsafe pickle/marshal/shelve deserialization
        if resolved in _PICKLE_TARGETS:
            _add(
                AnalysisFindingDraft(
                    rule_id="SEC_UNSAFE_PICKLE",
                    source="ast_security",
                    category="security",
                    severity="high",
                    confidence=_conf("high"),
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=end_line,
                    symbol_name=scope_name,
                    title=f"Potential unsafe deserialization via {resolved}",
                    description=(
                        f"Potential security finding: {resolved}() can execute arbitrary objects "
                        "when given untrusted input."
                    ),
                    remediation="Use safe serialization formats such as JSON for untrusted data.",
                    evidence={
                        "redacted": False,
                        "context_tags": ["unsafe_deserialization", "potential_security_finding"],
                        "metadata": _meta({"target": resolved}),
                    },
                )
            )
            return

        # Security 3: subprocess shell=True or getoutput
        if resolved in _SUBPROCESS_SHELL_TARGETS:
            always_shell = resolved in {"subprocess.getoutput", "subprocess.getstatusoutput"}
            shell_true = _kw_literal_bool(call_node, "shell") is True
            if always_shell or shell_true:
                is_literal_cmd = bool(
                    call_node.args
                    and isinstance(call_node.args[0], ast.Constant)
                    and isinstance(call_node.args[0].value, str)
                )
                _add(
                    AnalysisFindingDraft(
                        rule_id="SEC_SUBPROCESS_SHELL",
                        source="ast_security",
                        category="security",
                        severity="medium" if is_literal_cmd else "high",
                        confidence=_conf("high"),
                        file_path=snapshot.file_path,
                        line_start=start_line,
                        line_end=end_line,
                        symbol_name=scope_name,
                        title="Potential OS command injection with shell=True",
                        description=(
                            f"Potential security finding: {resolved}() invoked with shell "
                            "execution enabled."
                        ),
                        remediation="Pass an explicit argument sequence with shell=False.",
                        evidence={
                            "redacted": False,
                            "context_tags": ["subprocess_shell", "potential_security_finding"],
                            "metadata": _meta(
                                {
                                    "target": resolved,
                                    "literal_command": is_literal_cmd,
                                }
                            ),
                        },
                    )
                )
            return

        # Security 6: TLS verification disabled
        if resolved == "ssl._create_unverified_context" or (
            resolved is not None
            and resolved.split(".", 1)[0] in _HTTP_CLIENT_MODULES
            and _kw_literal_bool(call_node, "verify") is False
        ):
            _add(
                AnalysisFindingDraft(
                    rule_id="SEC_TLS_VERIFY_DISABLED",
                    source="ast_security",
                    category="security",
                    severity="medium",
                    confidence=_conf("high"),
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=end_line,
                    symbol_name=scope_name,
                    title="TLS certificate verification disabled",
                    description=(
                        f"Potential security finding: {resolved} disables TLS certificate "
                        "verification, exposing connections to MitM tampering."
                    ),
                    remediation="Enable TLS verification (verify=True / default SSL context).",
                    evidence={
                        "redacted": False,
                        "context_tags": [
                            "tls_verification_disabled",
                            "potential_security_finding",
                        ],
                        "metadata": _meta({"target": resolved}),
                    },
                )
            )
            return

        # Security 7: Weak cryptography
        is_hashlib_new_weak = (
            resolved == "hashlib.new"
            and bool(call_node.args)
            and isinstance(call_node.args[0], ast.Constant)
            and isinstance(call_node.args[0].value, str)
            and call_node.args[0].value.lower() in {"md5", "sha1"}
        )
        if resolved in _WEAK_HASH_TARGETS or is_hashlib_new_weak:
            used_for_sec = _kw_literal_bool(call_node, "usedforsecurity")
            if used_for_sec is False:
                return
            _add(
                AnalysisFindingDraft(
                    rule_id="SEC_WEAK_CRYPTO",
                    source="ast_security",
                    category="security",
                    severity="medium",
                    confidence=_conf("medium"),
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=end_line,
                    symbol_name=scope_name,
                    title="Weak cryptographic hash algorithm in sensitive context",
                    description=(
                        f"Potential security finding: {resolved} uses MD5/SHA-1 without "
                        "usedforsecurity=False."
                    ),
                    remediation=(
                        "Use SHA-256/BLAKE2b for integrity, Argon2/scrypt/PBKDF2 for passwords, "
                        "or pass usedforsecurity=False for non-security checksums."
                    ),
                    evidence={
                        "redacted": False,
                        "context_tags": ["weak_cryptography", "potential_security_finding"],
                        "metadata": _meta({"target": resolved}),
                    },
                )
            )
            return

        # Security 8: Unsafe YAML loading
        if resolved in {"yaml.load", "yaml.load_all", "yaml.unsafe_load", "yaml.unsafe_load_all"}:
            if "unsafe" in resolved or not _yaml_loader_is_safe(call_node, scope):
                _add(
                    AnalysisFindingDraft(
                        rule_id="SEC_UNSAFE_YAML",
                        source="ast_security",
                        category="security",
                        severity="high",
                        confidence=_conf("high"),
                        file_path=snapshot.file_path,
                        line_start=start_line,
                        line_end=end_line,
                        symbol_name=scope_name,
                        title="Potential unsafe YAML deserialization",
                        description=(
                            f"Potential security finding: {resolved}() without SafeLoader can "
                            "instantiate arbitrary objects."
                        ),
                        remediation=(
                            "Use yaml.safe_load() or explicitly pass Loader=yaml.SafeLoader."
                        ),
                        evidence={
                            "redacted": False,
                            "context_tags": ["unsafe_yaml_load", "potential_security_finding"],
                            "metadata": _meta({"target": resolved}),
                        },
                    )
                )
            return

        # Security 4: Potential SQL string construction in .execute() / .executemany()
        is_sql_exec = (
            isinstance(call_node.func, ast.Attribute)
            and call_node.func.attr in {"execute", "executemany", "executescript"}
        ) or resolved == "sqlalchemy.text"
        if is_sql_exec and call_node.args:
            sql_expr = call_node.args[0]
            if _is_dynamic_sql_expression(sql_expr, dynamic_vars=dynamic_sql_vars):
                _add(
                    AnalysisFindingDraft(
                        rule_id="SEC_SQL_INJECTION",
                        source="ast_security",
                        category="security",
                        severity="high",
                        confidence="medium",
                        file_path=snapshot.file_path,
                        line_start=start_line,
                        line_end=end_line,
                        symbol_name=scope_name,
                        title="Potential dynamic SQL string construction",
                        description=(
                            "Potential security finding: dynamically formatted SQL string passed "
                            "to a database execution method (static heuristic without full taint "
                            "tracking)."
                        ),
                        remediation="Use parameterized bound queries instead of string formatting.",
                        evidence={
                            "redacted": False,
                            "context_tags": [
                                "sql_string_construction",
                                "potential_security_finding",
                            ],
                        },
                    )
                )

    def _inspect_class(
        cls_node: ast.ClassDef,
        *,
        qual_name: str,
        is_top_level: bool,
        scope: _ScopeEnv,
    ) -> None:
        cls_scope = scope.copy()
        for item in cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                cls_scope.shadowed.add(item.name)
        start_line, _ = _safe_end_line(cls_node)
        if (
            is_top_level
            and not cls_node.name.startswith("_")
            and ast.get_docstring(cls_node, clean=True) is None
        ):
            _add(
                AnalysisFindingDraft(
                    rule_id="QUAL_MISSING_DOCSTRING",
                    source="ast_quality",
                    category="quality",
                    severity="info",
                    confidence="high",
                    file_path=snapshot.file_path,
                    line_start=start_line,
                    line_end=start_line,
                    symbol_name=qual_name,
                    title="Public class missing docstring",
                    description="Public class has no leading docstring summarizing its role.",
                    remediation="Add a concise class docstring.",
                    evidence={
                        "redacted": False,
                        "context_tags": ["documentation", "style_advisory"],
                    },
                )
            )
        for item in cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _inspect_function(
                    item,
                    qual_name=f"{qual_name}.{item.name}",
                    is_method=True,
                    is_top_level=False,
                    scope=cls_scope,
                )
            elif isinstance(item, ast.ClassDef):
                _inspect_class(
                    item,
                    qual_name=f"{qual_name}.{item.name}",
                    is_top_level=False,
                    scope=cls_scope,
                )

    top_dynamic_sql_vars: set[str] = set()
    _scan_block_statements(
        tree.body,
        dynamic_sql_vars=top_dynamic_sql_vars,
        scope_name=None,
        scope=module_scope,
        is_module_scope=True,
    )
    return findings


def analyze_snapshot_ast(
    snapshot: SourceSnapshot,
    *,
    settings: Settings,
) -> AstAnalysisResult:
    """Run deterministic Python AST quality & security analysis on a verified SourceSnapshot."""
    all_findings: list[AnalysisFindingDraft] = []
    analyzed_files: list[str] = []
    failed_files: list[str] = []
    total_qual = 0
    total_sec = 0

    for sf in snapshot.files:
        try:
            file_findings = _analyze_single_file(sf)
        except (SyntaxError, RecursionError, MemoryError, ValueError):
            failed_files.append(sf.file_path)
            continue

        analyzed_files.append(sf.file_path)
        for item in file_findings:
            if item.category == "quality":
                total_qual += 1
            else:
                total_sec += 1
        all_findings.extend(file_findings)

    qual_status = "completed"
    sec_status = "completed"
    if not snapshot.files:
        qual_status = "skipped"
        sec_status = "skipped"
    elif failed_files:
        qual_status = "partial"
        sec_status = "partial"

    norm = normalize_and_limit_findings(all_findings, max_findings=settings.analysis_max_findings)

    statuses = (
        ScannerExecutionStatusSchema(
            scanner="ast_quality",
            status=qual_status,
            version="1.0.0",
            files_scanned=len(analyzed_files),
            findings_count=total_qual,
            truncated=norm.truncated,
            detail=(
                f"{len(failed_files)} file(s) failed AST parsing."
                if failed_files
                else None
            ),
        ),
        ScannerExecutionStatusSchema(
            scanner="ast_security",
            status=sec_status,
            version="1.0.0",
            files_scanned=len(analyzed_files),
            findings_count=total_sec,
            truncated=norm.truncated,
            detail=(
                f"{len(failed_files)} file(s) failed AST parsing."
                if failed_files
                else None
            ),
        ),
    )

    return AstAnalysisResult(
        findings=norm.findings,
        scanner_statuses=statuses,
        analyzed_files=tuple(analyzed_files),
        failed_files=tuple(failed_files),
        truncated=norm.truncated,
    )


def normalize_and_limit_findings(
    findings: Iterable[AnalysisFindingDraft],
    *,
    max_findings: int,
) -> FindingNormalizationResult:
    """Deterministically deduplicate by rule family + location and prioritize higher severities."""
    raw_list = list(findings)
    grouped: dict[tuple[str, str], list[AnalysisFindingDraft]] = {}
    for item in raw_list:
        if item.file_path is not None and ("\\" in item.file_path or ".." in item.file_path):
            raise RepositorySecurityError("Finding contains invalid repository-relative file path.")
        family = canonical_rule_family(item.rule_id)
        grouped.setdefault((family, item.file_path or ""), []).append(item)

    deduped: list[AnalysisFindingDraft] = []
    merged_count = 0

    for (_family, _path), bucket in sorted(grouped.items()):
        # Sort consistently before clustering adjacent/identical line locations
        bucket.sort(
            key=lambda f: (
                f.line_start or 0,
                SEVERITY_RANK.get(f.severity, 9),
                SOURCE_PRIORITY.get(f.source, 9),
                f.rule_id,
            )
        )
        clusters: list[list[AnalysisFindingDraft]] = []
        for item in bucket:
            placed = False
            for cluster in clusters:
                rep = cluster[0]
                if item.line_start is None and rep.line_start is None:
                    cluster.append(item)
                    placed = True
                    break
                if item.line_start is not None and rep.line_start is not None:
                    rep_end = rep.line_end or rep.line_start
                    item_end = item.line_end or item.line_start
                    same_exact_span = (
                        item.line_start == rep.line_start and item_end == rep_end
                    )
                    cross_scanner_overlap = item.source != rep.source and (
                        abs(item.line_start - rep.line_start) <= 1
                        or (item.line_start <= rep_end and item_end >= rep.line_start)
                    )
                    if same_exact_span or cross_scanner_overlap:
                        cluster.append(item)
                        placed = True
                        break
            if not placed:
                clusters.append([item])

        for cluster in clusters:
            merged_count += max(0, len(cluster) - 1)
            winner = min(
                cluster,
                key=lambda f: (
                    SEVERITY_RANK.get(f.severity, 9),
                    CONFIDENCE_RANK.get(f.confidence, 9),
                    SOURCE_PRIORITY.get(f.source, 9),
                    f.rule_id,
                ),
            )
            scanners = sorted({f.source for f in cluster})
            rule_ids = sorted({f.rule_id for f in cluster})
            evidence = dict(winner.evidence)
            meta = dict(evidence.get("metadata") or {}) if isinstance(
                evidence.get("metadata"), dict
            ) else {}
            meta["scanners"] = ",".join(scanners)
            if len(rule_ids) > 1:
                meta["merged_rule_ids"] = ",".join(rule_ids)
            evidence["metadata"] = meta
            deduped.append(
                AnalysisFindingDraft(
                    rule_id=winner.rule_id,
                    source=winner.source,
                    category=winner.category,
                    severity=winner.severity,
                    confidence=winner.confidence,
                    file_path=winner.file_path,
                    line_start=winner.line_start,
                    line_end=winner.line_end,
                    symbol_name=winner.symbol_name,
                    title=winner.title,
                    description=winner.description,
                    remediation=winner.remediation,
                    evidence=evidence,
                )
            )

    deduped.sort(
        key=lambda f: (
            SEVERITY_RANK.get(f.severity, 9),
            CONFIDENCE_RANK.get(f.confidence, 9),
            f.category,
            f.file_path or "",
            f.line_start or 0,
            f.rule_id,
        )
    )
    retained = tuple(deduped[:max_findings])
    return FindingNormalizationResult(
        findings=retained,
        total_observed_count=len(deduped),
        retained_count=len(retained),
        deduplicated_count=merged_count,
        truncated=len(deduped) > max_findings,
    )


def reconcile_analysis_coverage(
    *,
    snapshot: SourceSnapshot,
    ast_result: AstAnalysisResult,
    scanner_statuses: Sequence[ScannerExecutionStatusSchema],
    findings_truncated: bool = False,
) -> AnalysisCoverageSchema:
    """Reconcile full repository file inventory and multi-scanner status honestly."""
    ast_failed_count = len(ast_result.failed_files)
    fully_analyzed = 0
    partially_analyzed = 0

    ruff_status = next((s for s in scanner_statuses if s.scanner == "ruff"), None)
    ruff_complete = ruff_status is not None and ruff_status.status == "completed"

    if ruff_complete:
        fully_analyzed = len(ast_result.analyzed_files)
    else:
        partially_analyzed = len(ast_result.analyzed_files)

    total_files = snapshot.total_repo_files
    covered = fully_analyzed + partially_analyzed
    ratio = (covered / total_files) if total_files > 0 else None

    failed_total = snapshot.failed_files_count + ast_failed_count
    truncation_reasons = list(snapshot.truncation_reasons)
    if findings_truncated or ast_result.truncated:
        truncation_reasons.append("Retained findings capped at analysis_max_findings.")
    if ruff_status is not None and ruff_status.truncated:
        truncation_reasons.append("Ruff diagnostic execution/output was truncated or capped.")

    any_incomplete_scanner = any(
        s.status in {"partial", "disabled", "unavailable", "failed"}
        for s in scanner_statuses
    )
    is_complete = (
        total_files > 0
        and fully_analyzed == total_files
        and partially_analyzed == 0
        and snapshot.unsupported_files_count == 0
        and snapshot.skipped_files_count == 0
        and failed_total == 0
        and not any_incomplete_scanner
        and not truncation_reasons
    )

    return AnalysisCoverageSchema(
        total_repo_files=total_files,
        fully_analyzed_files=fully_analyzed,
        partially_analyzed_files=partially_analyzed,
        unsupported_language_files=snapshot.unsupported_files_count,
        skipped_files=snapshot.skipped_files_count,
        failed_files=failed_total,
        coverage_ratio=round(ratio, 4) if ratio is not None else None,
        is_complete_coverage=is_complete,
        scanner_statuses=list(scanner_statuses),
        truncated=bool(truncation_reasons),
        truncation_reasons=truncation_reasons[:20],
    )
