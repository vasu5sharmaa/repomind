# RepoMind

### Your AI-Powered GitHub Repository Intelligence Engine

RepoMind is a local-first, zero-budget AI software engineering platform that analyzes public GitHub repositories, maps code architecture and dependencies, runs static quality and security checks, and answers natural-language codebase questions with verified source citations.

---

## Key Principles

- **Zero Paid APIs:** Designed to run 100% locally without OpenAI, Anthropic, or Gemini API keys, and without paid cloud services.
- **CPU-Friendly Performance:** Optimized for standard developer laptops (12 GB RAM, CPU-only inference) with lazy model loading and lightweight open-source models.
- **Grounded & Safe:** Repository code is never executed during analysis, and AI responses are designed around strict source-citation grounding and a deterministic extractive fallback when no local LLM is running.

---

## Planned System Architecture

```text
GitHub Repository URL
        │
        ▼
Repository Ingestion & Safe File Scanner
        │
        ▼
Language Detection & Code Parsing (Python AST / Tree-sitter)
        │
        ├──► Code Chunking → Embeddings (all-MiniLM-L6-v2) → FAISS CPU Index → RAG QA + Citations
        │
        └──► Dependency Graph (NetworkX) + Static Analysis (Ruff / AST / Bandit)
                                      │
                                      ▼
                               FastAPI Backend
                                      │
                                      ▼
                          React + TypeScript Dashboard
```

---

## Project Structure

```text
RepoMind/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI routers and HTTP endpoints
│   │   ├── core/           # Settings and structured logging
│   │   ├── models/         # SQLAlchemy database models
│   │   ├── schemas/        # Pydantic request/response contracts
│   │   ├── services/       # Ingestion, file scanning, and reporting services
│   │   ├── analyzers/      # AST / Tree-sitter parsers, dependency & quality analyzers
│   │   ├── embeddings/     # Code chunking, Sentence Transformers, FAISS index
│   │   ├── rag/            # Retrieval-augmented QA and deterministic fallback
│   │   ├── database/       # SQLite / SQLAlchemy setup
│   │   └── main.py         # FastAPI app factory and ASGI entrypoint
│   ├── tests/              # Pytest test suite
│   ├── pyproject.toml      # Pytest and Ruff configuration
│   └── requirements.txt    # Backend Python dependencies
├── frontend/               # React + Vite + TypeScript dashboard (Milestone 7)
│   └── src/
│       ├── components/
│       ├── pages/
│       ├── services/
│       └── hooks/
├── sample_repositories/    # Synthetic sample repositories for testing
├── docs/                   # Architecture and design documentation
├── scripts/                # Local helper scripts
└── .github/workflows/      # CI workflows
```

---

## Development Milestones

- [x] **Milestone 1:** Project structure, Python virtual environment, FastAPI foundation, `GET /api/health`, initial Pytest suite, `.gitignore`, and documentation
- [x] **Milestone 2:** GitHub repository ingestion, URL validation, safe file scanning, language detection, SQLite/SQLAlchemy persistence, and repository API endpoints
- [x] **Milestone 3:** Python AST code parsing, import resolution, NetworkX SCC circular-dependency analysis, and symbols/imports/dependencies APIs
- [ ] **Milestone 4:** Embedding generation and FAISS indexing
- [ ] **Milestone 5:** Repository-aware RAG question answering
- [ ] **Milestone 6:** Architecture visualization and code quality analysis
- [ ] **Milestone 7:** React dashboard and frontend integration
- [ ] **Milestone 8:** Testing, optimization, documentation, and Docker

---

## Local Setup & Running (Milestone 1)

### Prerequisites

- **Python:** 3.11+ (verified locally on Python 3.14; Python 3.11+ is supported)
- **Git:** 2.x+
- **Node.js & npm:** Required later in Milestone 7 for the React frontend

### 1. Backend Virtual Environment & Dependencies

From the `RepoMind` repository root:

**Windows (PowerShell):**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> **Note (Windows PowerShell):** If script execution is restricted on your system, you can invoke `.venv\Scripts\python.exe` directly without activating, e.g.:
> `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`

**macOS / Linux:**

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Run the FastAPI Server

