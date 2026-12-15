"""Unit tests for GitHubRepositoryFetcher metadata checks and GitPython clone options."""

import io
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from app.core.exceptions import (
    InvalidRepositoryURLError,
    RepositoryLimitExceededError,
    RepositoryNetworkError,
    RepositoryNotFoundOrPrivateError,
)
from app.services.github_client import GitHubRepositoryFetcher, sanitize_error_message
from app.services.url_validator import validate_github_url

_REAL_HTTPX_CLIENT = httpx.Client


def _patch_httpx_client(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport = httpx.MockTransport(handler)

    def fake_client(*args, **kwargs):
        kwargs["transport"] = transport
        return _REAL_HTTPX_CLIENT(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fake_client)


def test_fetch_metadata_accepts_public_repo_within_size_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Public repository within size limit returns RemoteRepoMetadata."""
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/octocat/hello-world"
        return httpx.Response(
            200,
            json={
                "private": False,
                "default_branch": "main",
                "description": "Hello World",
                "size": 1024,
            },
        )

    _patch_httpx_client(monkeypatch, handler)
    fetcher = GitHubRepositoryFetcher(max_repo_size_mb=50)
    parsed = validate_github_url("https://github.com/octocat/hello-world")

    meta = fetcher.fetch_metadata(parsed)
    assert meta.owner == "octocat"
    assert meta.name == "hello-world"
    assert meta.default_branch == "main"
    assert meta.size_kb == 1024
    assert meta.is_private is False


def test_fetch_metadata_rejects_private_not_found_and_oversized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rejects private (404/401/private=True) and oversized repositories pre-clone."""
    fetcher = GitHubRepositoryFetcher(max_repo_size_mb=50)
    parsed = validate_github_url("https://github.com/octocat/secret")

    _patch_httpx_client(monkeypatch, lambda _req: httpx.Response(404))
    with pytest.raises(RepositoryNotFoundOrPrivateError):
        fetcher.fetch_metadata(parsed)

    _patch_httpx_client(
        monkeypatch,
        lambda _req: httpx.Response(200, json={"private": True, "size": 10}),
    )
    with pytest.raises(RepositoryNotFoundOrPrivateError):
        fetcher.fetch_metadata(parsed)

    _patch_httpx_client(
        monkeypatch,
        lambda _req: httpx.Response(200, json={"private": False, "size": 60 * 1024}),
    )
    with pytest.raises(RepositoryLimitExceededError):
        fetcher.fetch_metadata(parsed)


def test_fetch_metadata_handles_rate_limit_fallback_and_network_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Falls back to smart-HTTP probe on API rate limit and maps HTTP errors cleanly."""
    def rate_limit_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        return httpx.Response(200, text="001e# service=git-upload-pack\n")

    _patch_httpx_client(monkeypatch, rate_limit_handler)
    fetcher = GitHubRepositoryFetcher(max_repo_size_mb=50)
    parsed = validate_github_url("https://github.com/octocat/hello-world")
    meta = fetcher.fetch_metadata(parsed)
    assert meta.owner == "octocat"

    def error_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    _patch_httpx_client(monkeypatch, error_handler)
    with pytest.raises(RepositoryNetworkError):
        fetcher.fetch_metadata(parsed)


def test_clone_repository_uses_safe_flags_and_maps_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies safe Git CLI flags, isolated env, error mapping, timeout kill, and cap."""
    captured: dict[str, object] = {}

    class DummyProc:
        def __init__(
            self,
            *,
            returncode: int = 0,
            stderr: bytes = b"",
            timeout_wait: bool = False,
            stay_running: bool = False,
        ):
            self.pid = 424242
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(stderr)
            self._final_rc = returncode
            self.returncode: int | None = None
            self._timeout_wait = timeout_wait
            self._stay_running = timeout_wait or stay_running
            self.killed = False

        def poll(self) -> int | None:
            if not self._stay_running and not self.killed and self.returncode is None:
                self.returncode = self._final_rc
            return self.returncode

        def wait(self, timeout: float | None = None) -> int:
            if self._timeout_wait and not self.killed:
                raise subprocess.TimeoutExpired(cmd="git", timeout=timeout or 1)
            if self.returncode is None:
                self.returncode = self._final_rc
            return self.returncode

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return DummyProc(returncode=0)

    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "malicious_cmd")
    fetcher = GitHubRepositoryFetcher(
        max_repo_size_mb=50,
        popen_fn=fake_popen,
        git_executable="git",
    )
    target = tmp_path / "cloned"
    fetcher.clone_repository("https://github.com/octocat/hello.git", target, branch="main")

    cmd = captured["cmd"]
    kwargs = captured["kwargs"]
    assert isinstance(cmd, list)
    assert cmd[:4] == ["git", "clone", "--depth", "1"]
    assert "--no-recurse-submodules" in cmd
    assert "--branch" in cmd and "main" in cmd
    assert cmd[-3:] == ["--", "https://github.com/octocat/hello.git", str(target)]
    assert isinstance(kwargs, dict)
    assert kwargs["shell"] is False
    assert kwargs["stdin"] is subprocess.DEVNULL
    env = kwargs["env"]
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert "GIT_EXTERNAL_DIFF" not in env
    cfg = {
        env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"]
        for i in range(int(env["GIT_CONFIG_COUNT"]))
    }
    assert cfg["core.symlinks"] == "false"
    assert cfg["http.followRedirects"] == "false"
    assert cfg["protocol.file.allow"] == "never"
    assert cfg["submodule.recurse"] == "false"
    assert cfg["core.fsmonitor"] == "false"

    failing_fetcher = GitHubRepositoryFetcher(
        max_repo_size_mb=50,
        popen_fn=lambda *_args, **_kwargs: DummyProc(
            returncode=128,
            stderr=b"fatal: Authentication failed for 'https://github.com/octocat/private.git'",
        ),
        git_executable="git",
    )
    target.mkdir(parents=True, exist_ok=True)
    (target / "partial.txt").write_text("partial", encoding="utf-8")
    with pytest.raises(RepositoryNotFoundOrPrivateError):
        failing_fetcher.clone_repository("https://github.com/octocat/private.git", target)
    assert not target.exists()

    # Timeout terminates process and removes partial target directory
    timed_proc = DummyProc(timeout_wait=True)
    timeout_fetcher = GitHubRepositoryFetcher(
        max_repo_size_mb=50,
        clone_timeout_seconds=1,
        popen_fn=lambda *_args, **_kwargs: timed_proc,
        git_executable="git",
    )
    timeout_target = tmp_path / "timed_clone"
    timeout_target.mkdir(parents=True, exist_ok=True)
    (timeout_target / "partial.tmp").write_text("leftover", encoding="utf-8")
    with pytest.raises(RepositoryNetworkError, match="timed out"):
        timeout_fetcher.clone_repository("https://github.com/octocat/slow.git", timeout_target)
    assert timed_proc.killed is True
    assert not timeout_target.exists()

    # Output cap overflow kills runaway process
    overflow_proc = DummyProc(returncode=0, stderr=b"x" * 80_000, stay_running=True)
    cap_fetcher = GitHubRepositoryFetcher(
        max_repo_size_mb=50,
        popen_fn=lambda *_args, **_kwargs: overflow_proc,
        git_executable="git",
    )
    with pytest.raises(RepositoryNetworkError, match="safety cap"):
        cap_fetcher.clone_repository("https://github.com/octocat/noisy.git", tmp_path / "noisy")
    assert overflow_proc.killed is True


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # Treat zombie children (defunct until reaped by init) cleanly
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.exists():
        content = stat_path.read_text(encoding="utf-8", errors="ignore")
        rparen = content.rfind(")")
        if rparen != -1 and len(content) > rparen + 2 and content[rparen + 2] == "Z":
            return False
    return True


