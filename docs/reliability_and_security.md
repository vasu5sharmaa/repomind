# RepoMind Operational Reliability & Security Architecture (M8.2)

This document summarizes the API security boundaries, concurrency controls, crash recovery guarantees, subprocess limits, and deployment constraints verified across M8.2 (Phases 1–3).

---

## 1. Deployment Topology & Concurrency Model

### Supported Local Topology (Single Worker)
RepoMind is architected as a **local-first, single-process service** backed by SQLite (WAL mode) and local immutable FAISS generation directories:

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Key properties enforced inside this single-process topology:
- **In-Process Heavy Job Limiter (`HeavyJobLimiter`):** `Settings.max_concurrent_heavy_jobs` (default `3`, range `1..16`) bounds concurrent CPU/I/O-heavy backend operations (`repository ingestion`, `code parsing`, `semantic indexing`, and `static analysis`). When all permits are occupied, new heavy requests fail fast with HTTP `503` (`error_code="server_busy"`) without blocking read-only endpoints (`GET /api/health`, `GET /api/repositories/{repository_id}`, search, findings, graph, and Q&A).
- **Per-Repository Serialize Locks:** In-process locks prevent concurrent parse mutations on the same repository while allowing independent repositories to progress concurrently.
- **SQLite Busy Timeout & WAL:** `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA foreign_keys=ON`, and `PRAGMA busy_timeout=5000` serialize write commits safely across request threads and lease heartbeat threads without holding DB locks across network cloning, embedding, or Ruff execution.

### Multi-Worker / Public Internet Restrictions
Running multiple Uvicorn/Gunicorn workers (`--workers > 1`) is **not supported** for production load without externalizing coordination:
1. `HeavyJobLimiter` and per-repository parse locks are process-local; multiple OS processes would each permit up to `max_concurrent_heavy_jobs` concurrent jobs.
2. In-memory FAISS LRU cache (`FaissVectorStore`) is process-local.
3. Startup lease recovery assumes only expired leases (`lease_expires_at <= now`) represent crashed processes; active workers must run heartbeat intervals smaller than `analysis_lease_seconds`.

Before exposing RepoMind beyond `127.0.0.1` / loopback interfaces, operators must add:
- Authentication / authorization and tenant isolation
- Network edge TLS termination and IP-level rate limiting
- Persistent external job queue + distributed lock / storage if scaling horizontally across processes or hosts

---

## 2. Request Framing & Security Headers (`RequestHardeningMiddleware`)