From `RepoMind/backend`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Available endpoints:
- **Health Check:** `GET http://127.0.0.1:8000/api/health`
- **Analyze Repository:** `POST http://127.0.0.1:8000/api/repositories/analyze`
- **Repository Summary:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}`
- **Repository Files:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}/files`
- **Repository Structure:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}/structure`
- **Parse Repository Code:** `POST http://127.0.0.1:8000/api/repositories/{repository_id}/parse`
- **Extracted Symbols:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}/symbols`
- **Extracted Imports:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}/imports`
- **Dependency Graph & Cycles:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}/dependencies`
- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`

See [docs/api_reference.md](docs/api_reference.md) for full request/response contracts and error codes.

### 3. Run Tests & Linter

From `RepoMind/backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check app tests
```

---

## Technical Decisions (Milestone 1)

1. **FastAPI Application Factory (`create_app`):** Using a `create_app(settings=...)` factory isolates configuration during unit tests and prevents global state leaks across test cases.
2. **Typed Settings with `pydantic-settings`:** Centralizes environment-driven configuration (`REPOMIND_` prefix) including future safety caps (`max_repo_size_mb`, `max_file_count`, `max_request_body_bytes`).
3. **Strict Router Separation:** `app/api/router.py` aggregates modular route files under `app/api/routes/`, keeping endpoint definitions decoupled from core services.

## Technical Decisions (Milestone 2)

1. **Public-Only GitHub Ingestion:** `url_validator.py` enforces strict HTTPS `github.com/<owner>/<repo>` URLs without embedded credentials, query parameters, or path traversal. `GitHubRepositoryFetcher` probes the unauthenticated GitHub REST API (with a smart-HTTP fallback if rate-limited) and passes `GIT_TERMINAL_PROMPT=0` so private repositories are rejected cleanly.
2. **Zero-Execution & Symlink/Junction Protection:** Clones run in an isolated Git environment (`depth=1`, `GIT_CONFIG_COUNT` setting `core.symlinks=false`, `http.followRedirects=false`, `protocol.file.allow=never`, `submodule.recurse=false`). `file_scanner.py` walks with `followlinks=False`, detects POSIX symlinks and Windows NTFS junctions/reparse points, opens files with `O_NOFOLLOW`, and aborts with `RepositorySecurityError` if any entry resolves outside `repo_root`.
3. **Resource & Secret Filtering:** Enforces 50 MB total repository size, 2,000 scanned files, and 1 MB per-file size caps while excluding `.git`, `node_modules`, `.venv`, `__pycache__`, `build`, `dist`, binary files (extension + UTF-8/null-byte inspection), and `.env`/key/secret files.
4. **Protocol-Based Fetcher Injection:** `RepositoryIngestionService` accepts a `RepositoryFetcher` protocol, enabling deterministic offline tests with synthetic Git repositories and failure simulation.

## Technical Decisions (Milestone 3)

1. **Extensible `CodeParser` / `ParserRegistry` Architecture:** `app/analyzers/base.py` decouples downstream dependency analysis and persistence from language-specific parsers so Tree-sitter parsers (JavaScript/TypeScript) can be registered cleanly later.
2. **Zero-Execution Python AST Parsing:** `PythonAstParser` reads files via `O_NOFOLLOW` + `S_ISREG`, catches `SyntaxError`, `RecursionError`, and `UnicodeDecodeError` per file, and preserves exact `start_line` / `end_line` citations for functions, async functions, classes, methods, arguments, decorators, docstrings, and module definitions.
3. **Evidence-Based Import Classification & SCC Cycle Detection:** `dependency_analyzer.py` resolves flat and `src/` layouts, `__init__.py` packages, relative imports, and aliases; classifies third-party imports as `external` only when declared in repository manifests (`pyproject.toml`, `requirements*.txt`, `setup.cfg`, `Pipfile`, or static `setup.py` AST); and detects cycles in $O(V + E)$ via `nx.strongly_connected_components` + self-loops (capped at 50 reported cycles) instead of unrestricted `nx.simple_cycles()`.
4. **Atomic `force_reparse` & Explicit Parse Trigger:** Lazy parsing on `GET` endpoints is disabled by default (`409 repository_not_parsed`). Parsing prepares all artifacts in memory and swaps DB rows atomically so a failed `force_reparse` preserves prior successful results.

