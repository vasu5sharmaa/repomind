"""GitHub metadata inspection and safe bounded shallow cloning via subprocess."""

import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from app.core.exceptions import (
    InvalidRepositoryURLError,
    RepositoryLimitExceededError,
    RepositoryNetworkError,
    RepositoryNotFoundOrPrivateError,
)
from app.services.url_validator import (
    ParsedGitHubRepo,
    validate_branch_name,
    validate_github_url,
)

logger = logging.getLogger(__name__)

_MAX_CLONE_OUTPUT_BYTES = 65_536
_CLONE_READ_CHUNK_BYTES = 8_192

_CREDENTIAL_IN_URL_RE = re.compile(r"(https?://)[^/@\s]+@")
_TOKEN_RE = re.compile(r"\b(?:hf|gh[pousr])_[A-Za-z0-9]{6,}\b")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-+=]+")
_SOCKS_CRED_RE = re.compile(r"(?i)(socks[45]?h?://)[^/@\s]+@")
_HOME_POSIX_PATH_RE = re.compile(r"/(?:home|Users)/[^\s'\"/:]+(?:/[^\s'\"]*)*")
_HOME_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\Users\\[^\s'\"\\]+(?:\\[^\s'\"]*)*")
_SAFE_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "SYSTEMROOT",
    "COMSPEC",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "LANG",
    "LC_ALL",
)


def sanitize_error_message(message: str, *sensitive_paths: Path) -> str:
    """Strip embedded credentials, tokens, and host filesystem paths."""
    cleaned = _CREDENTIAL_IN_URL_RE.sub(r"\1***@", message)
    cleaned = _SOCKS_CRED_RE.sub(r"\1***@", cleaned)
    cleaned = _BEARER_RE.sub("Bearer ***", cleaned)
    cleaned = _TOKEN_RE.sub("***", cleaned)

    for path in sensitive_paths:
        resolved_path = path.resolve()
        candidates = {str(resolved_path), resolved_path.as_posix()}
        if path.is_absolute():
            candidates.add(str(path))
        for candidate in candidates:
            if candidate and len(candidate) > 4:
                cleaned = cleaned.replace(candidate, "<path>")

    cleaned = _HOME_POSIX_PATH_RE.sub("<path>", cleaned)
    cleaned = _HOME_WIN_PATH_RE.sub("<path>", cleaned)
    if len(cleaned) > 500:
        return f"{cleaned[:497]}..."
    return cleaned


@dataclass(frozen=True, slots=True)
class RemoteRepoMetadata:
    """Public metadata retrieved from GitHub prior to cloning."""

    owner: str
    name: str
    default_branch: str | None
    description: str | None
    size_kb: int | None
    is_private: bool = False


class RepositoryFetcher(Protocol):
    """Protocol for metadata lookup and repository cloning (enables clean testing)."""

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        """Inspect remote repository metadata and confirm public accessibility."""

    def clone_repository(
        self,
        clone_url: str,
        target_dir: Path,
        *,
        branch: str | None = None,
    ) -> None:
        """Clone repository contents safely into target_dir."""


def _build_isolated_git_env() -> dict[str, str]:
    """Build a minimal, hardened environment for git clone without inherited GIT_* configs."""
    env: dict[str, str] = {
        key: os.environ[key]
        for key in _SAFE_ENV_KEYS
        if key in os.environ
    }
    git_configs: tuple[tuple[str, str], ...] = (
        ("core.symlinks", "false"),
        ("core.fsmonitor", "false"),
        ("http.followRedirects", "false"),
        ("http.lowSpeedLimit", "1000"),
        ("http.lowSpeedTime", "30"),
        ("submodule.recurse", "false"),
        ("protocol.file.allow", "never"),
    )
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TEMPLATE_DIR": "",
            "GIT_CONFIG_COUNT": str(len(git_configs)),
        }
    )
    for idx, (cfg_key, cfg_val) in enumerate(git_configs):
        env[f"GIT_CONFIG_KEY_{idx}"] = cfg_key
        env[f"GIT_CONFIG_VALUE_{idx}"] = cfg_val
    return env


