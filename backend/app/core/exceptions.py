"""Domain-specific exceptions mapped to structured HTTP error responses."""


class RepoMindError(Exception):
    """Base exception for application-level errors."""

    status_code: int = 400
    error_code: str = "repomind_error"

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code


class InvalidRepositoryURLError(RepoMindError):
    """Raised when a supplied GitHub repository URL is invalid or unsupported."""

    status_code = 422
    error_code = "invalid_repository_url"


class RepositoryNotFoundOrPrivateError(RepoMindError):
    """Raised when a remote GitHub repository does not exist or is private."""

    status_code = 404
    error_code = "repository_not_accessible"


class RepositoryLimitExceededError(RepoMindError):
    """Raised when a repository exceeds size or file count limits."""

    status_code = 413
    error_code = "repository_limit_exceeded"


class RepositorySecurityError(RepoMindError):
    """Raised when unsafe paths or symlink escapes are detected."""

    status_code = 400
    error_code = "repository_security_violation"


class RepositoryNetworkError(RepoMindError):
    """Raised when GitHub or git network operations fail."""

    status_code = 502
    error_code = "repository_network_error"


class RepositoryNotFoundError(RepoMindError):
    """Raised when an analyzed repository ID is not found in the database."""

    status_code = 404
    error_code = "repository_not_found"


class RepositoryConflictError(RepoMindError):
    """Raised when an ingestion for the same repository is already in progress."""

    status_code = 409
    error_code = "repository_already_in_progress"


class RepositoryNotParsedError(RepoMindError):
    """Raised when code-analysis endpoints are queried before parsing has run."""

    status_code = 409
    error_code = "repository_not_parsed"


class RepositoryNotIndexedError(RepoMindError):
    """Raised when semantic search is called before the repository has been indexed."""

    status_code = 409
    error_code = "repository_not_indexed"


class IndexStaleError(RepoMindError):
    """Raised when the active vector index no longer matches current parse/files."""

    status_code = 409
    error_code = "index_stale"


class IndexCorruptError(RepoMindError):
    """Raised when an active FAISS index fails integrity or checksum validation."""

    status_code = 409
    error_code = "index_corrupt"


class IndexingConflictError(RepoMindError):
    """Raised when another indexing build is already running for the repository."""

    status_code = 409
    error_code = "indexing_in_progress"


class EmbeddingModelError(RepoMindError):
    """Raised when the local embedding model or ML dependencies cannot be loaded."""

    status_code = 503
    error_code = "embedding_model_unavailable"


class InvalidLlmEndpointError(RepoMindError):
    """Raised when a configured LLM endpoint violates local-only security policies."""

    status_code = 400
    error_code = "invalid_llm_endpoint"


class QaSessionNotFoundError(RepoMindError):
    """Raised when a QA session ID is missing or belongs to another repository."""

    status_code = 404
    error_code = "qa_session_not_found"


class QaSessionConflictError(RepoMindError):
    """Raised when concurrent requests update the same QA session simultaneously."""

    status_code = 409
    error_code = "qa_session_conflict"


class RagRetrievalError(RepoMindError):
    """Raised when RAG retrieval or citation verification cannot proceed safely."""

    status_code = 409
    error_code = "rag_retrieval_error"


class LlmProviderError(RepoMindError):
    """Raised when an optional local LLM provider fails or returns invalid output."""

    status_code = 503
    error_code = "llm_provider_unavailable"


class RepositoryNotAnalyzedError(RepoMindError):
    """Raised when M6 architecture or analysis results are requested before analysis runs."""

    status_code = 409
    error_code = "repository_not_analyzed"


class AnalysisConflictError(RepoMindError):
    """Raised when another static analysis run is already pending or running."""

    status_code = 409
    error_code = "analysis_in_progress"


class AnalysisStaleError(RepoMindError):
    """Raised when the active static analysis run no longer matches repository state."""

    status_code = 409
    error_code = "analysis_stale"


class AnalysisExecutionError(RepoMindError):
    """Raised when static analysis execution fails unexpectedly."""

    status_code = 500
    error_code = "analysis_execution_failed"


class InvalidGraphViewError(RepoMindError):
    """Raised when an architecture graph query violates view or bound constraints."""

    status_code = 422
    error_code = "invalid_graph_view"


class RepositoryFileNotFoundError(RepoMindError):
    """Raised when a requested file does not exist in the repository's scanned inventory."""

    status_code = 404
    error_code = "repository_file_not_found"


class SourceFileStaleError(RepoMindError):
    """Raised when on-disk file content no longer matches the recorded scanned SHA-256."""

    status_code = 409
    error_code = "source_file_stale"


class UnsupportedSourceFileError(RepoMindError):
    """Raised when a file is binary, contains NUL bytes, or is not valid UTF-8 text."""

    status_code = 422
    error_code = "unsupported_source_file"


class ServiceBusyError(RepoMindError):
    """Raised when the single-process heavy-job concurrency budget is saturated."""

    status_code = 503
    error_code = "server_busy"
