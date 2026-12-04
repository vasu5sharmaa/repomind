"""Isolated Ruff static analysis runner over verified source snapshots."""

import json
import logging
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.analyzers.quality_security_analyzer import AnalysisFindingDraft
from app.analyzers.source_snapshot import SourceSnapshot
from app.core.config import Settings
from app.schemas.architecture import ScannerExecutionStatusSchema
from app.services.file_scanner import _is_reparse_or_symlink

logger = logging.getLogger(__name__)

_BATCH_MAX_FILES = 100
_BATCH_MAX_CMD_CHARS = 12_000
_PIPE_READ_CHUNK_BYTES = 8192
_MAX_TOOL_IDENTITY_CACHE_ENTRIES = 16
_RUFF_VERSION_RE = re.compile(r"^ruff\s+([0-9]+(?:\.[0-9A-Za-z._-]+)?)\b")

_TOOL_CACHE_LOCK = threading.Lock()
_TOOL_IDENTITY_CACHE: dict[tuple[str, int, int], "RuffToolIdentity"] = {}

# Trusted static rule metadata map (never interpolates raw Ruff output or repository source).
_RUFF_RULE_TEMPLATES: dict[str, tuple[str, str, str, str, str, str]] = {
    # code: (category, severity, confidence, title, description, remediation)
    "S102": (
        "security",
        "high",
        "medium",
        "Potential dynamic execution via exec() (Ruff S102)",
        "Potential security finding: static rule S102 matched an exec() call.",
        "Avoid dynamic code execution with exec(); use explicit dispatch or safe parsing.",
    ),
    "S301": (
        "security",
        "high",
        "medium",
        "Potential unsafe pickle deserialization (Ruff S301)",
        "Potential security finding: static rule S301 matched pickle usage.",
        "Avoid deserializing untrusted payloads with pickle; use JSON instead.",
    ),
    "S307": (
        "security",
        "medium",
        "medium",
        "Potential dynamic evaluation via eval() (Ruff S307)",
        "Potential security finding: static rule S307 matched an eval() call.",
        "Replace eval() with ast.literal_eval() for literals or an explicit parser.",
    ),
    "S501": (
        "security",
        "medium",
        "medium",
        "TLS certificate verification disabled (Ruff S501)",
        "Potential security finding: static rule S501 matched disabled TLS validation.",
        "Keep TLS certificate verification enabled (verify=True).",
    ),
    "S506": (
        "security",
        "high",
        "medium",
        "Potential unsafe YAML loader (Ruff S506)",
        "Potential security finding: static rule S506 matched unsafe yaml.load() usage.",
        "Use yaml.safe_load() or SafeLoader.",
    ),
    "S602": (
        "security",
        "high",
        "medium",
        "Potential subprocess shell=True invocation (Ruff S602)",
        "Potential security finding: static rule S602 matched subprocess with shell=True.",
        "Pass an argument list with shell=False.",
    ),
    "S605": (
        "security",
        "medium",
        "medium",
        "Potential shell command invocation (Ruff S605)",
        "Potential security finding: static rule S605 matched a shell-invoking API.",
        "Use subprocess.run() with an explicit argument list and shell=False.",
    ),
    "S608": (
        "security",
        "high",
        "medium",
        "Potential dynamic SQL construction (Ruff S608)",
        "Potential security finding: static rule S608 matched string-built SQL query.",
        "Use parameterized bound database queries.",
    ),
    "S105": (
        "security",
        "medium",
        "medium",
        "Potential hardcoded password assignment (Ruff S105)",
        "Potential security finding: static rule S105 matched a hardcoded secret string pattern.",
        "Store credentials outside source control via environment configuration.",
    ),
    "S106": (
        "security",
        "medium",
        "medium",
        "Potential hardcoded password argument (Ruff S106)",
        "Potential security finding: static rule S106 matched a hardcoded secret argument pattern.",
        "Pass credentials from runtime configuration instead of source literals.",
    ),
    "S107": (
        "security",
        "medium",
        "medium",
        "Potential hardcoded password default (Ruff S107)",
        "Potential security finding: static rule S107 matched a hardcoded secret default pattern.",
        "Avoid secret default values in function signatures.",
    ),
    "S324": (
        "security",
        "medium",
        "medium",
        "Weak cryptographic hash algorithm (Ruff S324)",
        "Potential security finding: static rule S324 matched weak hash usage.",
        "Use SHA-256 or stronger hashes for security-sensitive operations.",
    ),
    "B006": (
        "quality",
        "medium",
        "high",
        "Mutable default argument (Ruff B006)",
        "Mutable default container in function signature is shared across calls.",
        "Use None as default and create a fresh container inside the function body.",
    ),
    "E722": (
        "quality",
        "low",
        "high",
        "Bare except clause (Ruff E722)",
        "Bare except catches SystemExit and KeyboardInterrupt alongside regular errors.",
        "Specify concrete exception types in except handlers.",
    ),
}
_SECRET_RUFF_CODES: frozenset[str] = frozenset({"S105", "S106", "S107"})