def _safe_remove_partial_clone_dir(target_dir: Path) -> None:
    """Best-effort cleanup of a failed/timed-out clone directory without following links."""
    if not (target_dir.exists() or target_dir.is_symlink()):
        return
    if target_dir.is_symlink():
        target_dir.unlink(missing_ok=True)
        return
    is_junction_fn = getattr(os.path, "isjunction", None)
    if callable(is_junction_fn) and is_junction_fn(target_dir):
        os.rmdir(target_dir)
        return

    def _clear_readonly(func, path: str, _exc_info) -> None:
        os.chmod(path, stat.S_IWRITE)
        func(path)

    try:
        shutil.rmtree(target_dir, onexc=_clear_readonly)
    except TypeError:
        shutil.rmtree(target_dir, onerror=_clear_readonly)


def _create_win_job_for_process(proc: subprocess.Popen[bytes]) -> int | None:
    """Assign a real Windows subprocess to a dedicated Job Object for tree termination."""
    if os.name != "nt" or not isinstance(proc, subprocess.Popen):
        return None
    raw_handle = getattr(proc, "_handle", None)
    if raw_handle is None:
        return None
    try:
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.AssignProcessToJobObject.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        assigned = k32.AssignProcessToJobObject(
            ctypes.c_void_p(job), ctypes.c_void_p(int(raw_handle))
        )
        if not assigned:
            k32.CloseHandle(ctypes.c_void_p(job))
            return None
        return int(job)
    except (OSError, ValueError, AttributeError):
        return None


def _close_win_job(job_handle: int | None) -> None:
    """Close an allocated Windows Job Object handle cleanly."""
    if job_handle is None or os.name != "nt":
        return
    try:
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle(ctypes.c_void_p(job_handle))
    except (OSError, ValueError, AttributeError):
        pass


def _terminate_process_tree(
    proc: subprocess.Popen[bytes],
    *,
    real_subprocess: bool,
    job_handle: int | None = None,
) -> None:
    """Terminate a spawned clone process (and its isolated process group/tree cleanly)."""
    if real_subprocess and os.name != "nt" and isinstance(proc.pid, int) and proc.pid > 0:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    elif real_subprocess and os.name == "nt":
        terminated_via_job = False
        if job_handle is not None:
            try:
                import ctypes

                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                k32.TerminateJobObject.restype = ctypes.c_int
                terminated_via_job = bool(
                    k32.TerminateJobObject(ctypes.c_void_p(job_handle), 1)
                )
            except (OSError, ValueError, AttributeError):
                terminated_via_job = False
        if not terminated_via_job and isinstance(proc.pid, int) and proc.pid > 0:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    check=False,
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            except (OSError, subprocess.SubprocessError):
                pass

    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


