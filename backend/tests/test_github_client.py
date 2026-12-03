"""Unit tests for GitHubRepositoryFetcher metadata checks and GitPython clone options."""

import os
from pathlib import Path

import httpx
import pytest
from git import GitCommandError, Repo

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
    """Verifies safe Git flags (depth=1, symlinks=false, no prompt) and repo.close()."""
    captured: dict[str, object] = {}
    closed = {"called": False}

    class DummyRepo:
        def close(self) -> None:
            closed["called"] = True

    def fake_clone_from(url: str, to_path: str, **kwargs):
        captured["url"] = url
        captured["to_path"] = to_path
        captured["kwargs"] = kwargs
        return DummyRepo()

    monkeypatch.setattr(Repo, "clone_from", staticmethod(fake_clone_from))
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "malicious_cmd")
    fetcher = GitHubRepositoryFetcher(max_repo_size_mb=50)
    target = tmp_path / "cloned"
    fetcher.clone_repository("https://github.com/octocat/hello.git", target, branch="main")

    assert closed["called"] is True
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["depth"] == 1
    assert kwargs["branch"] == "main"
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

    def failing_clone(*_args, **_kwargs):
        raise GitCommandError("clone", 128, stderr="Authentication failed for repo")

    monkeypatch.setattr(Repo, "clone_from", staticmethod(failing_clone))
    with pytest.raises(RepositoryNotFoundOrPrivateError):
        fetcher.clone_repository("https://github.com/octocat/private.git", target)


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