@dataclass(frozen=True)
class RuffToolIdentity:
    """Bounded identity metadata for the trusted Ruff executable."""

    available: bool
    status: str  # "available" | "unavailable" | "unknown" | "disabled"
    version: str | None
    executable_path: str | None
    identity_key: str


@dataclass(frozen=True)
class RuffRunResult:
    """Result of running Ruff over a verified source snapshot."""

    findings: tuple[AnalysisFindingDraft, ...]
    scanner_status: ScannerExecutionStatusSchema


def clear_ruff_identity_cache() -> None:
    """Clear the cached Ruff executable identity map (intended for tests)."""
    with _TOOL_CACHE_LOCK:
        _TOOL_IDENTITY_CACHE.clear()


def _has_symlink_component_within(root_resolved: Path, target_resolved: Path) -> bool:
    """Check directory/file components strictly below root_resolved for links or junctions."""
    try:
        rel_parts = target_resolved.relative_to(root_resolved).parts
    except ValueError:
        return True
    cur = root_resolved
    for part in rel_parts:
        cur = cur / part
        if _is_reparse_or_symlink(cur):
            return True
    return False


def resolve_trusted_ruff_command(repo_root: Path | None = None) -> list[str] | None:
    """Resolve Ruff executable strictly inside the trusted application environment.

    Never searches PATH, never accepts repository-local binaries, never follows untrusted
    symlinks/reparse points, and never falls back to `python -m ruff`.
    """
    try:
        exe_path = Path(sys.executable)
        exe_parent_raw = exe_path.parent
        env_root_raw = Path(sys.prefix)
        env_root = env_root_raw.resolve(strict=True)
    except OSError:
        return None

    repo_resolved = repo_root.resolve() if repo_root is not None else None
    binary_name = "ruff.exe" if os.name == "nt" else "ruff"
    scripts_subdir = "Scripts" if os.name == "nt" else "bin"

    candidate_dirs: list[Path] = []
    for raw_dir in (exe_parent_raw, env_root_raw / scripts_subdir, env_root / scripts_subdir):
        if raw_dir not in candidate_dirs:
            candidate_dirs.append(raw_dir)

    for search_dir in candidate_dirs:
        if not search_dir.exists():
            continue
        candidate = search_dir / binary_name
        if not candidate.exists() or _is_reparse_or_symlink(candidate):
            continue
        try:
            cand_resolved = candidate.resolve(strict=True)
            st = cand_resolved.lstat()
        except OSError:
            continue

        if not stat.S_ISREG(st.st_mode) or not cand_resolved.is_file():
            continue
        if not cand_resolved.is_relative_to(env_root):
            continue
        if _has_symlink_component_within(env_root, cand_resolved):
            continue
        if os.name != "nt" and not os.access(cand_resolved, os.X_OK):
            continue
        if repo_resolved is not None and cand_resolved.is_relative_to(repo_resolved):
            continue
        return [str(cand_resolved)]

    return None


def _build_sanitized_env(isolated_root: Path) -> dict[str, str]:
    """Build minimal subprocess environment preventing repo-controlled Python/config lookups."""
    env: dict[str, str] = {}
    safe_keys = ("SYSTEMROOT", "WINDIR") if os.name == "nt" else ("LANG", "LC_ALL")
    for key in safe_keys:
        val = os.environ.get(key)
        if val:
            env[key] = val

    tmp_str = str(isolated_root)
    env["TEMP"] = tmp_str
    env["TMP"] = tmp_str
    env["TMPDIR"] = tmp_str
    env["HOME"] = tmp_str
    env["XDG_CONFIG_HOME"] = tmp_str
    env["XDG_CACHE_HOME"] = tmp_str
    env["RUFF_NO_CACHE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONSAFEPATH"] = "1"
    return env


