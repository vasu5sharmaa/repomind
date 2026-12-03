"""Health check endpoint."""

import platform
from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from app.api.dependencies import get_app_settings
from app.core.config import Settings
from app.schemas.health import HealthResponse

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Check service health",
    description="Returns service readiness, version, and runtime environment metadata.",
)
def get_health(settings: Settings = Depends(get_app_settings)) -> HealthResponse:  # noqa: B008
    """Return current backend health metadata."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        python_version=platform.python_version(),
        timestamp=datetime.now(UTC),
    )
