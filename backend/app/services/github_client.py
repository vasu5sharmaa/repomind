"""GitHub metadata inspection and safe shallow cloning via GitPython."""

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx
from git import GitCommandError, GitError, Repo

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

_CREDENTIAL_IN_URL_RE = re.compile(r"(https?://)[^/@\s]+@")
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


def sanitize_error_message(message: str) -> str:
    """Strip any embedded URL credentials and truncate overly long tool output."""
    cleaned = _CREDENTIAL_IN_URL_RE.sub(r"\1***@", message)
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


class GitHubRepositoryFetcher:
    """Safe unauthenticated GitHub metadata checker and shallow GitPython cloner."""

    def __init__(
        self,
        *,
        max_repo_size_mb: int,
        request_timeout_seconds: float = 15.0,
        clone_timeout_seconds: int = 90,
    ) -> None:
        self.max_repo_size_mb = max_repo_size_mb
        self.request_timeout_seconds = request_timeout_seconds
        self.clone_timeout_seconds = clone_timeout_seconds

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

    def clone_repository(
        self,
        clone_url: str,
        target_dir: Path,
        *,
        branch: str | None = None,
    ) -> None:
        """Shallow-clone a validated GitHub HTTPS repository with strict Git isolation."""
        try:
            validated = validate_github_url(clone_url)
        except InvalidRepositoryURLError as exc:
            raise InvalidRepositoryURLError(
                f"Refusing to clone unvalidated repository URL: {exc}"
            ) from exc

        safe_branch = validate_branch_name(branch)
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        git_env = _build_isolated_git_env()

        clone_kwargs: dict[str, object] = {
            "depth": 1,
            "env": git_env,
        }
        if os.name != "nt":
            clone_kwargs["kill_after_timeout"] = self.clone_timeout_seconds
        if safe_branch:
            clone_kwargs["branch"] = safe_branch

        repo: Repo | None = None
        try:
            repo = Repo.clone_from(validated.clone_url, str(target_dir), **clone_kwargs)
        except GitCommandError as exc:
            stderr_clean = sanitize_error_message(exc.stderr or str(exc))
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
                ) from exc
            raise RepositoryNetworkError(
                f"Failed to clone repository '{validated.canonical_url}': {stderr_clean}"
            ) from exc
        except (GitError, OSError) as exc:
            raise RepositoryNetworkError(
                sanitize_error_message(
                    f"Git error while cloning '{validated.canonical_url}': {exc}"
                )
            ) from exc
        finally:
            if repo is not None:
                repo.close()