def probe_trusted_ruff_identity(
    settings: Settings,
    *,
    repo_root: Path | None = None,
    command_resolver: Callable[[Path | None], list[str] | None] = resolve_trusted_ruff_command,
    popen_fn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
) -> RuffToolIdentity:
    """Return bounded, cached identity for the trusted Ruff executable without shell lookup."""
    if not settings.analysis_ruff_enabled:
        return RuffToolIdentity(
            available=False,
            status="disabled",
            version=None,
            executable_path=None,
            identity_key="disabled",
        )

    cmd_prefix = command_resolver(repo_root)
    if not cmd_prefix:
        return RuffToolIdentity(
            available=False,
            status="unavailable",
            version=None,
            executable_path=None,
            identity_key="unavailable",
        )

    use_cache = (
        command_resolver is resolve_trusted_ruff_command and popen_fn is subprocess.Popen
    )
    cache_key: tuple[str, int, int] | None = None
    if use_cache:
        try:
            st = Path(cmd_prefix[0]).stat()
        except OSError:
            return RuffToolIdentity(
                available=False,
                status="unavailable",
                version=None,
                executable_path=None,
                identity_key="unavailable",
            )
        cache_key = (cmd_prefix[0], int(st.st_mtime_ns), int(st.st_size))
        with _TOOL_CACHE_LOCK:
            cached = _TOOL_IDENTITY_CACHE.get(cache_key)
            if cached is not None:
                return cached

    try:
        with tempfile.TemporaryDirectory(prefix="repomind_ruff_ver_") as tmp_dir:
            iso_dir = Path(tmp_dir).resolve(strict=True)
            env = _build_sanitized_env(iso_dir)
            returncode, stdout_bytes, _consumed, timed_out, overflowed = _run_bounded_subprocess(
                [*cmd_prefix, "--version"],
                cwd=iso_dir,
                env=env,
                timeout_seconds=min(5.0, float(settings.analysis_ruff_timeout_seconds)),
                max_output_bytes=4096,
                popen_fn=popen_fn,
            )
    except OSError:
        return RuffToolIdentity(
            available=True,
            status="unknown",
            version=None,
            executable_path=cmd_prefix[0],
            identity_key="available:unknown",
        )

    if timed_out or overflowed or returncode != 0:
        return RuffToolIdentity(
            available=True,
            status="unknown",
            version=None,
            executable_path=cmd_prefix[0],
            identity_key="available:unknown",
        )

    try:
        first_line = stdout_bytes.decode("utf-8", errors="strict").strip().splitlines()[0].strip()
    except (UnicodeDecodeError, IndexError):
        return RuffToolIdentity(
            available=True,
            status="unknown",
            version=None,
            executable_path=cmd_prefix[0],
            identity_key="available:unknown",
        )

    match = _RUFF_VERSION_RE.match(first_line)
    if not match:
        return RuffToolIdentity(
            available=True,
            status="unknown",
            version=None,
            executable_path=cmd_prefix[0],
            identity_key="available:unknown",
        )

    version = match.group(1)[:32]
    identity = RuffToolIdentity(
        available=True,
        status="available",
        version=version,
        executable_path=cmd_prefix[0],
        identity_key=f"available:{version}",
    )
    if use_cache and cache_key is not None:
        with _TOOL_CACHE_LOCK:
            if len(_TOOL_IDENTITY_CACHE) >= _MAX_TOOL_IDENTITY_CACHE_ENTRIES:
                _TOOL_IDENTITY_CACHE.clear()
            _TOOL_IDENTITY_CACHE[cache_key] = identity
    return identity


