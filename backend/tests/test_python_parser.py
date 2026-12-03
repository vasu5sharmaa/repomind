"""Unit tests for the zero-execution Python AST parser."""

from pathlib import Path

from app.analyzers.python_parser import PythonAstParser


def test_python_parser_extracts_symbols_lines_signatures_and_imports(tmp_path: Path) -> None:
    """Extracts functions, async functions, classes, methods, module vars, and imports."""
    sample = tmp_path / "sample.py"
    source = (
        'import os\n'
        'from pathlib import Path as P\n'
        'from .helpers import build_item\n'
        '\n'
        'API_VERSION: str = "v1"\n'
        'DEFAULT_LIMIT = 50\n'
        '\n'
        'def trace(fn):\n'
        '    return fn\n'
        '\n'
        '@trace\n'
        'async def fetch_data(pos_only: int, /, name: str = "x", *args: str, '
        'flag: bool = True, **kwargs: object) -> dict[str, str]:\n'
        '    """Fetch remote data safely."""\n'
        '    if name:\n'
        '        import json\n'
        '    return {"name": name}\n'
        '\n'
        'class Service(BaseService):\n'
        '    """Core service."""\n'
        '    @staticmethod\n'
        '    def compute(value: int) -> int:\n'
        '        """Compute result."""\n'
        '        return value * 2\n'
        '\n'
        '    async def run(self) -> None:\n'
        '        return None\n'
    )
    sample.write_text(source, encoding="utf-8")

    parser = PythonAstParser()
    result = parser.parse_file(sample, "pkg/sample.py", max_file_bytes=1_048_576)

    assert result.parse_status == "parsed"
    assert result.error_message is None

    by_qname = {sym.qualified_name: sym for sym in result.symbols}
    assert "API_VERSION" in by_qname
    assert by_qname["API_VERSION"].kind == "module_variable"
    assert by_qname["API_VERSION"].return_annotation == "str"
    assert by_qname["DEFAULT_LIMIT"].kind == "module_variable"

    fetch_sym = by_qname["fetch_data"]
    assert fetch_sym.kind == "async_function"
    assert fetch_sym.is_async is True
    assert fetch_sym.decorators == ["trace"]
    assert fetch_sym.return_annotation == "dict[str, str]"
    assert fetch_sym.docstring == "Fetch remote data safely."
    assert fetch_sym.start_line == 11  # Includes decorator line
    assert fetch_sym.end_line == 16
    arg_kinds = [(arg.name, arg.kind, arg.has_default) for arg in fetch_sym.arguments]
    assert arg_kinds == [
        ("pos_only", "positional_only", False),
        ("name", "positional_or_keyword", True),
        ("args", "var_positional", False),
        ("flag", "keyword_only", True),
        ("kwargs", "var_keyword", False),
    ]

    cls_sym = by_qname["Service"]
    assert cls_sym.kind == "class"
    assert cls_sym.docstring == "Core service."
    assert [arg.name for arg in cls_sym.arguments] == ["BaseService"]

    method_sym = by_qname["Service.compute"]
    assert method_sym.kind == "method"
    assert method_sym.parent_symbol == "Service"
    assert method_sym.decorators == ["staticmethod"]

    async_method = by_qname["Service.run"]
    assert async_method.kind == "async_method"
    assert async_method.is_async is True

    imported_mods = [(imp.module, imp.relative_level, imp.start_line) for imp in result.imports]
    assert ("os", 0, 1) in imported_mods
    assert ("pathlib", 0, 2) in imported_mods
    assert ("helpers", 1, 3) in imported_mods
    assert ("json", 0, 15) in imported_mods


def test_python_parser_never_executes_code_and_handles_errors(tmp_path: Path) -> None:
    """Syntax errors, bad encoding, oversized files, and side-effect code never execute/crash."""
    marker = tmp_path / "should_not_exist.txt"
    dangerous = tmp_path / "dangerous.py"
    dangerous.write_text(
        f'from pathlib import Path\nPath(r"{marker}").write_text("executed")\n'
        'raise RuntimeError("boom")\n',
        encoding="utf-8",
    )

    parser = PythonAstParser()
    res_safe = parser.parse_file(dangerous, "dangerous.py", max_file_bytes=1_048_576)
    assert res_safe.parse_status == "parsed"
    assert not marker.exists()

    broken = tmp_path / "broken.py"
    broken.write_text("def incomplete(:\n    pass\n", encoding="utf-8")
    res_syntax = parser.parse_file(broken, "broken.py", max_file_bytes=1_048_576)
    assert res_syntax.parse_status == "syntax_error"
    assert "line 1" in (res_syntax.error_message or "")

    bad_utf8 = tmp_path / "bad_enc.py"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x80def x(): pass")
    res_enc = parser.parse_file(bad_utf8, "bad_enc.py", max_file_bytes=1_048_576)
    assert res_enc.parse_status == "encoding_error"

    big_file = tmp_path / "big.py"
    big_file.write_text("x = 1\n" * 500, encoding="utf-8")
    res_big = parser.parse_file(big_file, "big.py", max_file_bytes=100)
    assert res_big.parse_status == "skipped"


def test_python_parser_handles_deep_nesting_recursion_error(tmp_path: Path) -> None:
    """Deeply nested expressions triggering RecursionError fail gracefully per file."""
    deep_file = tmp_path / "deep.py"
    depth = 1500
    deep_file.write_text("x = " + ("(" * depth) + "1" + (")" * depth) + "\n", encoding="utf-8")

    parser = PythonAstParser()
    res = parser.parse_file(deep_file, "deep.py", max_file_bytes=1_048_576)
    assert res.parse_status in {"parse_error", "syntax_error", "parsed"}
