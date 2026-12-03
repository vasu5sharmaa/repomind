"""Programming language detection and important-file heuristics."""

from pathlib import PurePosixPath

EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "Python",
    ".pyw": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".java": "Java",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".hh": "C++",
    ".hxx": "C++",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".sass": "CSS",
    ".less": "CSS",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".md": "Markdown",
    ".markdown": "Markdown",
    ".sql": "SQL",
    ".sh": "Shell",
    ".bash": "Shell",
    ".ps1": "PowerShell",
    ".xml": "XML",
}

FILENAME_LANGUAGE_MAP: dict[str, str] = {
    "dockerfile": "Dockerfile",
    "makefile": "Makefile",
}

IMPORTANT_FILENAMES: frozenset[str] = frozenset(
    {
        "readme.md",
        "readme.rst",
        "readme.txt",
        "readme",
        "pyproject.toml",
        "requirements.txt",
        "setup.py",
        "setup.cfg",
        "package.json",
        "tsconfig.json",
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "compose.yaml",
        "makefile",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "cmakelists.txt",
        "cargo.toml",
        "go.mod",
        "license",
        "license.md",
        "license.txt",
    }
)

IMPORTANT_ENTRYPOINTS: frozenset[str] = frozenset(
    {
        "main.py",
        "app.py",
        "server.py",
        "manage.py",
        "index.ts",
        "index.tsx",
        "index.js",
        "index.jsx",
        "app.ts",
        "app.tsx",
        "server.ts",
        "server.js",
        "main.java",
        "main.c",
        "main.cpp",
    }
)


def detect_language(filename: str) -> str | None:
    """Detect programming or markup/config language from filename or extension."""
    lower_name = filename.lower()
    if lower_name in FILENAME_LANGUAGE_MAP:
        return FILENAME_LANGUAGE_MAP[lower_name]
    if lower_name.startswith("dockerfile."):
        return "Dockerfile"

    suffix = PurePosixPath(lower_name).suffix
    return EXTENSION_LANGUAGE_MAP.get(suffix)


def is_important_file(rel_posix_path: str, filename: str) -> bool:
    """Return True if a file is a key project manifest, doc, or entrypoint."""
    lower_name = filename.lower()
    if lower_name in IMPORTANT_FILENAMES or lower_name in IMPORTANT_ENTRYPOINTS:
        return True
    # Top-level configuration or entrypoint files are especially notable
    return "/" not in rel_posix_path and lower_name.startswith(("readme.", "dockerfile"))
