"""Lazy, thread-safe, CPU-only embedding provider abstraction."""

import logging
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from app.core.config import Settings
from app.core.exceptions import EmbeddingModelError
from app.services.github_client import sanitize_error_message

logger = logging.getLogger(__name__)


class EmbeddingProvider(Protocol):
    """Protocol for embedding backends (local MiniLM in production, fake in unit tests)."""

    model_name: str
    dimension: int

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        batch_size: int | None = None,
    ) -> list[list[float]]:
        """Encode a sequence of texts into L2-normalized float vectors."""


class LocalSentenceTransformerProvider:
    """Thread-safe lazy singleton wrapper around CPU-only SentenceTransformer."""

    def __init__(
        self,
        model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
        *,
        dimension: int = 384,
        default_batch_size: int = 16,
        cache_dir: Path | None = None,
    ) -> None:
        self.model_name = model_name
        self.dimension = dimension
        self.default_batch_size = max(1, default_batch_size)
        self.cache_dir = cache_dir
        self._lock = threading.Lock()
        self._model: object | None = None

    def _get_or_load_model(self):
        if self._model is not None:
            return self._model

        with self._lock:
            if self._model is not None:
                return self._model

            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise EmbeddingModelError(
                    "Local embedding dependencies (sentence-transformers / torch) are not "
                    "installed in this environment."
                ) from exc

            logger.info("Loading local CPU embedding model '%s'", self.model_name)
            kwargs: dict[str, object] = {"device": "cpu"}
            if self.cache_dir is not None:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                kwargs["cache_folder"] = str(self.cache_dir)

            try:
                model = SentenceTransformer(self.model_name, **kwargs)
            except Exception as exc:
                safe_err = sanitize_error_message(str(exc))
                raise EmbeddingModelError(
                    f"Failed to load embedding model '{self.model_name}': {safe_err}"
                ) from exc

            self._model = model
            return self._model

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        batch_size: int | None = None,
    ) -> list[list[float]]:
        """Encode texts in bounded CPU batches returning L2-normalized vectors."""
        if not texts:
            return []

        effective_batch = max(1, batch_size or self.default_batch_size)
        model = self._get_or_load_model()

        try:
            import numpy as np
        except ImportError as exc:
            raise EmbeddingModelError("NumPy is required for embedding encoding.") from exc

        all_rows: list[list[float]] = []
        try:
            for offset in range(0, len(texts), effective_batch):
                batch = list(texts[offset : offset + effective_batch])
                encoded = model.encode(
                    batch,
                    batch_size=effective_batch,
                    normalize_embeddings=True,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                )
                arr = np.asarray(encoded, dtype=np.float32)
                if arr.ndim != 2 or arr.shape[1] != self.dimension:
                    raise EmbeddingModelError(
                        f"Unexpected embedding shape {arr.shape}; expected (*, {self.dimension})."
                    )
                all_rows.extend(arr.tolist())
        except EmbeddingModelError:
            raise
        except Exception as exc:
            safe_err = sanitize_error_message(str(exc))
            raise EmbeddingModelError(f"CPU embedding inference failed: {safe_err}") from exc

        return all_rows


_PROVIDER_LOCK = threading.Lock()
_SHARED_PROVIDERS: dict[tuple[str, int, str | None], LocalSentenceTransformerProvider] = {}


def get_shared_embedding_provider(settings: Settings) -> LocalSentenceTransformerProvider:
    """Return a process-wide lazy thread-safe LocalSentenceTransformerProvider."""
    cache_key = str(settings.model_cache_dir.resolve()) if settings.model_cache_dir else None
    key = (settings.embedding_model_name, settings.embedding_dimension, cache_key)
    with _PROVIDER_LOCK:
        provider = _SHARED_PROVIDERS.get(key)
        if provider is None:
            provider = LocalSentenceTransformerProvider(
                model_name=settings.embedding_model_name,
                dimension=settings.embedding_dimension,
                default_batch_size=settings.embedding_batch_size,
                cache_dir=settings.model_cache_dir,
            )
            _SHARED_PROVIDERS[key] = provider
        return provider
