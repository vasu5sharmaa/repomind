"""Static Python AST parser extracting symbols, signatures, docstrings, and imports."""

import ast
import os
import stat
from pathlib import Path

from app.analyzers.base import (
    FileParseResult,
    ImportedName,
    ParsedImport,
    ParsedSymbol,
    SymbolArgument,
)
from app.core.exceptions import RepositorySecurityError

_MAX_UNPARSE_CHARS = 500


def _safe_unparse(node: ast.AST | None) -> str | None:
    """Safely convert an AST node back to source text with recursion/length guards."""
    if node is None:
        return None
    try:
        rendered = ast.unparse(node)
    except (RecursionError, ValueError, TypeError):
        return "<unparseable>"
    if len(rendered) > _MAX_UNPARSE_CHARS:
        return f"{rendered[: _MAX_UNPARSE_CHARS - 3]}..."
    return rendered


def _read_source_safely(file_path: Path, max_file_bytes: int) -> str:
    """Read a regular UTF-8 Python file safely without following symlinks."""
    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(file_path, open_flags)
    except OSError as exc:
        raise RepositorySecurityError(
            f"Unable to open file safely without following symlinks: '{file_path.name}'."
        ) from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RepositorySecurityError(
                f"Non-regular file rejected during parsing: '{file_path.name}'."
            )
        if st.st_size > max_file_bytes:
            raise ValueError(
                f"File exceeds maximum parse size of {max_file_bytes} bytes."
            )
    except Exception:
        os.close(fd)
        raise

    with os.fdopen(fd, "rb") as handle:
        raw_bytes = handle.read(max_file_bytes + 1)

    if len(raw_bytes) > max_file_bytes:
        raise ValueError(f"File exceeds maximum parse size of {max_file_bytes} bytes.")
    if b"\x00" in raw_bytes:
        raise UnicodeDecodeError("utf-8", raw_bytes, 0, 1, "null byte found in file")

    return raw_bytes.decode("utf-8-sig", errors="strict")


def _extract_arguments(args: ast.arguments) -> list[SymbolArgument]:
    """Extract structured argument metadata from a Python function signature."""
    extracted: list[SymbolArgument] = []

    positional = list(args.posonlyargs) + list(args.args)
    posonly_count = len(args.posonlyargs)
    default_offset = len(positional) - len(args.defaults)

    for idx, arg in enumerate(positional):
        kind = "positional_only" if idx < posonly_count else "positional_or_keyword"
        extracted.append(
            SymbolArgument(
                name=arg.arg,
                kind=kind,
                annotation=_safe_unparse(arg.annotation),
                has_default=idx >= default_offset,
            )
        )

    if args.vararg is not None:
        extracted.append(
            SymbolArgument(
                name=args.vararg.arg,
                kind="var_positional",
                annotation=_safe_unparse(args.vararg.annotation),
                has_default=False,
            )
        )

    for kw_arg, kw_default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        extracted.append(
            SymbolArgument(
                name=kw_arg.arg,
                kind="keyword_only",
                annotation=_safe_unparse(kw_arg.annotation),
                has_default=kw_default is not None,
            )
        )

    if args.kwarg is not None:
        extracted.append(
            SymbolArgument(
                name=args.kwarg.arg,
                kind="var_keyword",
                annotation=_safe_unparse(args.kwarg.annotation),
                has_default=False,
            )
        )

    return extracted


def _extract_target_names(target: ast.AST) -> list[str]:
    """Collect variable names from module-level assignment targets."""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        names: list[str] = []
        for element in target.elts:
            names.extend(_extract_target_names(element))
        return names
    if isinstance(target, ast.Starred):
        return _extract_target_names(target.value)
    return []


def _node_line_range(node: ast.AST, decorators: list[ast.expr] | None = None) -> tuple[int, int]:
    """Compute inclusive 1-based start and end line numbers for an AST node."""
    start_line = getattr(node, "lineno", 1)
    if decorators:
        dec_lines = [getattr(dec, "lineno", start_line) for dec in decorators]
        start_line = min([start_line, *dec_lines])
    end_line = getattr(node, "end_lineno", None) or start_line
    return int(start_line), int(max(start_line, end_line))


