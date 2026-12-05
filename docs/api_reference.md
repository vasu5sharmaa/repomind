# RepoMind API Reference

This document tracks implemented REST endpoints and schemas across milestones. Interactive OpenAPI documentation is always available at `/docs` (Swagger UI) and `/redoc`.

---

## Health

### `GET /api/health`
Returns service readiness, version, active environment, Python version, and UTC timestamp.

---

## Repositories (Milestone 2)

### `POST /api/repositories/analyze`
Validates a public GitHub HTTPS URL, confirms public visibility, shallow-clones (`depth=1`, `core.symlinks=false`, `GIT_TERMINAL_PROMPT=0`) into an isolated repository workspace, scans non-excluded files without executing code, and persists metadata in SQLite.

**Request Body:**
```json
{
  "url": "https://github.com/owner/repository",
  "branch": "main",
  "force_refresh": false
}
```
- `branch` and `force_refresh` are optional. Completed analyses for the same canonical URL and branch are reused unless `force_refresh` is `true`.

**Status Codes:**
- `201 Created`: Repository ingested and scanned successfully (or reused completed record).
- `400 Bad Request`: Security violation (path traversal or symlink/junction escape).
- `404 Not Found`: Repository does not exist, redirected, or is private.
- `409 Conflict`: Ingestion for this repository is already in progress.
- `413 Payload Too Large`: Repository exceeds 50 MB / 2,000 files, or request body exceeds 1 MiB.
- `422 Unprocessable Entity`: Malformed, non-HTTPS, credentialed, or non-GitHub URL, or invalid branch ref.
- `502 Bad Gateway`: GitHub API or Git clone network failure.

---

### `GET /api/repositories/{repository_id}`
Returns repository metadata, analysis status, language distribution (`file_count`, `size_bytes`, `line_count`, `percentage`), important files, and exclusion counts.

---

### `GET /api/repositories/{repository_id}/files`
Returns a paginated list of scanned safe files.

**Query Parameters:**
- `language` (optional): Filter by detected language (case-insensitive, e.g. `Python`, `TypeScript`).
- `path_prefix` (optional): Filter by relative POSIX path prefix (e.g. `src/`).
- `limit` (default `200`, `1..1000`): Page size.
- `offset` (default `0`): Pagination offset.

---

### `GET /api/repositories/{repository_id}/structure`
Returns the nested directory tree of safe scanned files.

---

### `GET /api/repositories/{repository_id}/content`
*(Milestone 7.2 — Phase 1)* Returns bounded, hash-verified, read-only UTF-8 text content for a single file present in the repository's scanned `RepositoryFile` table (`truncated` is always `false`; partial reads are not supported). Never executes repository code or exposes local filesystem paths.

**Query Parameters:**
- `path` (required, `1..1024`): Strict repository-relative POSIX path (e.g., `src/app/main.py`). Rejects empty paths, leading `/`, Windows drive letters, colons/alternate data streams, backslashes, NUL/control bytes, `.` / `..` segments, trailing dots or spaces, Windows reserved device names (bare or with extensions/superscripts, so otherwise valid POSIX filenames matching reserved device basenames are intentionally unavailable through the portable source viewer), excluded directories/secrets, and symlink or junction/reparse-point escapes.

**Response (`200 OK`):**
```json
{
  "repository_id": "<repo-id>",
  "file_path": "src/api.py",
  "language": "Python",
  "size_bytes": 54,
  "line_count": 2,
  "sha256": "<sha256-hex>",
  "content": "from fastapi import APIRouter\nrouter = APIRouter()\n",
  "truncated": false
}
```

**Status Codes:**
- `200 OK`: Verified UTF-8 source content (`application/json`).
- `400 Bad Request` (`repository_security_violation`): Traversal, Windows drive/backslash, symlink/junction/reparse escape, non-regular file, identity drift, or excluded secret path.
- `404 Not Found`: `repository_not_found` or `repository_file_not_found` (missing/unscanned/cross-repository/deleted file).
- `409 Conflict`: `repository_not_ready`, `workspace_unavailable`, or `source_file_stale` (on-disk SHA-256 differs from scanned `RepositoryFile.sha256`).
- `413 Payload Too Large` (`repository_limit_exceeded`): File exceeds `max_source_content_bytes` (default `524,288` bytes).
- `422 Unprocessable Entity`: Missing/empty `path` query validation error, or `unsupported_source_file` (binary extension, NUL bytes, or invalid UTF-8).

---

## Code Parsing & Dependencies (Milestone 3)

