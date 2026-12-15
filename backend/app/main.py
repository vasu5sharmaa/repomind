"""FastAPI application entrypoint, ASGI body-size enforcement, and startup recovery."""

import logging
import re
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.router import api_router
from app.core.concurrency import HeavyJobLimiter
from app.core.config import Settings, get_settings
from app.core.exceptions import RepoMindError
from app.core.logging import configure_logging
from app.database.session import create_db_engine, create_session_factory, init_db
from app.embeddings.embedder import EmbeddingProvider
from app.embeddings.vector_store import FaissVectorStore
from app.rag.llm_provider import LlmAnswerProvider
from app.rag.retriever import CodeRetriever
from app.services.architecture_analysis_service import (
    ArchitectureAnalysisService,
    recover_interrupted_analysis_runs,
)
from app.services.indexing_service import recover_interrupted_index_generations
from app.services.ingestion_service import (
    RepositoryIngestionService,
    recover_interrupted_repositories,
)

logger = logging.getLogger(__name__)

_ASCII_DIGITS_RE = re.compile(r"^[0-9]+$")
_MAX_CONTENT_LENGTH_DIGITS = 20
_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
)


class _RequestBodyTooLargeError(HTTPException):
    """Raised when streamed request body bytes exceed max_request_body_bytes."""

    def __init__(self) -> None:
        super().__init__(
            status_code=413,
            detail="Request payload exceeds maximum allowed size.",
        )


class _InvalidRequestFramingError(HTTPException):
    """Raised when Content-Length or Transfer-Encoding framing is invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(status_code=400, detail=message)
        self.message = message


def _parse_and_validate_framing(
    raw_headers: Iterable[tuple[bytes, bytes]],
    *,
    max_body_bytes: int,
) -> int | None:
    """Validate ASGI header framing and return declared Content-Length when present."""
    cl_values: list[bytes] = []
    te_tokens: list[str] = []

    for name, value in raw_headers:
        lower_name = name.lower()
        if lower_name == b"content-length":
            cl_values.append(value)
        elif lower_name == b"transfer-encoding":
            raw_te = value.decode("latin-1").strip()
            if not raw_te:
                raise _InvalidRequestFramingError("Invalid empty Transfer-Encoding header.")
            for part in raw_te.split(","):
                token = part.strip().lower()
                if not token:
                    raise _InvalidRequestFramingError("Invalid Transfer-Encoding header.")
                te_tokens.append(token)

    if len(cl_values) > 1:
        raise _InvalidRequestFramingError("Duplicate or conflicting Content-Length headers.")

    if te_tokens and te_tokens != ["chunked"]:
        raise _InvalidRequestFramingError("Unsupported Transfer-Encoding header.")

    declared_length: int | None = None
    if len(cl_values) == 1:
        raw_cl = cl_values[0].decode("latin-1").strip()
        if not _ASCII_DIGITS_RE.fullmatch(raw_cl):
            raise _InvalidRequestFramingError("Invalid Content-Length header.")
        # Prevent Python >4300-digit integer conversion ValueError DoS before int(raw_cl)
        if len(raw_cl) > _MAX_CONTENT_LENGTH_DIGITS:
            declared_length = max_body_bytes + 1
        else:
            declared_length = int(raw_cl)

    if declared_length is not None and te_tokens:
        raise _InvalidRequestFramingError(
            "Conflicting Content-Length and Transfer-Encoding headers."
        )

    return declared_length


class RequestHardeningMiddleware:
    """Pure ASGI middleware enforcing streamed body limits, framing checks, and security headers."""

    def __init__(self, app: ASGIApp, *, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        try:
            declared_length = _parse_and_validate_framing(
                scope.get("headers", ()),
                max_body_bytes=self.max_body_bytes,
            )
        except _InvalidRequestFramingError as exc:
            resp = JSONResponse(
                status_code=400,
                content={"detail": exc.message, "error_code": "invalid_content_length"},
            )
            await self._send_json_with_headers(resp, scope, receive, send)
            return

        if declared_length is not None and declared_length > self.max_body_bytes:
            resp = JSONResponse(
                status_code=413,
                content={
                    "detail": "Request payload exceeds maximum allowed size.",
                    "error_code": "request_too_large",
                },
            )
            await self._send_json_with_headers(resp, scope, receive, send)
            return

        received_bytes = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message.get("type") == "http.request":
                body = message.get("body", b"")
                received_bytes += len(body)
                if received_bytes > self.max_body_bytes:
                    raise _RequestBodyTooLargeError()
                if declared_length is not None and received_bytes > declared_length:
                    raise _InvalidRequestFramingError(
                        "Request body exceeds declared Content-Length."
                    )
                if (
                    declared_length is not None
                    and not message.get("more_body", False)
                    and received_bytes != declared_length
                ):
                    raise _InvalidRequestFramingError(
                        "Request body length does not match declared Content-Length."
                    )
            return message

        async def send_with_security_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = list(message.get("headers", ()))
                existing_names = {name.lower() for name, _ in headers}
                for sec_name, sec_value in _SECURITY_HEADERS:
                    if sec_name not in existing_names:
                        headers.append((sec_name, sec_value))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, limited_receive, send_with_security_headers)
        except _RequestBodyTooLargeError:
            if response_started:
                raise
            resp = JSONResponse(
                status_code=413,
                content={
                    "detail": "Request payload exceeds maximum allowed size.",
                    "error_code": "request_too_large",
                },
            )
            await self._send_json_with_headers(resp, scope, receive, send)
        except _InvalidRequestFramingError as exc:
            if response_started:
                raise
            resp = JSONResponse(
                status_code=400,
                content={"detail": exc.message, "error_code": "invalid_content_length"},
            )
            await self._send_json_with_headers(resp, scope, receive, send)
        except Exception as exc:
            if response_started:
                raise
            logger.exception("Unhandled backend exception: %s", type(exc).__name__)
            resp = JSONResponse(
                status_code=500,
                content={
                    "detail": "Internal server error.",
                    "error_code": "internal_server_error",
                },
            )
            await self._send_json_with_headers(resp, scope, receive, send)

    async def _send_json_with_headers(
        self,
        response: JSONResponse,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        for name_bytes, value_bytes in _SECURITY_HEADERS:
            header_name = name_bytes.decode("latin-1")
            if header_name not in response.headers:
                response.headers[header_name] = value_bytes.decode("latin-1")
        await response(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Handle application startup and shutdown lifecycle events."""
    settings: Settings = app.state.settings
    logger.info(
        "Starting %s v%s in %s mode",
        settings.app_name,
        settings.app_version,
        settings.environment,
    )
    yield
    logger.info("Shutting down %s", settings.app_name)
    app.state.db_engine.dispose()


