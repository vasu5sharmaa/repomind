"""Shared Pytest fixtures for RepoMind backend tests."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Provide isolated test settings without reading local .env overrides."""
    return Settings(
        environment="test",
        log_level="WARNING",
    )


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    """Provide a FastAPI TestClient wired with test settings."""
    app = create_app(settings=test_settings)
    with TestClient(app) as test_client:
        yield test_client
