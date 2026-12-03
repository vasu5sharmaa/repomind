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
