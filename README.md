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
- [x] **Milestone 4:** Code-aware AST chunking, local `all-MiniLM-L6-v2` CPU embeddings, generation-based FAISS `IndexFlatIP` persistence, and semantic search APIs
- [x] **Milestone 5:** Repository-aware Hybrid RAG Q&A (FAISS retrieval + optional local Ollama + deterministic extractive fallback)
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

**WSL2 / Linux CPU ML Environment (Required for Milestone 4 Semantic Search):**

Windows Smart App Control blocks some unsigned PyPI native extensions (`torch`, `faiss-cpu`, `regex`), so Milestone 4 vector indexing and CPU inference run cleanly in Ubuntu WSL2 using locked CPU-only dependencies:

```bash
cd backend
python3 -m venv ~/.venvs/repomind
source ~/.venvs/repomind/bin/activate
pip install -r requirements-wsl.lock.txt
```

When running in WSL2, store SQLite, repository clones, and FAISS indexes on the Linux filesystem instead of `/mnt/c`:

```bash
export REPOMIND_DATA_DIR="$HOME/.local/share/repomind/data"
# Optional explicit SQLite override (defaults to $REPOMIND_DATA_DIR/repomind.db):
# export REPOMIND_DATABASE_URL="sqlite:///$HOME/.local/share/repomind/data/repomind.db"
```

When `REPOMIND_DATA_DIR` is not explicitly configured under WSL2, `Settings` automatically defaults to `$HOME/.local/share/repomind/data` rather than `./data` under `/mnt/c`, while native Windows keeps `./data`.

> **Note:** `backend/requirements.txt` remains free of ML binaries so Milestones 1–3 continue running natively on Windows.

### 2. Run the FastAPI Server

From `RepoMind/backend` (**Windows M1–M3**):

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

From `RepoMind/backend` (**WSL2 M1–M4**):

```bash
export REPOMIND_DATA_DIR="$HOME/.local/share/repomind/data"
~/.venvs/repomind/bin/python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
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
- **Build Vector Index:** `POST http://127.0.0.1:8000/api/repositories/{repository_id}/index`
- **Index Status:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}/index/status`
- **Semantic Code Search:** `POST http://127.0.0.1:8000/api/repositories/{repository_id}/search`
- **Repository Hybrid RAG Q&A:** `POST http://127.0.0.1:8000/api/repositories/{repository_id}/qa`
- **List QA Sessions:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}/qa/sessions`
- **Get QA Session History:** `GET http://127.0.0.1:8000/api/repositories/{repository_id}/qa/sessions/{session_id}`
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

## Technical Decisions (Milestone 4)

1. **Code-Aware AST Chunking with Safe Fallback:** `app/embeddings/chunker.py` chunks parsed Python files along M3 `CodeSymbol` boundaries (`module_header`, `function`, `async_function`, `class` header, `method`) and splits oversized symbols with line overlap, falling back to sliding line windows for syntax-error Python or non-Python text files.
2. **Lazy CPU-Only `all-MiniLM-L6-v2` Embeddings:** `LocalSentenceTransformerProvider` uses a double-checked `threading.Lock()` for process-wide lazy CPU loading (`batch_size=16`, 384-dim L2-normalized vectors) without model downloads during app startup or offline unit tests.
3. **Immutable Generation-Based FAISS `IndexFlatIP`:** Builds `index.faiss` and `manifest.json` in `data/indexes/<repo_id>/generations/<gen_id>/`, validates dimensions/counts/SHA-256 before SQLite activation, enforces single `building` and single `active` generations via SQLite unique partial indexes, recovers interrupted builds on boot, and detects stale indexes (`409 index_stale`) via `parse_run_id` + `repo_fingerprint`.
4. **Exact Filtered Search:** Uses FAISS `IDSelectorBatch` with SQLite-resolved `vector_id`s (and exact `reconstruct` + NumPy subset dot-product fallback if unsupported) rather than approximate over-fetching.

## Repository Q&A, Local Ollama & Fallback (Milestone 5)

RepoMind answers natural-language codebase questions strictly from indexed repository evidence without paid APIs or external network calls:

1. **Hybrid Pipeline (`FaissRagRetriever` + Optional Ollama + Extractive Fallback):**
   - Retrieves bounded, repository- and generation-isolated `CodeChunk` evidence from the active non-stale M4 FAISS index, deduplicates identical snippets, trims overlapping line ranges without dropping unique lines, and filters below `rag_min_score` (`0.25` provisional default).
   - If no qualifying evidence exists, returns `answer_mode: "insufficient_evidence"` with empty citations without invoking Ollama.
   - When `use_llm=true` and `REPOMIND_OLLAMA_ENABLED=true`, probes local Ollama (`/api/tags`) and calls `/api/chat` (`qwen2.5-coder:1.5b` default). If Ollama is unavailable, disabled, timed out, missing the model, returns invalid/uncited output, or fails deterministic grounding checks, RepoMind falls back automatically to deterministic `extractive` answers.
   - Setting `use_llm=false` skips Ollama completely (zero Ollama HTTP requests).
2. **Privacy, Security & Grounding Model:**
   - **Loopback-Only Enforcement:** `validate_local_ollama_url()` allows only `localhost`, `127.0.0.1`, or `::1` on explicitly configured ports (`[11434]` default) and rejects credentials, paths, queries, fragments, non-loopback hosts, redirects (`follow_redirects=False`), and environment proxy overrides (`trust_env=False`).
   - **Untrusted Evidence Separation:** System grounding instructions and untrusted repository code stay in separate chat messages with escaped delimiters/fake `[E#]` markers.
   - **Authoritative Backend Citations:** All `file_path`, `start_line`, `end_line`, `vector_id`, and `generation_id` fields come strictly from retrieved `CodeChunk` metadata; raw provider errors, prompts, source code, and session text are never exposed in `fallback_reason` or logs.
   - **Repository-Scoped Sessions:** `QaSession` and `QaMessage` enforce composite foreign-key isolation to `repository_id` and atomic same-session turn persistence (`409 qa_session_conflict` on concurrent write collisions).

**Optional Local Ollama Setup:**

```bash
# Run Ollama locally (separate from RepoMind backend) and pull the default lightweight model:
ollama serve
ollama pull qwen2.5-coder:1.5b
```

Configure via environment variables (all optional):
- `REPOMIND_OLLAMA_ENABLED=true`
- `REPOMIND_OLLAMA_BASE_URL=http://127.0.0.1:11434`
- `REPOMIND_OLLAMA_MODEL=qwen2.5-coder:1.5b`
- `REPOMIND_RAG_MIN_SCORE=0.25` (provisional relevance threshold)
- `REPOMIND_RAG_TOP_K=6`, `REPOMIND_RAG_MAX_CONTEXT_CHARS=12000`, `REPOMIND_RAG_MAX_HISTORY_TURNS=4`

**Example Request & Response (`POST /api/repositories/{repository_id}/qa`):**

```json
{
  "question": "How are JWT tokens verified?",
  "top_k": 6,
  "use_llm": true
}
```

```json
{
  "repository_id": "<repo-id>",
  "session_id": "<session-id>",
  "generation_id": "<gen-id>",
  "turn_index": 1,
  "question": "How are JWT tokens verified?",
  "answer": "Extractive Answer (deterministic non-LLM fallback; reason=ollama_unavailable): ...",
  "answer_mode": "extractive",
  "used_llm": false,
  "model_name": null,
  "fallback_reason": "ollama_unavailable",
  "insufficient_evidence": false,
  "max_relevance_score": 0.8812,
  "citations": [
    {
      "evidence_id": "E1",
      "vector_id": 0,
      "generation_id": "<gen-id>",
      "file_path": "src/auth.py",
      "language": "Python",
      "symbol_name": "verify_jwt",
      "symbol_type": "function",
      "start_line": 1,
      "end_line": 4,
      "score": 0.8812,
      "snippet": "def verify_jwt(token: str) -> bool: ..."
    }
  ],
  "created_at": "2026-12-04T06:00:00Z"
}
```

**Known Limitations:**
- Live FAISS retrieval runs in WSL2 (Windows Smart App Control blocks unsigned `torch`/`faiss-cpu` native DLLs); pure-Python context building, extractive fallback, mocked Ollama, and stubbed QA API tests run natively on Windows.
- Automated Milestone 5 tests verify Ollama HTTP protocol handling and failure modes using mocked `httpx.MockTransport` handlers rather than an external running Ollama daemon.
- `rag_min_score=0.25` is a provisional dense cosine threshold and does not yet include lexical BM25 hybrid scoring.