def test_clone_repository_real_subprocess_timeout_terminates_cleanly(tmp_path: Path) -> None:
    """Real parent+grandchild process tree exceeds timeout, gets terminated, and cleans up."""
    import time

    child_pid_file = tmp_path / "grandchild.pid"
    parent_script = (
        "import pathlib, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(child_pid_file)!r}).write_text(str(child.pid), encoding='utf-8')\n"
        "time.sleep(60)\n"
    )

    def spawn_tree(_cmd, **kwargs):
        return subprocess.Popen([sys.executable, "-c", parent_script], **kwargs)

    fetcher = GitHubRepositoryFetcher(
        max_repo_size_mb=50,
        clone_timeout_seconds=1,
        popen_fn=spawn_tree,
        git_executable="git",
    )
    target = tmp_path / "hanging_clone"
    target.mkdir(parents=True, exist_ok=True)
    with pytest.raises(RepositoryNetworkError, match="timed out"):
        fetcher.clone_repository("https://github.com/octocat/hang.git", target)
    assert not target.exists()

    assert child_pid_file.exists(), "Parent process did not spawn tracked grandchild before timeout"
    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    for _ in range(40):
        if not _is_pid_running(child_pid):
            break
        time.sleep(0.05)
    assert not _is_pid_running(child_pid), f"Grandchild PID {child_pid} survived process-tree kill"


def test_clone_repository_rejects_redirects_bad_urls_and_sanitizes_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rejects HTTP redirects, unvalidated clone URLs/branches, and scrubs credentials."""
    fetcher = GitHubRepositoryFetcher(max_repo_size_mb=50)
    parsed = validate_github_url("https://github.com/octocat/redirected")
    _patch_httpx_client(
        monkeypatch,
        lambda _req: httpx.Response(301, headers={"location": "https://evil.example"}),
    )
    with pytest.raises(RepositoryNotFoundOrPrivateError):
        fetcher.fetch_metadata(parsed)

    with pytest.raises(InvalidRepositoryURLError):
        fetcher.clone_repository("file:///C:/repos/evil", tmp_path / "out")

    with pytest.raises(InvalidRepositoryURLError):
        fetcher.clone_repository(
            "https://github.com/octocat/hello.git",
            tmp_path / "out",
            branch="--upload-pack=evil",
        )

    assert sanitize_error_message("fatal: https://user:ghp_secret123@github.com/a/b") == (
        "fatal: https://***@github.com/a/b"
    )
