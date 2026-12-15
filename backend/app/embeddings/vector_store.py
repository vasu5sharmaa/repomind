"""Generation-scoped FAISS IndexFlatIP persistence, validation, and exact filtered search."""

import hashlib
import json
import logging
import os
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from app.core.exceptions import (
    EmbeddingModelError,
    IndexCorruptError,
    RepositorySecurityError,
)
from app.services.file_scanner import _is_reparse_or_symlink
from app.services.source_content_service import _WINDOWS_RESERVED_DEVICE_NAMES

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SearchMatch:
    """Ranked vector match returned by FAISS similarity search."""

    vector_id: int
    score: float


@dataclass(frozen=True, slots=True)
class BuiltGenerationArtifacts:
    """Validated on-disk FAISS generation metadata prior to DB activation."""

    generation_dir: Path
    index_file: Path
    manifest_file: Path
    index_sha256: str
    vector_count: int
    dimension: int


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def _import_faiss_and_numpy():
    try:
        import faiss
        import numpy as np
    except ImportError as exc:
        raise EmbeddingModelError(
            "FAISS CPU / NumPy dependencies are not installed in this environment."
        ) from exc
    return faiss, np


class FaissVectorStore:
    """Manages immutable IndexFlatIP generation files with LRU caching and exact search."""

    def __init__(self, *, indexes_dir: Path, max_cached_indexes: int = 4) -> None:
        self._configured_indexes_dir = Path(indexes_dir)
        self.indexes_dir = self._configured_indexes_dir.resolve()
        self.max_cached_indexes = max(1, max_cached_indexes)
        self._cache_lock = threading.Lock()
        self._index_cache: OrderedDict[tuple[str, str], object] = OrderedDict()

    @staticmethod
    def _validate_storage_segment(value: str, *, label: str) -> str:
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or value in {".", ".."}
            or "/" in value
            or "\\" in value
            or ":" in value
            or "\x00" in value
            or any(ord(ch) < 32 for ch in value)
            or value.endswith(".")
            or value.endswith(" ")
        ):
            raise RepositorySecurityError(f"Unsafe {label} identifier rejected.")
        normalized_stem = unicodedata.normalize("NFKC", value.split(".", 1)[0])
        base_stem = normalized_stem.strip().rstrip(".").upper()
        if base_stem in _WINDOWS_RESERVED_DEVICE_NAMES:
            raise RepositorySecurityError(f"Reserved device name rejected for {label}.")
        return value

    def _reject_reparse_or_symlink_ancestors(self, *paths: Path) -> None:
        if _is_reparse_or_symlink(self._configured_indexes_dir):
            raise RepositorySecurityError("Symlink or junction detected at indexes root.")
        for path in paths:
            if _is_reparse_or_symlink(path):
                raise RepositorySecurityError("Symlink or junction detected in index storage path.")

    def generation_dir_for(self, repository_id: str, generation_id: str) -> Path:
        """Return a validated, repository-isolated generation directory path."""
        safe_repo_id = self._validate_storage_segment(repository_id, label="repository_id")
        safe_gen_id = self._validate_storage_segment(generation_id, label="generation_id")
        raw_repo_dir = self._configured_indexes_dir / safe_repo_id
        raw_gens_dir = raw_repo_dir / "generations"
        raw_gen_dir = raw_gens_dir / safe_gen_id
        self._reject_reparse_or_symlink_ancestors(raw_repo_dir, raw_gens_dir, raw_gen_dir)

        candidate = (self.indexes_dir / safe_repo_id / "generations" / safe_gen_id).resolve()
        expected_parent = (self.indexes_dir / safe_repo_id / "generations").resolve()
        if not candidate.is_relative_to(expected_parent) or candidate == expected_parent:
            raise RepositorySecurityError("Generation directory escaped configured indexes root.")
        return candidate

    def repo_indexes_dir(self, repository_id: str) -> Path:
        """Return validated root index directory for a repository."""
        safe_repo_id = self._validate_storage_segment(repository_id, label="repository_id")
        raw_repo_dir = self._configured_indexes_dir / safe_repo_id
        self._reject_reparse_or_symlink_ancestors(raw_repo_dir)

        candidate = (self.indexes_dir / safe_repo_id).resolve()
        if not candidate.is_relative_to(self.indexes_dir) or candidate == self.indexes_dir:
            raise RepositorySecurityError("Repository index directory escaped indexes root.")
        return candidate

    def build_and_validate_generation(
        self,
        *,
        repository_id: str,
        generation_id: str,
        parse_run_id: str | None,
        repo_fingerprint: str,
        embedding_model: str,
        dimension: int,
        vectors: Sequence[Sequence[float]],
    ) -> BuiltGenerationArtifacts:
        """Build IndexFlatIP + manifest in staging generation dir and validate before activation."""
        faiss, np = _import_faiss_and_numpy()
        gen_dir = self.generation_dir_for(repository_id, generation_id)
        gen_dir.mkdir(parents=True, exist_ok=True)

        index_file = gen_dir / "index.faiss"
        manifest_file = gen_dir / "manifest.json"

        index = faiss.IndexFlatIP(dimension)
        vector_count = len(vectors)
        if vector_count > 0:
            arr = np.asarray(vectors, dtype=np.float32)
            if arr.ndim != 2 or arr.shape != (vector_count, dimension):
                raise IndexCorruptError(
                    f"Vector matrix shape {arr.shape} does not match ({vector_count}, {dimension})."
                )
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            zero_mask = norms.squeeze(axis=1) == 0.0
            if np.any(zero_mask):
                raise IndexCorruptError(
                    "Zero-norm embedding vector cannot be normalized for IP search."
                )
            arr = np.ascontiguousarray(arr / norms, dtype=np.float32)
            index.add(arr)

        index_tmp = gen_dir / f".index.{os.getpid()}.tmp"
        manifest_tmp = gen_dir / f".manifest.{os.getpid()}.tmp"
        faiss.write_index(index, str(index_tmp))
        os.replace(index_tmp, index_file)
        index_sha256 = _sha256_file(index_file)

        manifest_payload = {
            "generation_id": generation_id,
            "repository_id": repository_id,
            "parse_run_id": parse_run_id,
            "repo_fingerprint": repo_fingerprint,
            "embedding_model": embedding_model,
            "dimension": dimension,
            "vector_count": vector_count,
            "index_sha256": index_sha256,
        }
        manifest_tmp.write_text(json.dumps(manifest_payload, indent=2), encoding="utf-8")
        os.replace(manifest_tmp, manifest_file)

        # Pre-activation validation: re-read from disk and verify counts, dims, IDs, and manifest
        self._validate_files_on_disk(
            gen_dir=gen_dir,
            expected_sha256=index_sha256,
            expected_dimension=dimension,
            expected_count=vector_count,
            expected_repository_id=repository_id,
            expected_generation_id=generation_id,
        )

        return BuiltGenerationArtifacts(
            generation_dir=gen_dir,
            index_file=index_file,
            manifest_file=manifest_file,
            index_sha256=index_sha256,
            vector_count=vector_count,
            dimension=dimension,
        )

    def _validate_manifest_and_checksum(
        self,
        *,
        gen_dir: Path,
        expected_sha256: str,
        expected_dimension: int,
        expected_count: int,
        expected_repository_id: str | None = None,
        expected_generation_id: str | None = None,
    ) -> tuple[Path, Path, dict[str, object]]:
        """Verify containment, index checksum, and manifest schema/identity before any cache hit."""
        try:
            resolved_dir = gen_dir.resolve()
        except OSError as exc:
            raise IndexCorruptError("Generation index directory cannot be resolved.") from exc

        if not resolved_dir.is_relative_to(self.indexes_dir):
            self.invalidate_generation(gen_dir)
            raise RepositorySecurityError("Index directory escaped configured indexes root.")

        if not expected_sha256 or not expected_sha256.strip():
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("Active FAISS generation checksum is missing.")

        index_file = resolved_dir / "index.faiss"
        manifest_file = resolved_dir / "manifest.json"
        if not index_file.is_file() or not manifest_file.is_file():
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("Active FAISS index or manifest file is missing.")

        actual_sha = _sha256_file(index_file)
        if actual_sha != expected_sha256:
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("FAISS index checksum mismatch; index may be corrupted.")

        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("FAISS manifest file is unreadable or corrupt.") from exc

        if not isinstance(manifest, dict):
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("FAISS manifest must be a JSON object.")

        required_keys = {
            "generation_id",
            "repository_id",
            "parse_run_id",
            "repo_fingerprint",
            "embedding_model",
            "dimension",
            "vector_count",
            "index_sha256",
        }
        if not required_keys.issubset(manifest.keys()):
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("FAISS manifest is missing required metadata fields.")

        manifest_gen_id = manifest.get("generation_id")
        manifest_repo_id = manifest.get("repository_id")
        manifest_parse_run = manifest.get("parse_run_id")
        manifest_fp = manifest.get("repo_fingerprint")
        manifest_model = manifest.get("embedding_model")
        manifest_dim = manifest.get("dimension")
        manifest_count = manifest.get("vector_count")
        manifest_sha = manifest.get("index_sha256")

        if (
            not isinstance(manifest_gen_id, str)
            or not manifest_gen_id.strip()
            or not isinstance(manifest_repo_id, str)
            or not manifest_repo_id.strip()
            or (
                manifest_parse_run is not None
                and (not isinstance(manifest_parse_run, str) or not manifest_parse_run.strip())
            )
            or not isinstance(manifest_fp, str)
            or not manifest_fp.strip()
            or not isinstance(manifest_model, str)
            or not manifest_model.strip()
            or not isinstance(manifest_sha, str)
            or not manifest_sha.strip()
            or isinstance(manifest_dim, bool)
            or not isinstance(manifest_dim, int)
            or isinstance(manifest_count, bool)
            or not isinstance(manifest_count, int)
        ):
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("FAISS manifest contains invalid field types.")

        if (
            manifest_dim != expected_dimension
            or manifest_count != expected_count
            or manifest_sha != actual_sha
        ):
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("FAISS manifest metadata does not match index header.")

        if expected_repository_id is not None and manifest_repo_id != expected_repository_id:
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("FAISS manifest repository_id does not match database record.")

        if expected_generation_id is not None and manifest_gen_id != expected_generation_id:
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError("FAISS manifest generation_id does not match database record.")

        return resolved_dir, index_file, manifest

    def _validate_files_on_disk(
        self,
        *,
        gen_dir: Path,
        expected_sha256: str,
        expected_dimension: int,
        expected_count: int,
        expected_repository_id: str | None = None,
        expected_generation_id: str | None = None,
    ):
        resolved_dir, index_file, _manifest = self._validate_manifest_and_checksum(
            gen_dir=gen_dir,
            expected_sha256=expected_sha256,
            expected_dimension=expected_dimension,
            expected_count=expected_count,
            expected_repository_id=expected_repository_id,
            expected_generation_id=expected_generation_id,
        )
        faiss, _ = _import_faiss_and_numpy()

        try:
            index = faiss.read_index(str(index_file))
        except Exception as exc:
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError(f"Failed to read FAISS index file: {exc}") from exc

        if not index.is_trained or index.d != expected_dimension or index.ntotal != expected_count:
            self.invalidate_generation(resolved_dir)
            raise IndexCorruptError(
                f"FAISS index dimensions/count mismatch (d={index.d}, ntotal={index.ntotal})."
            )
        return index

    def load_validated_index(
        self,
        *,
        gen_dir: Path,
        expected_sha256: str,
        expected_dimension: int,
        expected_count: int,
        expected_repository_id: str | None = None,
        expected_generation_id: str | None = None,
    ):
        """Verify containment, checksum, and manifest before returning cached or loaded index."""
        resolved_dir, _index_file, _manifest = self._validate_manifest_and_checksum(
            gen_dir=gen_dir,
            expected_sha256=expected_sha256,
            expected_dimension=expected_dimension,
            expected_count=expected_count,
            expected_repository_id=expected_repository_id,
            expected_generation_id=expected_generation_id,
        )
        cache_key = (str(resolved_dir), expected_sha256)

        with self._cache_lock:
            cached = self._index_cache.get(cache_key)
            if cached is not None:
                self._index_cache.move_to_end(cache_key)
                return cached

        loaded = self._validate_files_on_disk(
            gen_dir=resolved_dir,
            expected_sha256=expected_sha256,
            expected_dimension=expected_dimension,
            expected_count=expected_count,
            expected_repository_id=expected_repository_id,
            expected_generation_id=expected_generation_id,
        )
        with self._cache_lock:
            self._index_cache[cache_key] = loaded
            self._index_cache.move_to_end(cache_key)
            while len(self._index_cache) > self.max_cached_indexes:
                self._index_cache.popitem(last=False)
        return loaded

    def search(
        self,
        *,
        index,
        query_vector: Sequence[float],
        top_k: int,
        allowed_vector_ids: Sequence[int] | None = None,
    ) -> list[SearchMatch]:
        """Execute exact cosine similarity top-K search with optional ID filtering."""
        faiss, np = _import_faiss_and_numpy()
        if index.ntotal == 0 or top_k <= 0:
            return []

        q_arr = np.asarray([query_vector], dtype=np.float32)
        if q_arr.shape != (1, index.d):
            raise IndexCorruptError(f"Query vector shape {q_arr.shape} != (1, {index.d}).")
        q_norm = float(np.linalg.norm(q_arr[0]))
        if q_norm == 0.0:
            return []
        q_arr = np.ascontiguousarray(q_arr / q_norm, dtype=np.float32)

        if allowed_vector_ids is None:
            k = min(top_k, int(index.ntotal))
            scores, ids = index.search(q_arr, k)
            return [
                SearchMatch(vector_id=int(vid), score=float(score))
                for score, vid in zip(scores[0], ids[0], strict=True)
                if int(vid) >= 0
            ]

        unique_allowed = sorted(
            {int(vid) for vid in allowed_vector_ids if 0 <= int(vid) < index.ntotal}
        )
        if not unique_allowed:
            return []

        k = min(top_k, len(unique_allowed))
        allowed_arr = np.asarray(unique_allowed, dtype=np.int64)

        # Prefer native FAISS IDSelectorBatch exact filtering when supported
        try:
            selector = faiss.IDSelectorBatch(allowed_arr)
            params = faiss.SearchParameters(sel=selector)
            scores, ids = index.search(q_arr, k, params=params)
            allowed_set = set(unique_allowed)
            matches = [
                SearchMatch(vector_id=int(vid), score=float(score))
                for score, vid in zip(scores[0], ids[0], strict=True)
                if int(vid) >= 0
            ]
            if all(m.vector_id in allowed_set for m in matches):
                return matches
        except (AttributeError, RuntimeError, TypeError, NotImplementedError) as exc:
            logger.debug("Falling back to exact vector reconstruction filtering: %s", exc)

        # Exact vector-reconstruction + NumPy subset scoring (never approximate over-fetch)
        reconstructed = np.vstack([index.reconstruct(vid) for vid in unique_allowed]).astype(
            np.float32
        )
        subset_scores = reconstructed @ q_arr[0]
        order = np.argsort(-subset_scores, kind="stable")[:k]
        return [
            SearchMatch(vector_id=unique_allowed[int(pos)], score=float(subset_scores[int(pos)]))
            for pos in order
        ]

    def invalidate_generation(self, gen_dir: Path | str) -> None:
        """Evict any cached index entries matching gen_dir."""
        target = str(Path(gen_dir).resolve())
        with self._cache_lock:
            keys = [k for k in self._index_cache if k[0] == target]
            for key in keys:
                self._index_cache.pop(key, None)

    def invalidate_repository(self, repository_id: str) -> None:
        """Evict all cached index entries belonging to repository_id."""
        repo_dir = self.repo_indexes_dir(repository_id)
        with self._cache_lock:
            keys = [k for k in self._index_cache if Path(k[0]).is_relative_to(repo_dir)]
            for key in keys:
                self._index_cache.pop(key, None)