def _materialize_snapshot(snapshot: SourceSnapshot, temp_root: Path) -> list[str]:
    """Write ONLY curated verified snapshot files into temp_root (zero configs or symlinks)."""
    temp_resolved = temp_root.resolve(strict=True)
    written_paths: list[str] = []
    for item in snapshot.files:
        rel = PurePosixPath(item.file_path)
        dest = (temp_resolved / rel).resolve()
        if not dest.is_relative_to(temp_resolved):
            raise ValueError(f"Snapshot path escaped temporary isolation dir: '{item.file_path}'.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(item.content, encoding="utf-8", errors="strict")
        written_paths.append(item.file_path)
    return written_paths


def _chunk_snapshot_paths(
    paths: list[str],
    *,
    batch_max_files: int = _BATCH_MAX_FILES,
) -> list[list[str]]:
    """Split file targets into bounded batches compatible with Windows command-line limits."""
    batches: list[list[str]] = []
    current: list[str] = []
    current_chars = 0
    for path in paths:
        add_chars = len(path) + 4
        if current and (
            len(current) >= batch_max_files or current_chars + add_chars > _BATCH_MAX_CMD_CHARS
        ):
            batches.append(current)
            current = []
            current_chars = 0
        current.append(path)
        current_chars += add_chars
    if current:
        batches.append(current)
    return batches


def _run_bounded_subprocess(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_seconds: float,
    max_output_bytes: int,
    popen_fn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
) -> tuple[int | None, bytes, int, bool, bool]:
    """Run subprocess with shell=False, deadlock-free streaming reads, and output/time caps."""
    proc = popen_fn(
        cmd,
        cwd=str(cwd),
        env=env,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    stdout_chunks: list[bytes] = []
    byte_lock = threading.Lock()
    total_bytes = 0
    overflow_event = threading.Event()

    def _read_stream(stream, collect: bool) -> None:
        nonlocal total_bytes
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(_PIPE_READ_CHUNK_BYTES)
                if not chunk:
                    break
                with byte_lock:
                    total_bytes += len(chunk)
                    if total_bytes > max_output_bytes:
                        overflow_event.set()
                        break
                    if collect:
                        stdout_chunks.append(chunk)
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    t_out = threading.Thread(target=_read_stream, args=(proc.stdout, True), daemon=True)
    t_err = threading.Thread(target=_read_stream, args=(proc.stderr, False), daemon=True)
    t_out.start()
    t_err.start()

    timed_out = False
    deadline = time.monotonic() + max(0.01, timeout_seconds)
    try:
        while proc.poll() is None:
            if overflow_event.is_set():
                proc.kill()
                break
            if time.monotonic() >= deadline:
                timed_out = True
                proc.kill()
                break
            overflow_event.wait(0.02)
    finally:
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)

    return proc.returncode, b"".join(stdout_chunks), total_bytes, timed_out, overflow_event.is_set()


def _map_ruff_rule(code: str) -> tuple[str, str, str, str, str, str]:
    if code in _RUFF_RULE_TEMPLATES:
        return _RUFF_RULE_TEMPLATES[code]
    prefix = code[:1]
    if prefix == "S":
        return (
            "security",
            "medium" if code.startswith(("S3", "S5", "S6")) else "low",
            "low",
            f"Potential security pattern matched (Ruff {code})",
            f"Potential security finding: static rule {code} flagged a pattern requiring review.",
            "Inspect the flagged statement and ensure safe handling of untrusted inputs.",
        )
    if prefix == "B":
        return (
            "quality",
            "low",
            "medium",
            f"Python bug-risk pattern matched (Ruff {code})",
            f"Static rule {code} flagged a common Python bug or anti-pattern.",
            "Refactor the flagged expression following Python best practices.",
        )
    if prefix == "F":
        return (
            "quality",
            "low",
            "medium",
            f"Code correctness issue matched (Ruff {code})",
            f"Static rule {code} detected an unused symbol or logical issue.",
            "Resolve the referenced symbol or remove dead statements.",
        )
    return (
        "quality",
        "info",
        "medium",
        f"Style advisory matched (Ruff {code})",
        f"Static style rule {code} matched formatting/style conventions.",
        "Address if aligned with repository style guidelines.",
    )


def _resolve_diagnostic_path(
    raw_filename: object,
    *,
    cwd: Path,
    workspace_root: Path,
    approved_paths: frozenset[str],
) -> str | None:
    if not isinstance(raw_filename, str) or not raw_filename.strip():
        return None
    cwd_resolved = cwd.resolve()
    workspace_resolved = workspace_root.resolve()
    raw_path = Path(raw_filename)
    try:
        candidate = (
            raw_path.resolve()
            if raw_path.is_absolute()
            else (cwd_resolved / raw_path).resolve()
        )
    except OSError:
        return None
    if not candidate.is_relative_to(workspace_resolved):
        return None
    rel_posix = candidate.relative_to(workspace_resolved).as_posix()
    if rel_posix not in approved_paths:
        return None
    return rel_posix


def _parse_ruff_diagnostics(
    stdout_bytes: bytes,
    *,
    returncode: int,
    cwd: Path,
    workspace_root: Path,
    approved_paths: frozenset[str],
) -> tuple[list[AnalysisFindingDraft], bool]:
    """Validate Ruff JSON output and convert to sanitized, repo-relative finding drafts."""
    if not stdout_bytes.strip():
        # Ruff exit code 0 permits empty/clean output; exit code 1 without JSON is a failure.
        return [], (returncode == 0)
    try:
        decoded = stdout_bytes.decode("utf-8", errors="strict")
        payload = json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return [], False

    if not isinstance(payload, list):
        return [], False

    parsed: list[AnalysisFindingDraft] = []
    for item in payload:
        if not isinstance(item, dict):
            return [], False
        code = item.get("code")
        if not isinstance(code, str) or not code.strip():
            continue
        code = code.strip()[:32]

        rel_path = _resolve_diagnostic_path(
            item.get("filename"),
            cwd=cwd,
            workspace_root=workspace_root,
            approved_paths=approved_paths,
        )
        if rel_path is None:
            return [], False

        loc = item.get("location")
        end_loc = item.get("end_location")
        if not isinstance(loc, dict) or not isinstance(loc.get("row"), int):
            return [], False
        line_start = loc["row"]
        line_end = (
            end_loc["row"]
            if isinstance(end_loc, dict) and isinstance(end_loc.get("row"), int)
            else line_start
        )
        if line_start < 1 or line_end < line_start:
            return [], False

        category, severity, confidence, title, desc, remediation = _map_ruff_rule(code)
        is_secret_rule = code in _SECRET_RUFF_CODES
        tags = ["ruff", code]
        if is_secret_rule:
            tags.extend(["credential_redacted", "potential_security_finding"])
        elif category == "security":
            tags.append("potential_security_finding")

        parsed.append(
            AnalysisFindingDraft(
                rule_id=code,
                source="ruff",
                category=category,
                severity=severity,
                confidence=confidence,
                file_path=rel_path,
                line_start=line_start,
                line_end=line_end,
                symbol_name=None,
                title=title,
                description=desc,
                remediation=remediation,
                evidence={
                    "redacted": is_secret_rule,
                    "context_tags": tags,
                    "metadata": {"rule_code": code},
                },
            )
        )
    return parsed, True


def run_ruff_on_snapshot(
    snapshot: SourceSnapshot,
    *,
    settings: Settings,
    repo_root: Path | None = None,
    command_resolver: Callable[[Path | None], list[str] | None] = resolve_trusted_ruff_command,
    popen_fn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    batch_max_files: int = _BATCH_MAX_FILES,
    tool_identity: RuffToolIdentity | None = None,
    should_abort: Callable[[], bool] | None = None,
) -> RuffRunResult:
    """Execute isolated Ruff check over verified snapshot files with safe AST fallback."""
    if not settings.analysis_ruff_enabled:
        return RuffRunResult(
            findings=(),
            scanner_status=ScannerExecutionStatusSchema(
                scanner="ruff",
                status="disabled",
                files_scanned=0,
                findings_count=0,
                truncated=False,
                detail="Ruff disabled by configuration; using AST-only analysis.",
            ),
        )

    if not snapshot.files:
        return RuffRunResult(
            findings=(),
            scanner_status=ScannerExecutionStatusSchema(
                scanner="ruff",
                status="completed",
                version=tool_identity.version if tool_identity is not None else None,
                files_scanned=0,
                findings_count=0,
                truncated=False,
                detail="No eligible Python source files in snapshot.",
            ),
        )

    cmd_prefix = command_resolver(repo_root)
    if not cmd_prefix:
        return RuffRunResult(
            findings=(),
            scanner_status=ScannerExecutionStatusSchema(
                scanner="ruff",
                status="unavailable",
                files_scanned=0,
                findings_count=0,
                truncated=False,
                detail="Trusted Ruff executable not found; fell back to AST-only analysis.",
            ),
        )

    resolved_identity = tool_identity
    if resolved_identity is None and popen_fn is subprocess.Popen:
        resolved_identity = probe_trusted_ruff_identity(
            settings,
            repo_root=repo_root,
            command_resolver=command_resolver,
            popen_fn=popen_fn,
        )
    ruff_version = resolved_identity.version if resolved_identity is not None else None

    approved_paths = snapshot.file_paths
    all_findings: list[AnalysisFindingDraft] = []
    scanned_count = 0
    truncated_output = False
    had_failure = False
    failure_detail: str | None = None
    remaining_output_bytes = settings.analysis_max_tool_output_bytes
    overall_deadline = time.monotonic() + settings.analysis_ruff_timeout_seconds

    with tempfile.TemporaryDirectory(prefix="repomind_ruff_") as tmp_dir:
        temp_root = Path(tmp_dir).resolve(strict=True)
        iso_env_dir = temp_root / "__env_isolation"
        iso_env_dir.mkdir(exist_ok=True)
        workspace_dir = temp_root / "workspace"
        workspace_dir.mkdir(exist_ok=True)
        rel_targets = _materialize_snapshot(snapshot, workspace_dir)
        env = _build_sanitized_env(iso_env_dir)

        for batch in _chunk_snapshot_paths(rel_targets, batch_max_files=batch_max_files):
            if should_abort is not None and should_abort():
                had_failure = True
                failure_detail = "Ruff execution stopped after losing analysis lease ownership."
                break
            remaining_time = overall_deadline - time.monotonic()
            if remaining_time <= 0.0:
                had_failure = True
                truncated_output = True
                failure_detail = (
                    "Ruff execution exceeded overall configured deadline; "
                    "remaining batches skipped."
                )
                break
            if remaining_output_bytes <= 0:
                had_failure = True
                truncated_output = True
                failure_detail = (
                    "Ruff aggregate diagnostic output budget exhausted; "
                    "remaining batches skipped."
                )
                break

            batch_targets = [f"../workspace/{rel}" for rel in batch]
            cmd = [
                *cmd_prefix,
                "check",
                "--isolated",
                "--no-cache",
                "--select",
                "E,F,B,S",
                "--output-format",
                "json",
                *batch_targets,
            ]
            try:
                (
                    returncode,
                    stdout_bytes,
                    consumed_bytes,
                    timed_out,
                    overflowed,
                ) = _run_bounded_subprocess(
                    cmd,
                    cwd=iso_env_dir,
                    env=env,
                    timeout_seconds=remaining_time,
                    max_output_bytes=remaining_output_bytes,
                    popen_fn=popen_fn,
                )
            except OSError:
                return RuffRunResult(
                    findings=(),
                    scanner_status=ScannerExecutionStatusSchema(
                        scanner="ruff",
                        status="unavailable",
                        files_scanned=0,
                        findings_count=0,
                        truncated=False,
                        detail=(
                            "Ruff execution blocked or unavailable on host; "
                            "fell back to AST-only analysis."
                        ),
                    ),
                )

            remaining_output_bytes = max(0, remaining_output_bytes - consumed_bytes)

            if timed_out:
                had_failure = True
                failure_detail = "Ruff execution exceeded configured timeout; results incomplete."
                break

            if overflowed:
                had_failure = True
                truncated_output = True
                failure_detail = (
                    "Ruff diagnostic output exceeded configured byte cap; results incomplete."
                )
                break

            if returncode not in (0, 1):
                had_failure = True
                failure_detail = f"Ruff exited with error status {returncode}."
                break

            batch_findings, valid_json = _parse_ruff_diagnostics(
                stdout_bytes,
                returncode=returncode,
                cwd=iso_env_dir,
                workspace_root=workspace_dir,
                approved_paths=approved_paths,
            )
            if not valid_json:
                had_failure = True
                failure_detail = "Ruff returned invalid or out-of-scope diagnostic output."
                break

            scanned_count += len(batch)
            all_findings.extend(batch_findings)

    if had_failure:
        status_label = "partial" if scanned_count > 0 else "failed"
    else:
        status_label = "completed"

    logger.debug(
        "Ruff scan finished (%s): %d files, %d raw findings",
        status_label,
        scanned_count,
        len(all_findings),
    )

    return RuffRunResult(
        findings=tuple(all_findings),
        scanner_status=ScannerExecutionStatusSchema(
            scanner="ruff",
            status=status_label,
            version=ruff_version,
            files_scanned=scanned_count,
            findings_count=len(all_findings),
            truncated=truncated_output,
            detail=failure_detail,
        ),
    )
