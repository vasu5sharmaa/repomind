"""Root API router aggregating all feature route modules."""

from fastapi import APIRouter

from app.api.routes.architecture import router as architecture_router
from app.api.routes.code_analysis import router as code_analysis_router
from app.api.routes.health import router as health_router
from app.api.routes.qa import router as qa_router
from app.api.routes.repositories import router as repositories_router
from app.api.routes.search import router as search_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(repositories_router)
api_router.include_router(code_analysis_router)
api_router.include_router(search_router)
api_router.include_router(qa_router)
api_router.include_router(architecture_router)
