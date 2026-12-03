"""Unit tests for GitHub HTTPS URL validation and normalization."""

import pytest

from app.core.exceptions import InvalidRepositoryURLError
from app.services.url_validator import validate_branch_name, validate_github_url


@pytest.mark.parametrize(
    ("raw_url", "expected_owner", "expected_name"),
    [
        ("https://github.com/fastapi/fastapi", "fastapi", "fastapi"),
        ("https://github.com/fastapi/fastapi/", "fastapi", "fastapi"),
        ("https://github.com/fastapi/fastapi.git", "fastapi", "fastapi"),
        ("  https://GITHUB.COM/pallets/flask.git  ", "pallets", "flask"),
        ("https://github.com/org-1/my_repo.v2", "org-1", "my_repo.v2"),
    ],
)
def test_valid_github_https_urls(raw_url: str, expected_owner: str, expected_name: str) -> None:
    """Valid public GitHub HTTPS URLs normalize to canonical and clone URLs."""
    parsed = validate_github_url(raw_url)
    assert parsed.owner == expected_owner
    assert parsed.name == expected_name
    assert parsed.canonical_url == f"https://github.com/{expected_owner}/{expected_name}"
    assert parsed.clone_url == f"https://github.com/{expected_owner}/{expected_name}.git"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "http://github.com/fastapi/fastapi",
        "git@github.com:fastapi/fastapi.git",
        "ssh://git@github.com/fastapi/fastapi.git",
        "file:///C:/repos/sample",
        "https://gitlab.com/fastapi/fastapi",
        "https://127.0.0.1/fastapi/fastapi",
        "https://localhost/fastapi/fastapi",
        "https://user:token@github.com/fastapi/fastapi",
        "https://token@github.com/fastapi/fastapi",
        "https://github.com:8443/fastapi/fastapi",
        "https://github.com/fastapi/fastapi?tab=readme",
        "https://github.com/fastapi/fastapi#readme",
        "https://github.com/fastapi",
        "https://github.com/fastapi/fastapi/tree/main",
        "https://github.com/fastapi/..%2fsecret",
        "https://github.com/fastapi/..",
        "https://github.com/-badowner/repo",
        "https://github.com/owner\\repo",
    ],
)
def test_invalid_or_unsafe_urls_are_rejected(bad_url: str) -> None:
    """Malformed, non-HTTPS, non-GitHub, credentialed, or traversal URLs raise errors."""
    with pytest.raises(InvalidRepositoryURLError):
        validate_github_url(bad_url)


@pytest.mark.parametrize(
    "valid_branch",
    [None, "main", "feature/auth-v2", "release_1.0.2"],
)
def test_valid_branch_names(valid_branch: str | None) -> None:
    """Valid Git branch names pass validation cleanly."""
    assert validate_branch_name(valid_branch) == valid_branch


@pytest.mark.parametrize(
    "bad_branch",
    [
        "",
        "   ",
        "--upload-pack=evil",
        "-c",
        "main..dev",
        "feature//bad",
        "main@{1}",
        "main.lock",
        "bad branch",
        "feat\\slash",
    ],
)
def test_unsafe_branch_names_are_rejected(bad_branch: str) -> None:
    """Option-injection and invalid Git ref branch names are rejected."""
    with pytest.raises(InvalidRepositoryURLError):
        validate_branch_name(bad_branch)