All HTTP requests pass through `RequestHardeningMiddleware` (registered inside `CORSMiddleware` so error responses still receive CORS headers for configured origins):
- **Declared `Content-Length` Validation:** Rejects malformed/negative values, repeated mismatching `Content-Length` headers, and oversized length strings (`> 20` digits, preventing integer parsing DoS such as Python's 4,300-digit `ValueError`) with explicit `400 invalid_content_length` or `413 request_too_large` JSON responses.
- **Streaming Body Cap & Truncation Check:** `Settings.max_request_body_bytes` (default `1 MiB`, valid range `1 B .. 10 MiB`) is enforced incrementally as ASGI body chunks arrive. Receiving more or fewer bytes than declared in `Content-Length` is rejected with `400 invalid_content_length`. Unsupported `Transfer-Encoding` headers (anything other than plain `chunked`) return `400`.
- **Unhandled Exception Containment:** Exceptions raised before `http.response.start` produce a sanitized `500 internal_server_error` JSON payload (no host file paths or tracebacks leaked) with security headers and CORS headers attached. If response streaming has already started, no duplicate `http.response.start` frame is emitted.
- **Response Security Headers:** Attaches `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cache-Control: no-store`, and `Content-Security-Policy` where not already overridden.

---

## 3. Database Schema Migration & Lease-Fenced Crash Recovery

### Deterministic SQLite Migrations
`init_db()` migrates legacy local databases safely:
- Adds `owner_token` and `lease_expires_at` columns to `repositories`, `index_generations`, and `repository_analysis_runs` when upgrading from earlier schemas.
- Before creating the unique partial index `ix_one_inflight_repo_per_url_branch` (one in-flight ingestion per `(url, default_branch)`), any legacy duplicate in-flight rows (`pending`, `cloning`, `scanning`) are deterministically reconciled (`failed` on superseded duplicates) while **preserving all `completed` repositories untouched**.

### Lease-Fenced Startup Recovery
All long-running mutations persist an `owner_token` and renew `lease_expires_at` asynchronously from background heartbeat threads:
- **`recover_interrupted_repositories`:** Marks only expired or unleased in-flight rows (`lease_expires_at IS NULL OR lease_expires_at <= now`) as `failed` using ownership-fenced `UPDATE ... WHERE owner_token = ...`, deletes orphan workspace folders safely, and **never disturbs unexpired active ingestions**.
- **`recover_interrupted_index_generations`:** Marks only expired or unleased `building` index generations as `failed`, deletes partial `CodeChunk` rows, and protects both active (`is_active=True`) and still-building (`status="building"`) generation directories from orphan cleanup.
- **`recover_interrupted_analysis_runs`:** Recovers stale `pending`/`running` static analysis runs without interfering with active runs or completed historical runs.

Recovery helpers are safe to invoke multiple times (`0` changes on subsequent runs).

---

## 4. Subprocess Execution & Timeout Isolation

- **Bounded Git Cloning (`GitHubRepositoryFetcher`):** Shallow cloning (`--depth 1 --no-recurse-submodules`) executes via `subprocess.Popen` (`shell=False`, `stdin=DEVNULL`) in an isolated environment (`GIT_TERMINAL_PROMPT=0`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=os.devnull`, `core.symlinks=false`, `http.followRedirects=false`, `protocol.file.allow=never`, `submodule.recurse=false`, `core.fsmonitor=false`).
- **Cross-Platform Process-Tree Kill:** Enforces `Settings.git_clone_timeout_seconds` (default `90s`, valid `1..600s`) and a `64 KiB` output cap on both Windows (Win32 kernel Job Objects via `CreateJobObjectW` / `AssignProcessToJobObject` / `TerminateJobObject`, with `CREATE_NEW_PROCESS_GROUP` + `taskkill /F /T` fallback) and POSIX (`start_new_session` + `os.killpg`), killing parent and descendant child processes cleanly on timeout. Failed/timed-out partial clone directories are removed via link-safe cleanup.
- **Untrusted Repository Handling:** RepoMind never imports or executes cloned repository code; AST parsing and optional Ruff linting operate only on verified source snapshots inside size/depth/file-count caps (`max_repo_size_bytes`, `max_file_count`, `max_single_file_size_bytes`).

---

## 5. Filesystem & FAISS Generation Atomicity

- **Path Containment (`FaissVectorStore` & `safe_rmtree`):** Repository and generation identifiers reject empty names, traversal segments (`.`, `..`), path separators, drive/ADS colons (`:`), control characters, trailing dots or spaces, and Windows reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`). Storage path helpers verify ancestor directories (`indexes_dir`, `<repo_id>`, `generations`, `<generation_id>`) are not POSIX symlinks or Windows NTFS junctions/reparse points, and `safe_rmtree(..., expected_parent=...)` unlinks symlinks/junctions cleanly without recursing into external targets.
- **Known Host OS TOCTOU Limit:** On single-user local workspaces, filesystem scans and subprocess invocations rely on `followlinks=False`, `O_NOFOLLOW` where supported, and post-execution snapshot hash checks (`verify_snapshot_unchanged`), which prevent accidental traversal rather than protecting against an active local attacker with concurrent write access to `REPOMIND_DATA_DIR`.
- **Staging + Atomic Commit Activation:** New FAISS indexes and `manifest.json` metadata are written to staging temp files and replaced atomically (`os.replace`) inside an isolated generation directory. SQLite flips `is_active` within a single transaction only after confirming repository state, parse generation, fingerprint, and `owner_token` ownership remain valid. Any DB commit or artifact failure rolls back SQLite, preserves the previous `active` generation, and deletes the failed staging directory.
- **Explicit Domain Errors:** Missing/corrupt FAISS indexes or SHA mismatches raise `IndexCorruptError` (`invalidate_generation` clears stale LRU handles), while source modifications raise `IndexStaleError` or `AnalysisStaleError` cleanly rather than serving silent wrong answers.