### `POST /api/repositories/{repository_id}/parse`
Statically parses supported source files (Python AST in Milestone 3; never executes repository code), resolves internal/relative/stdlib/manifest-declared external imports, detects circular import SCCs with NetworkX, and persists results atomically.

**Request Body (optional):**
```json
{
  "force_reparse": false
}
```
- When `force_reparse` is `false` (default), an existing completed parse run is returned idempotently.
- When `force_reparse` is `true`, new results are prepared in memory and swapped atomically; a failed reparse preserves prior successful results.

**Status Codes:**
- `200 OK`: Parsing completed or reused.
- `404 Not Found`: Repository ID not found.
- `409 Conflict`: Repository ingestion is not completed or local workspace is unavailable.

---

### `GET /api/repositories/{repository_id}/parse/status`
Returns read-only M3 parsing readiness (`not_parsed`, `completed`, `failed`), `parse_run_id`, parsed/failed/skipped/unsupported file counts, symbol/dependency/cycle counts, `parsed_at`, and `error_message` without triggering parsing (`404` if repository does not exist).

---

### `GET /api/repositories/{repository_id}/symbols`
Returns extracted functions, async functions, classes, methods, and module-level variables with exact `start_line` and `end_line` references.

> **Note:** Lazy parsing is disabled by default. If the repository has not been parsed yet, this endpoint returns `409 Conflict` (`repository_not_parsed`) directing the client to `POST /api/repositories/{repository_id}/parse`.

**Query Parameters:**
- `file_path` (optional): Exact relative file path filter.
- `kind` (optional): Symbol kind (`function`, `async_function`, `class`, `method`, `async_method`, `module_variable`).
- `name` (optional): Case-insensitive substring match on symbol name.
- `limit` (default `200`, `1..1000`) & `offset` (default `0`).

---

### `GET /api/repositories/{repository_id}/imports`
Returns extracted `import` and `from ... import ...` statements with their resolved classification.

**Query Parameters:**
- `file_path` (optional): Exact relative source file path filter.
- `category` (optional): `internal`, `external`, `stdlib`, or `unresolved`.
- `resolution_status` (optional): `resolved` or `unresolved`.
- `limit` (default `200`, `1..1000`) & `offset` (default `0`).

---

### `GET /api/repositories/{repository_id}/dependencies`
Returns bounded internal file-to-file dependency edges (`limit` default `500`, `1..1000`; `offset` default `0`), manifest-verified `external_packages`, `stdlib_modules`, `unresolved_imports`, self-loops / strongly connected cycle witnesses (`circular_cycles`), and `strongly_connected_groups`.

---

## Code Embeddings & Semantic Search (Milestone 4)

### `POST /api/repositories/{repository_id}/index`
Builds (or reuses if non-stale) an immutable FAISS `IndexFlatIP` vector generation using `sentence-transformers/all-MiniLM-L6-v2` on local CPU (`batch_size=16`, 384-dim L2-normalized vectors). Python repositories require a completed M3 parse run first (`409 repository_not_parsed`). Empty and non-Python repositories succeed with `parse_run_id: null`.

**Request Body (optional):**
```json
{
  "force_rebuild": false
}
```

**Status Codes:**
- `200 OK`: Index generation built or reused.
- `404 Not Found`: Repository ID not found.
- `409 Conflict`: `repository_not_ready`, `repository_not_parsed` (Python repo unparsed), or `indexing_in_progress`.
- `413 Payload Too Large`: Exceeds `max_chunks_per_repo` (`10000`).
- `503 Service Unavailable`: `embedding_model_unavailable`.

---

### `GET /api/repositories/{repository_id}/index/status`
Returns active generation status (`not_indexed`, `building`, `completed`, `stale`, `corrupt`), `is_stale`, `active_generation_id`, `parse_run_id`, model metadata, `chunk_count`, and `vector_count`. Never triggers indexing.

---

### `POST /api/repositories/{repository_id}/search`
Runs exact cosine similarity search against the active non-stale FAISS index with optional metadata filters.

**Request Body:**
```json
{
  "query": "where is JWT authentication validated?",
  "top_k": 10,
  "file_path_prefix": "src/",
  "language": "Python",
  "symbol_type": "function"
}
```

**Status Codes:**
- `200 OK`: Ranked hits with `score`, `file_path`, `symbol_name`, `symbol_type`, `start_line`, `end_line`, and `snippet`.
- `400 Bad Request`: Unsafe `file_path_prefix` filter.
- `404 Not Found`: Repository ID not found.
- `409 Conflict`: `repository_not_indexed`, `index_stale`, or `index_corrupt`.
- `422 Unprocessable Entity`: Blank/oversized query or `top_k` outside `1..50`.
- `503 Service Unavailable`: `embedding_model_unavailable`.

