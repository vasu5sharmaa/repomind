"""Extensible parser abstractions and registry for multi-language code intelligence."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class SymbolArgument:
    """Structured representation of a function or method parameter."""

    name: str
    # positional_only | positional_or_keyword | var_positional | keyword_only | var_keyword
    kind: str
    annotation: str | None = None
    has_default: bool = False


@dataclass(frozen=True, slots=True)
class ParsedSymbol:
    """Language-agnostic code symbol extracted from source AST/CST."""

    file_path: str
    kind: str  # function | async_function | class | method | async_method | module_variable
    name: str
    qualified_name: str
    parent_symbol: str | None
    start_line: int
    end_line: int
    arguments: list[SymbolArgument] = field(default_factory=list)
    decorators: list[str] = field(default_factory=list)
    return_annotation: str | None = None
    docstring: str | None = None
    is_async: bool = False


@dataclass(frozen=True, slots=True)
class ImportedName:
    """Single imported name and optional alias within an import statement."""

    name: str
    alias: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedImport:
    """Language-agnostic import/dependency statement."""

    file_path: str
    module: str | None
    names: list[ImportedName]
    is_from_import: bool
    relative_level: int
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class FileParseResult:
    """Parse outcome and extracted AST artifacts for a single source file."""

    file_path: str
    language: str
    # parsed | syntax_error | encoding_error | parse_error | skipped | unsupported
    parse_status: str
    error_message: str | None = None
    symbols: list[ParsedSymbol] = field(default_factory=list)
    imports: list[ParsedImport] = field(default_factory=list)


class CodeParser(Protocol):
    """Protocol implemented by language-specific parsers (AST now, Tree-sitter later)."""

    language: str

    def parse_file(
        self,
        file_path: Path,
        rel_path: str,
        *,
        max_file_bytes: int,
    ) -> FileParseResult:
        """Parse a single file statically without executing repository code."""


class ParserRegistry:
    """Registry mapping language names to CodeParser implementations."""

    def __init__(self) -> None:
        self._parsers: dict[str, CodeParser] = {}

    def register(self, parser: CodeParser) -> None:
        """Register a parser for its declared language (case-insensitive lookup)."""
        self._parsers[parser.language.lower()] = parser

    def get(self, language: str | None) -> CodeParser | None:
        """Return registered parser for a language, or None if unsupported."""
        if not language:
            return None
        return self._parsers.get(language.lower())

    def supported_languages(self) -> list[str]:
        """Return sorted list of registered language keys."""
        return sorted(self._parsers.keys())
