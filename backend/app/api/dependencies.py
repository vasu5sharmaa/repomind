"""Shared FastAPI route dependencies."""

from fastapi import Request

from app.core.config import Settings


def get_app_settings(request: Request) -> Settings:
    """Return the Settings instance attached to the active FastAPI app."""
    return request.app.state.settings
