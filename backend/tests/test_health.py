"""Tests for the health endpoint and FastAPI application bootstrap."""

from datetime import datetime

from fastapi.testclient import TestClient


def test_health_endpoint_returns_ok(client: TestClient) -> None:
    """GET /api/health returns HTTP 200 and valid metadata."""
    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "RepoMind"
    assert payload["version"] == "0.1.0"
    assert payload["environment"] == "test"
    assert isinstance(payload["python_version"], str)
    assert len(payload["python_version"]) > 0
    parsed_timestamp = datetime.fromisoformat(payload["timestamp"])
    assert parsed_timestamp.tzinfo is not None


def test_openapi_schema_includes_health_route(client: TestClient) -> None:
    """OpenAPI schema is generated and includes GET /api/health."""
    response = client.get("/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "RepoMind"
    assert "/api/health" in schema["paths"]
    assert "get" in schema["paths"]["/api/health"]


def test_unknown_route_returns_404(client: TestClient) -> None:
    """Unknown API paths return HTTP 404."""
    response = client.get("/api/nonexistent-endpoint")

    assert response.status_code == 404