class GitHubRepositoryFetcher:
    """Safe unauthenticated GitHub metadata checker and shallow bounded subprocess cloner."""

    def __init__(
        self,
        *,
        max_repo_size_mb: int,
        request_timeout_seconds: float = 15.0,
        clone_timeout_seconds: int = 90,
        popen_fn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
        git_executable: str | None = None,
    ) -> None:
        self.max_repo_size_mb = max_repo_size_mb
        self.request_timeout_seconds = request_timeout_seconds
        self.clone_timeout_seconds = clone_timeout_seconds
        self._popen_fn = popen_fn
        self._git_executable = git_executable

    def fetch_metadata(self, parsed: ParsedGitHubRepo) -> RemoteRepoMetadata:
        """Check GitHub REST API (or git smart-HTTP fallback) without credentials."""
        api_url = f"https://api.github.com/repos/{parsed.owner}/{parsed.name}"
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "RepoMind-Analyzer/0.2",
        }

        try:
            with httpx.Client(
                timeout=self.request_timeout_seconds,
                follow_redirects=False,
            ) as client:
                response = client.get(api_url, headers=headers)
        except httpx.HTTPError as exc:
            raise RepositoryNetworkError(
                sanitize_error_message(
                    f"Failed to contact GitHub for '{parsed.canonical_url}': {exc}"
                )
            ) from exc

        if response.status_code in {301, 302, 303, 307, 308}:
            raise RepositoryNotFoundOrPrivateError(
                f"Repository '{parsed.canonical_url}' redirected and was rejected."
            )

        if response.status_code == 404:
            raise RepositoryNotFoundOrPrivateError(
                f"Repository '{parsed.canonical_url}' was not found or is private."
            )

        if response.status_code == 401:
            raise RepositoryNotFoundOrPrivateError(
                f"Repository '{parsed.canonical_url}' requires authentication "
                "(private repositories are rejected)."
            )

        if response.status_code == 403:
            if response.headers.get("x-ratelimit-remaining") == "0":
                logger.warning(
                    "GitHub API rate limit reached; falling back to smart-HTTP public probe."
                )
                self._probe_public_git_endpoint(parsed)
                return RemoteRepoMetadata(
                    owner=parsed.owner,
                    name=parsed.name,
                    default_branch=None,
                    description=None,
                    size_kb=None,
                    is_private=False,
                )
            raise RepositoryNotFoundOrPrivateError(
                f"Access to '{parsed.canonical_url}' was denied by GitHub."
            )

        if response.status_code >= 500:
            raise RepositoryNetworkError(
                f"GitHub API returned server error {response.status_code} "
                f"for '{parsed.canonical_url}'."
            )

        if response.status_code != 200:
            raise RepositoryNetworkError(
                f"Unexpected GitHub API status {response.status_code} "
                f"for '{parsed.canonical_url}'."
            )

        payload = response.json()
        if payload.get("private", False):
            raise RepositoryNotFoundOrPrivateError(
                f"Private repositories are not supported: '{parsed.canonical_url}'."
            )

        size_kb = payload.get("size")
        max_kb = self.max_repo_size_mb * 1024
        if isinstance(size_kb, int) and size_kb > max_kb:
            raise RepositoryLimitExceededError(
                f"Repository '{parsed.canonical_url}' (~{size_kb / 1024:.1f} MB) "
                f"exceeds the {self.max_repo_size_mb} MB limit."
            )

        return RemoteRepoMetadata(
            owner=parsed.owner,
            name=parsed.name,
            default_branch=payload.get("default_branch"),
            description=payload.get("description"),
            size_kb=size_kb if isinstance(size_kb, int) else None,
            is_private=False,
        )

    def _probe_public_git_endpoint(self, parsed: ParsedGitHubRepo) -> None:
        """Fallback unauthenticated probe when GitHub REST API is rate-limited."""
        probe_url = f"{parsed.clone_url}/info/refs?service=git-upload-pack"
        try:
            with httpx.Client(
                timeout=self.request_timeout_seconds,
                follow_redirects=False,
            ) as client:
                response = client.get(probe_url, headers={"User-Agent": "git/2.40"})
        except httpx.HTTPError as exc:
            raise RepositoryNetworkError(
                sanitize_error_message(
                    f"Network error probing '{parsed.canonical_url}': {exc}"
                )
            ) from exc

        if response.status_code in {301, 302, 303, 307, 308, 401, 403, 404}:
            raise RepositoryNotFoundOrPrivateError(
                f"Repository '{parsed.canonical_url}' was not found, redirected, or is private."
            )
        if response.status_code != 200:
            raise RepositoryNetworkError(
                f"Unable to verify repository '{parsed.canonical_url}' "
                f"(HTTP {response.status_code})."
            )

    def _run_bounded_git_clone(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
    ) -> tuple[int | None, bytes, bool, bool]:
        """Run git clone with shell=False, isolated process group, wall-clock timeout, and caps."""
        popen_kwargs: dict[str, object] = {
            "cwd": str(cwd),
            "env": env,
            "shell": False,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True

        proc = self._popen_fn(cmd, **popen_kwargs)
        real_subprocess = isinstance(proc, subprocess.Popen)
        job_handle: int | None = None
        stderr_chunks: list[bytes] = []
        byte_lock = threading.Lock()
        total_bytes = 0
        overflow_event = threading.Event()
        t_out: threading.Thread | None = None
        t_err: threading.Thread | None = None
        timed_out = False

        def _drain_stream(stream, *, collect_stderr: bool) -> None:
            nonlocal total_bytes
            if stream is None:
                return
            try:
                while True:
                    chunk = stream.read(_CLONE_READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    with byte_lock:
                        total_bytes += len(chunk)
                        if total_bytes > _MAX_CLONE_OUTPUT_BYTES:
                            overflow_event.set()
                            break
                        if collect_stderr:
                            stderr_chunks.append(chunk)
            except OSError:
                pass
            finally:
                try:
                    stream.close()
                except OSError:
                    pass

        try:
            job_handle = _create_win_job_for_process(proc) if real_subprocess else None
            t_out = threading.Thread(
                target=_drain_stream,
                args=(proc.stdout,),
                kwargs={"collect_stderr": False},
                daemon=True,
            )
            t_err = threading.Thread(
                target=_drain_stream,
                args=(proc.stderr,),
                kwargs={"collect_stderr": True},
                daemon=True,
            )
            t_out.start()
            t_err.start()

            deadline = time.monotonic() + max(0.01, float(self.clone_timeout_seconds))
            while proc.poll() is None:
                if overflow_event.is_set():
                    _terminate_process_tree(
                        proc, real_subprocess=real_subprocess, job_handle=job_handle
                    )
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    _terminate_process_tree(
                        proc, real_subprocess=real_subprocess, job_handle=job_handle
                    )
                    break
                overflow_event.wait(0.02)
        finally:
            if proc.poll() is None:
                _terminate_process_tree(
                    proc, real_subprocess=real_subprocess, job_handle=job_handle
                )
            _close_win_job(job_handle)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            if t_out is not None and t_out.is_alive():
                t_out.join(timeout=2.0)
            if t_err is not None and t_err.is_alive():
                t_err.join(timeout=2.0)

        return proc.returncode, b"".join(stderr_chunks), timed_out, overflow_event.is_set()

    def clone_repository(
        self,
        clone_url: str,
        target_dir: Path,
        *,
        branch: str | None = None,
    ) -> None:
        """Shallow-clone a public GitHub HTTPS repo with timeout and env isolation."""
        try:
            validated = validate_github_url(clone_url)
        except InvalidRepositoryURLError as exc:
            raise InvalidRepositoryURLError(
                f"Refusing to clone unvalidated repository URL: {exc}"
            ) from exc

        safe_branch = validate_branch_name(branch)
        git_executable = self._git_executable or shutil.which("git")
        if not git_executable:
            raise RepositoryNetworkError("Git executable was not found on system PATH.")

        target_dir.parent.mkdir(parents=True, exist_ok=True)
        git_env = _build_isolated_git_env()

        cmd = [
            git_executable,
            "clone",
            "--depth",
            "1",
            "--no-recurse-submodules",
        ]
        if safe_branch:
            cmd.extend(["--branch", safe_branch])
        cmd.extend(["--", validated.clone_url, str(target_dir)])

        clone_succeeded = False
        try:
            returncode, stderr_bytes, timed_out, overflowed = self._run_bounded_git_clone(
                cmd,
                cwd=target_dir.parent,
                env=git_env,
            )
            if timed_out:
                raise RepositoryNetworkError(
                    f"Cloning repository '{validated.canonical_url}' timed out after "
                    f"{self.clone_timeout_seconds}s."
                )
            if overflowed:
                raise RepositoryNetworkError(
                    "Git clone output exceeded safety cap while cloning "
                    f"'{validated.canonical_url}'."
                )
            if returncode != 0:
                raw_stderr = stderr_bytes.decode("utf-8", errors="replace").strip()
                stderr_clean = sanitize_error_message(
                    raw_stderr or f"git exited with code {returncode}",
                    target_dir,
                    target_dir.parent,
                )
                stderr_lower = stderr_clean.lower()
                if any(
                    marker in stderr_lower
                    for marker in (
                        "authentication failed",
                        "could not read username",
                        "repository not found",
                        "remote branch",
                        "not found",
                    )
                ):
                    raise RepositoryNotFoundOrPrivateError(
                        "Repository or branch could not be accessed publicly: "
                        f"{validated.canonical_url}"
                    )
                raise RepositoryNetworkError(
                    f"Failed to clone repository '{validated.canonical_url}': {stderr_clean}"
                )
            clone_succeeded = True
        except OSError as exc:
            raise RepositoryNetworkError(
                sanitize_error_message(
                    f"Git error while cloning '{validated.canonical_url}': {exc}",
                    target_dir,
                    target_dir.parent,
                )
            ) from exc
        finally:
            if not clone_succeeded:
                try:
                    _safe_remove_partial_clone_dir(target_dir)
                except OSError:
                    logger.warning("Failed partial clone cleanup for %s", target_dir.name)