---

## Repository Hybrid RAG Q&A (Milestone 5)

### `POST /api/repositories/{repository_id}/qa`
Answers natural-language codebase questions using active M4 FAISS retrieval, optional local loopback Ollama synthesis (`qwen2.5-coder:1.5b` default), deterministic grounding verification, and mandatory extractive fallback. Persists user/assistant turns atomically in a repository-scoped `QaSession`.

**Request Body:**
```json
{
  "question": "How are JWT tokens verified?",
  "session_id": null,
  "top_k": 6,
  "use_llm": true,
  "file_path_prefix": "src/",
  "language": "Python",
  "symbol_type": "function"
}
```
- When `use_llm` is `false`, Ollama is never probed and the deterministic `extractive` baseline is returned immediately.
- When `session_id` is omitted, a new repository-scoped session is created. Follow-up calls pass prior `session_id` to retain bounded recent context.

**Status Codes:**
- `200 OK`: Grounded answer (`ollama`, `extractive`, or `insufficient_evidence`) with verified `CodeChunk` citations.
- `400 Bad Request`: Unsafe `file_path_prefix` filter.
- `404 Not Found`: `repository_not_found`, or `qa_session_not_found` (missing or belongs to another repository).
- `409 Conflict`: `repository_not_ready`, `repository_not_indexed`, `index_stale`, `index_corrupt`, `qa_session_conflict` (concurrent write on the same session), or `rag_retrieval_error`.
- `422 Unprocessable Entity`: Blank/oversized question or invalid bounds.
- `503 Service Unavailable`: `embedding_model_unavailable`.

---

### `GET /api/repositories/{repository_id}/qa/sessions`
Returns paginated QA sessions strictly isolated to `repository_id` (`limit` default `20`, `1..100`; `offset` default `0`).

---

### `GET /api/repositories/{repository_id}/qa/sessions/{session_id}`
Returns repository-scoped session metadata and paginated chronological messages with persisted citations (`limit` default `50`, `1..200`; `offset` default `0`). Returns `404 qa_session_not_found` if accessed from another repository.

---

## Milestone 6: Architecture Visualization & Static Analysis Endpoints

### Prerequisites, Lease & Lifecycle Rules
- Repositories must have `status="completed"` ingestion (M2) and a completed M3 parse run (`status="completed"`). Unparsed repositories return `409 repository_not_parsed`.
- `GET /architecture/graph` projects directly from persisted M3 data and works **before** running M6 analysis (attaching `finding_counts` only when a matching, non-stale active M6 analysis exists).
- Re-analyses preserve the previous `is_active=true` run if a newer run fails or detects source/parse drift before activation; concurrent runs for the same repository return `409 analysis_in_progress`.
- Active runs maintain database leases (`owner_token`, `heartbeat_at`, `lease_expires_at`) renewed from an independent short-lived DB session without holding open SQLite write locks. Startup recovery clears only expired leases, and final activation is atomically fenced (`status='running'`, matching `owner_token`, unexpired lease). Fencing prevents stale commits or overwriting recovered runs, though lease expiration alone cannot forcibly terminate a paused worker thread in another process until its next check.
- **Staleness & Tool Identity:** Staleness tracks DB `RepositoryFile` fingerprint, `parse_run_id`, analyzer/scorer versions, effective M6 configuration, and trusted Ruff executable availability/version (cached by executable stat metadata to avoid startup/GET subprocess overhead; unknown tool identity marks runs stale conservatively). Runs created with `include_ruff=false` stay valid on `GET` endpoints even when Ruff is installed or upgraded.
- **Trusted Executable & Source Revalidation:** Ruff runs only from a validated executable in the application Python environment (`Scripts/ruff.exe` or `bin/ruff`)—never `PATH`, repository directories, or `python -m ruff`—inside an isolated CWD separate from the materialized snapshot workspace. Prior to activation, RepoMind re-checks DB metadata, `local_path`, and on-disk SHA-256 hashes of analyzed snapshot files (`409 analysis_stale` on drift), subject to OS TOCTOU bounds (`O_NOFOLLOW=0` on Windows). Static findings are heuristics (potential issues, not confirmed vulnerabilities) limited to Python; non-Python files are reported as `unsupported`.

---

### `POST /api/repositories/{repository_id}/analysis/run`
Runs deterministic architecture metrics, hash-verified AST quality/security analysis, optional isolated Ruff checks (`E,F,B,S`), cross-scanner deduplication, and heuristic health scoring, or reuses a valid non-stale active run when `force_reanalyze=false`.

