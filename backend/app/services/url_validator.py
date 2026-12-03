"""Validation and normalization for public GitHub HTTPS repository URLs and refs."""

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from app.core.exceptions import InvalidRepositoryURLError

_GITHUB_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_GIT_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


@dataclass(frozen=True, slots=True)
class ParsedGitHubRepo:
    """Normalized representation of a validated public GitHub repository URL."""

    owner: str
    name: str
    canonical_url: str
    clone_url: str


def validate_branch_name(branch: str | None) -> str | None:
    """Validate an optional Git branch or tag name to prevent Git option injection."""
    if branch is None:
        return None
    stripped = branch.strip()
    if not stripped:
        raise InvalidRepositoryURLError("Branch name must not be empty when provided.")
    if len(stripped) > 120:
        raise InvalidRepositoryURLError("Branch name exceeds maximum length of 120 characters.")
    if stripped.startswith("-") or stripped.startswith("/") or stripped.endswith("/"):
        raise InvalidRepositoryURLError("Branch name contains invalid leading or trailing tokens.")
    if ".." in stripped or "//" in stripped or "@{" in stripped or stripped.endswith(".lock"):
        raise InvalidRepositoryURLError("Branch name contains unsafe Git ref sequences.")
    if not _GIT_BRANCH_RE.match(stripped):
        raise InvalidRepositoryURLError("Branch name contains unsupported characters.")
    return stripped


def validate_github_url(raw_url: str) -> ParsedGitHubRepo:
    """Validate and normalize a public GitHub HTTPS repository URL.

    Rejects:
    - Empty or malformed URLs
    - Non-HTTPS schemes (http, ssh, git, file, SCP-style git@github.com:...)
    - Embedded credentials (user:pass@github.com)
    - Non-github.com hosts or custom ports
    - Query strings, fragments, backslashes, or path traversal sequences
    - Nested subpaths beyond /<owner>/<repo>[.git]
    """
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise InvalidRepositoryURLError("Repository URL must not be empty.")

    candidate = raw_url.strip()

    if "\\" in candidate or any(ord(ch) < 32 for ch in candidate):
        raise InvalidRepositoryURLError("Repository URL contains invalid characters.")

    if candidate.startswith("git@"):
        raise InvalidRepositoryURLError(
            "SSH Git URLs are not supported; provide an HTTPS GitHub URL."
        )

    parsed = urlsplit(candidate)

    if parsed.scheme.lower() != "https":
        raise InvalidRepositoryURLError("Only HTTPS GitHub repository URLs are supported.")

    if parsed.username is not None or parsed.password is not None:
        raise InvalidRepositoryURLError("Repository URL must not contain embedded credentials.")

    if parsed.port is not None:
        raise InvalidRepositoryURLError(
            "Custom ports are not supported for GitHub repository URLs."
        )

    hostname = (parsed.hostname or "").lower()
    if hostname != "github.com":
        raise InvalidRepositoryURLError(
            f"Unsupported host '{hostname or 'unknown'}'. "
            "Only public github.com URLs are supported."
        )

    if parsed.query or parsed.fragment:
        raise InvalidRepositoryURLError(
            "Repository URL must not include query parameters or fragments."
        )

    decoded_path = unquote(parsed.path)
    if ".." in decoded_path or "\\" in decoded_path:
        raise InvalidRepositoryURLError("Repository URL contains unsafe path traversal segments.")

    segments = [segment for segment in parsed.path.split("/") if segment]
    if len(segments) != 2:
        raise InvalidRepositoryURLError(
            "Repository URL must follow the format https://github.com/<owner>/<repository>."
        )

    owner, raw_repo = segments
    repo_name = raw_repo[:-4] if raw_repo.endswith(".git") else raw_repo

    if not _GITHUB_OWNER_RE.match(owner):
        raise InvalidRepositoryURLError(f"Invalid GitHub owner name: '{owner}'.")

    if repo_name in {"", ".", ".."} or len(repo_name) > 100 or not _GITHUB_REPO_RE.match(repo_name):
        raise InvalidRepositoryURLError(f"Invalid GitHub repository name: '{raw_repo}'.")

    canonical_url = f"https://github.com/{owner}/{repo_name}"
    clone_url = f"{canonical_url}.git"
    return ParsedGitHubRepo(
        owner=owner,
        name=repo_name,
        canonical_url=canonical_url,
        clone_url=clone_url,
    )