def create_app(
    settings: Settings | None = None,
    *,
    ingestion_service: RepositoryIngestionService | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    code_retriever: CodeRetriever | None = None,
    llm_provider: LlmAnswerProvider | None = None,
    architecture_analysis_service: ArchitectureAnalysisService | None = None,
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    resolved_settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(resolved_settings.resolved_database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    # Recover interrupted ingestions, index builds, and abandoned analyses safely on boot
    with session_factory() as db:
        recover_interrupted_repositories(db, resolved_settings)
        recover_interrupted_index_generations(db, resolved_settings)
        recover_interrupted_analysis_runs(db, resolved_settings)

    application = FastAPI(
        title=resolved_settings.app_name,
        description="RepoMind — AI-Powered GitHub Repository Intelligence Engine.",
        version=resolved_settings.app_version,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.db_engine = engine
    application.state.session_factory = session_factory
    application.state.heavy_job_limiter = HeavyJobLimiter(
        max_concurrent=resolved_settings.max_concurrent_heavy_jobs
    )
    application.state.vector_store = FaissVectorStore(
        indexes_dir=resolved_settings.indexes_dir,
        max_cached_indexes=resolved_settings.max_loaded_faiss_indexes,
    )
    if ingestion_service is not None:
        if ingestion_service.vector_store is None:
            ingestion_service.vector_store = application.state.vector_store
        if getattr(ingestion_service, "job_limiter", None) is None:
            ingestion_service.job_limiter = application.state.heavy_job_limiter
        application.state.ingestion_service = ingestion_service
    if embedding_provider is not None:
        application.state.embedding_provider = embedding_provider
    if code_retriever is not None:
        application.state.code_retriever = code_retriever
    if llm_provider is not None:
        application.state.llm_provider = llm_provider
    if architecture_analysis_service is not None:
        if getattr(architecture_analysis_service, "job_limiter", None) is None:
            architecture_analysis_service.job_limiter = application.state.heavy_job_limiter
        application.state.architecture_analysis_service = architecture_analysis_service

    # Register RequestHardeningMiddleware before CORSMiddleware so CORS wraps 400/413 responses
    application.add_middleware(
        RequestHardeningMiddleware,
        max_body_bytes=resolved_settings.max_request_body_bytes,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(_RequestBodyTooLargeError)
    async def request_too_large_handler(
        _request: Request,
        _exc: _RequestBodyTooLargeError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=413,
            content={
                "detail": "Request payload exceeds maximum allowed size.",
                "error_code": "request_too_large",
            },
        )

    @application.exception_handler(_InvalidRequestFramingError)
    async def invalid_framing_handler(
        _request: Request,
        exc: _InvalidRequestFramingError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "detail": exc.message,
                "error_code": "invalid_content_length",
            },
        )

    @application.exception_handler(RepoMindError)
    async def repomind_exception_handler(_request: Request, exc: RepoMindError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.message,
                "error_code": exc.error_code,
            },
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled backend exception: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Internal server error.",
                "error_code": "internal_server_error",
            },
        )

    application.include_router(api_router, prefix=resolved_settings.api_prefix)
    return application


app = create_app()