**Request Body (optional JSON):**
```json
{
  "force_reanalyze": false,
  "include_ruff": true
}
```

**Response (`200 OK`):**
```json
{
  "repository_id": "<repo-id>",
  "analysis_run_id": "<run-id>",
  "parse_run_id": "<parse-run-id>",
  "status": "completed",
  "is_active": true,
  "is_stale": false,
  "repo_fingerprint": "<sha256>",
  "analyzer_version": "1.0.0",
  "scores": {
    "health_score": 91.25,
    "architecture_score": 100.0,
    "maintainability_score": 95.0,
    "security_score": 82.5,
    "is_complete_score": true,
    "insufficient_evidence_reason": null,
    "categories": [],
    "methodology_summary": "Heuristic model v1.0.0: ..."
  },
  "severity_counts": {"critical": 0, "high": 1, "medium": 1, "low": 2, "info": 1, "total": 5},
  "category_counts": {"architecture": 0, "quality": 3, "security": 2, "total": 5},
  "coverage": {
    "total_repo_files": 4,
    "fully_analyzed_files": 4,
    "partially_analyzed_files": 0,
    "unsupported_language_files": 0,
    "skipped_files": 0,
    "failed_files": 0,
    "coverage_ratio": 1.0,
    "is_complete_coverage": true,
    "scanner_statuses": [],
    "truncated": false,
    "truncation_reasons": []
  },
  "circular_dependency_count": 0,
  "findings_truncated": false,
  "analyzed_at": "2026-12-04T07:00:00Z",
  "disclaimer": "Static analysis findings are automated heuristics generated without executing repository code..."
}
```

**Status Codes:** `200 OK`, `404 repository_not_found`, `409 repository_not_ready` / `repository_not_parsed` / `analysis_disabled` / `analysis_in_progress` / `analysis_stale`, `500 analysis_execution_failed`.

---

### `GET /api/repositories/{repository_id}/architecture/graph`
Returns a bounded, React Flow compatible graph projection derived on demand from M3 data.

**Query Parameters:**
- `view`: `file` (default) | `package` | `symbol`
- `focus_path`: repository-relative file path or directory prefix (matched at path-component boundaries; **required** when `view="symbol"`)
- `include_external`: `bool` (default `false`)
- `include_cycles_only`: `bool` (default `false`)
- `max_nodes`: `1..1000` (default `120`, capped by `analysis_hard_graph_max_nodes`)
- `max_edges`: `1..3000` (default `350`, capped by `analysis_hard_graph_max_edges`)

**Semantics:**
- Distinguishes import edges (`internal_import`, `external_import` -> `relationship_kind="dependency"`), package aggregations (`package_dependency` -> `relationship_kind="aggregation"`, avoiding spurious cycles created solely by aggregation), and symbol hierarchy (`contains_symbol` -> `relationship_kind="containment"`).
- `metrics` separates `full_node_count`/`full_edge_count` from `returned_node_count`/`returned_edge_count`.
- **Status Codes:** `200 OK`, `404 repository_not_found`, `409 repository_not_parsed` / `repository_not_ready`, `422 invalid_graph_view`.

---

### `GET /api/repositories/{repository_id}/analysis/summary`
Returns the active static analysis summary, nullable scores/breakdown, scanner execution statuses, coverage metrics, and dynamic `is_stale` indicator without triggering re-analysis.
- **Status Codes:** `200 OK`, `404 repository_not_found`, `409 repository_not_analyzed` / `repository_not_ready`.

---

### `GET /api/repositories/{repository_id}/analysis/findings`
Returns paginated, sanitized findings strictly isolated to the repository's active `RepositoryAnalysisRun`. Never returns raw source code or unredacted secrets.

**Query Parameters:**
- `category`: `architecture` | `quality` | `security`
- `severity`: `critical` | `high` | `medium` | `low` | `info`
- `source`: `architecture` | `ast_quality` | `ast_security` | `ruff`
- `file_path`: exact repo-relative file path or safe prefix (escaped SQL prefix check)
- `rule_id`: exact rule identifier (e.g. `SEC_SUBPROCESS_SHELL`, `B006`)
- `limit`: `1..200` (default `50`), `offset`: `>= 0`

**Status Codes:** `200 OK`, `400 repository_security_violation` (unsafe `file_path`), `404 repository_not_found`, `409 repository_not_analyzed` / `repository_not_ready`, `422 invalid_graph_view` (invalid enum filter).
