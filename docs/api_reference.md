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
