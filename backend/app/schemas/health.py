"""Pydantic schemas for service health responses."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Response payload for GET /api/health."""

    status: Literal["ok"] = Field(description="Overall service health state.")
    service: str = Field(description="Service name.")
    version: str = Field(description="Semantic application version.")
    environment: str = Field(description="Active runtime environment.")
    python_version: str = Field(description="Running Python interpreter version.")
    timestamp: datetime = Field(description="UTC timestamp of the health check.")