class PythonAstParser:
    """Zero-execution Python source parser backed by Python's stdlib ast module."""

    language: str = "Python"

    def parse_file(
        self,
        file_path: Path,
        rel_path: str,
        *,
        max_file_bytes: int,
    ) -> FileParseResult:
        """Parse a Python source file into symbols and import statements."""
        try:
            source = _read_source_safely(file_path, max_file_bytes)
        except UnicodeDecodeError as exc:
            return FileParseResult(
                file_path=rel_path,
                language=self.language,
                parse_status="encoding_error",
                error_message=f"File is not valid UTF-8 text: {exc.reason}",
            )
        except ValueError as exc:
            return FileParseResult(
                file_path=rel_path,
                language=self.language,
                parse_status="skipped",
                error_message=str(exc),
            )

        try:
            tree = ast.parse(source, filename=rel_path, type_comments=False)
        except SyntaxError as exc:
            line_info = f" at line {exc.lineno}" if exc.lineno else ""
            return FileParseResult(
                file_path=rel_path,
                language=self.language,
                parse_status="syntax_error",
                error_message=f"SyntaxError{line_info}: {exc.msg}",
            )
        except (RecursionError, ValueError, MemoryError) as exc:
            return FileParseResult(
                file_path=rel_path,
                language=self.language,
                parse_status="parse_error",
                error_message=f"AST parse aborted safely: {type(exc).__name__}",
            )

        symbols: list[ParsedSymbol] = []
        imports: list[ParsedImport] = []

        try:
            self._visit_body(
                tree.body,
                rel_path=rel_path,
                parent_qualified=None,
                in_class=False,
                is_module_scope=True,
                symbols=symbols,
                imports=imports,
            )
        except RecursionError:
            return FileParseResult(
                file_path=rel_path,
                language=self.language,
                parse_status="parse_error",
                error_message="AST traversal aborted safely: maximum nesting depth exceeded.",
            )

        return FileParseResult(
            file_path=rel_path,
            language=self.language,
            parse_status="parsed",
            symbols=symbols,
            imports=imports,
        )

    def _visit_body(
        self,
        statements: list[ast.stmt],
        *,
        rel_path: str,
        parent_qualified: str | None,
        in_class: bool,
        is_module_scope: bool,
        symbols: list[ParsedSymbol],
        imports: list[ParsedImport],
    ) -> None:
        """Recursively collect module-level definitions, classes, functions, and imports."""
        for stmt in statements:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                is_async = isinstance(stmt, ast.AsyncFunctionDef)
                if in_class:
                    kind = "async_method" if is_async else "method"
                else:
                    kind = "async_function" if is_async else "function"

                qualified = f"{parent_qualified}.{stmt.name}" if parent_qualified else stmt.name
                start_line, end_line = _node_line_range(stmt, stmt.decorator_list)
                decorators = [
                    rendered
                    for dec in stmt.decorator_list
                    if (rendered := _safe_unparse(dec)) is not None
                ]
                symbols.append(
                    ParsedSymbol(
                        file_path=rel_path,
                        kind=kind,
                        name=stmt.name,
                        qualified_name=qualified,
                        parent_symbol=parent_qualified,
                        start_line=start_line,
                        end_line=end_line,
                        arguments=_extract_arguments(stmt.args),
                        decorators=decorators,
                        return_annotation=_safe_unparse(stmt.returns),
                        docstring=ast.get_docstring(stmt, clean=True),
                        is_async=is_async,
                    )
                )
                self._visit_body(
                    stmt.body,
                    rel_path=rel_path,
                    parent_qualified=qualified,
                    in_class=False,
                    is_module_scope=False,
                    symbols=symbols,
                    imports=imports,
                )

            elif isinstance(stmt, ast.ClassDef):
                qualified = f"{parent_qualified}.{stmt.name}" if parent_qualified else stmt.name
                start_line, end_line = _node_line_range(stmt, stmt.decorator_list)
                decorators = [
                    rendered
                    for dec in stmt.decorator_list
                    if (rendered := _safe_unparse(dec)) is not None
                ]
                base_names = [
                    rendered
                    for base in stmt.bases
                    if (rendered := _safe_unparse(base)) is not None
                ]
                class_args = [
                    SymbolArgument(name=base, kind="base_class")
                    for base in base_names
                ]
                symbols.append(
                    ParsedSymbol(
                        file_path=rel_path,
                        kind="class",
                        name=stmt.name,
                        qualified_name=qualified,
                        parent_symbol=parent_qualified,
                        start_line=start_line,
                        end_line=end_line,
                        arguments=class_args,
                        decorators=decorators,
                        return_annotation=None,
                        docstring=ast.get_docstring(stmt, clean=True),
                        is_async=False,
                    )
                )
                self._visit_body(
                    stmt.body,
                    rel_path=rel_path,
                    parent_qualified=qualified,
                    in_class=True,
                    is_module_scope=False,
                    symbols=symbols,
                    imports=imports,
                )

            elif is_module_scope and isinstance(stmt, ast.Assign):
                start_line, end_line = _node_line_range(stmt)
                for target in stmt.targets:
                    for var_name in _extract_target_names(target):
                        symbols.append(
                            ParsedSymbol(
                                file_path=rel_path,
                                kind="module_variable",
                                name=var_name,
                                qualified_name=var_name,
                                parent_symbol=None,
                                start_line=start_line,
                                end_line=end_line,
                            )
                        )

            elif is_module_scope and isinstance(stmt, ast.AnnAssign):
                start_line, end_line = _node_line_range(stmt)
                for var_name in _extract_target_names(stmt.target):
                    symbols.append(
                        ParsedSymbol(
                            file_path=rel_path,
                            kind="module_variable",
                            name=var_name,
                            qualified_name=var_name,
                            parent_symbol=None,
                            start_line=start_line,
                            end_line=end_line,
                            return_annotation=_safe_unparse(stmt.annotation),
                        )
                    )

            elif isinstance(stmt, ast.Import):
                start_line, end_line = _node_line_range(stmt)
                for alias in stmt.names:
                    imports.append(
                        ParsedImport(
                            file_path=rel_path,
                            module=alias.name,
                            names=[ImportedName(name=alias.name, alias=alias.asname)],
                            is_from_import=False,
                            relative_level=0,
                            start_line=start_line,
                            end_line=end_line,
                        )
                    )

            elif isinstance(stmt, ast.ImportFrom):
                start_line, end_line = _node_line_range(stmt)
                imports.append(
                    ParsedImport(
                        file_path=rel_path,
                        module=stmt.module,
                        names=[
                            ImportedName(name=alias.name, alias=alias.asname)
                            for alias in stmt.names
                        ],
                        is_from_import=True,
                        relative_level=stmt.level,
                        start_line=start_line,
                        end_line=end_line,
                    )
                )

            else:
                # Recurse into control-flow blocks (if/try/with/for/while/match) for imports
                self._visit_nested_blocks(
                    stmt,
                    rel_path=rel_path,
                    parent_qualified=parent_qualified,
                    in_class=in_class,
                    is_module_scope=is_module_scope,
                    symbols=symbols,
                    imports=imports,
                )

    def _visit_nested_blocks(
        self,
        stmt: ast.stmt,
        *,
        rel_path: str,
        parent_qualified: str | None,
        in_class: bool,
        is_module_scope: bool,
        symbols: list[ParsedSymbol],
        imports: list[ParsedImport],
    ) -> None:
        """Inspect compound statement sub-blocks (if/try/with/match) for nested defs/imports."""
        for attr in ("body", "orelse", "finalbody"):
            child_stmts = getattr(stmt, attr, None)
            if isinstance(child_stmts, list) and child_stmts:
                self._visit_body(
                    child_stmts,
                    rel_path=rel_path,
                    parent_qualified=parent_qualified,
                    in_class=in_class,
                    is_module_scope=is_module_scope,
                    symbols=symbols,
                    imports=imports,
                )

        handlers = getattr(stmt, "handlers", None)
        if isinstance(handlers, list):
            for handler in handlers:
                if isinstance(handler, ast.ExceptHandler) and handler.body:
                    self._visit_body(
                        handler.body,
                        rel_path=rel_path,
                        parent_qualified=parent_qualified,
                        in_class=in_class,
                        is_module_scope=is_module_scope,
                        symbols=symbols,
                        imports=imports,
                    )

        cases = getattr(stmt, "cases", None)
        if isinstance(cases, list):
            for case in cases:
                case_body = getattr(case, "body", None)
                if isinstance(case_body, list) and case_body:
                    self._visit_body(
                        case_body,
                        rel_path=rel_path,
                        parent_qualified=parent_qualified,
                        in_class=in_class,
                        is_module_scope=is_module_scope,
                        symbols=symbols,
                        imports=imports,
                    )
