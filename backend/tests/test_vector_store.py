"""Unit tests for FAISS IndexFlatIP persistence, reload, corruption checks, and exact filtering."""

import json
import math
from pathlib import Path

import pytest

faiss = pytest.importorskip("faiss")

from app.core.exceptions import IndexCorruptError, RepositorySecurityError  # noqa: E402
from app.embeddings.vector_store import FaissVectorStore  # noqa: E402


def _unit_vec(
    primary_idx: int,
    secondary_idx: int | None = None,
    weight: float = 0.3,
) -> list[float]:
    vec = [0.0] * 384
    vec[primary_idx] = 1.0
    if secondary_idx is not None:
        vec[secondary_idx] = weight
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


def test_faiss_build_persist_reload_and_exact_filtered_search(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Builds IndexFlatIP, persists & reloads from disk, and verifies exact filtered search."""
    store = FaissVectorStore(indexes_dir=tmp_path / "indexes", max_cached_indexes=2)
    vectors = [
        _unit_vec(0),          # 0: exact match to query
        _unit_vec(1, 0, 0.5),  # 1: partial match
        _unit_vec(2, 0, 0.2),  # 2: weaker match
        _unit_vec(3),          # 3: orthogonal
    ]

    artifacts = store.build_and_validate_generation(
        repository_id="repo-1",
        generation_id="gen-1",
        parse_run_id="parse-1",
        repo_fingerprint="fp-1",
        embedding_model="sentence-transformers/all-MiniLM-L6-v2",
        dimension=384,
        vectors=vectors,
    )
    assert artifacts.vector_count == 4
    assert artifacts.index_file.is_file()
    assert artifacts.manifest_file.is_file()

    # Reload via fresh store instance to prove disk persistence
    reloaded_store = FaissVectorStore(indexes_dir=tmp_path / "indexes")
    loaded_idx = reloaded_store.load_validated_index(
        gen_dir=artifacts.generation_dir,
        expected_sha256=artifacts.index_sha256,
        expected_dimension=384,
        expected_count=4,
    )

    query = _unit_vec(0)
    unfiltered = reloaded_store.search(index=loaded_idx, query_vector=query, top_k=3)
    assert [m.vector_id for m in unfiltered] == [0, 1, 2]
    assert math.isclose(unfiltered[0].score, 1.0, rel_tol=1e-5, abs_tol=1e-5)

    # Filtered search excluding vector_id=0 via IDSelectorBatch
    filtered = reloaded_store.search(
        index=loaded_idx,
        query_vector=query,
        top_k=2,
        allowed_vector_ids=[1, 2, 3],
    )
    assert [m.vector_id for m in filtered] == [1, 2]

    # Verify exact vector-reconstruction fallback produces identical exact ranking
    monkeypatch.setattr(
        faiss,
        "SearchParameters",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("selector disabled")),
    )
    fallback_filtered = reloaded_store.search(
        index=loaded_idx,
        query_vector=query,
        top_k=2,
        allowed_vector_ids=[1, 2, 3],
    )
    assert [m.vector_id for m in fallback_filtered] == [1, 2]
    assert math.isclose(fallback_filtered[0].score, filtered[0].score, rel_tol=1e-6)


def test_faiss_detects_corrupt_or_missing_index(tmp_path: Path) -> None:
    """Missing or tampered index.faiss / manifest.json raises IndexCorruptError."""
    store = FaissVectorStore(indexes_dir=tmp_path / "indexes")
    artifacts = store.build_and_validate_generation(
        repository_id="repo-1",
        generation_id="gen-1",
        parse_run_id=None,
        repo_fingerprint="fp",
        embedding_model="test/model",
        dimension=384,
        vectors=[_unit_vec(5)],
    )

    # Corrupt index file bytes
    artifacts.index_file.write_bytes(b"corrupted-faiss-bytes")
    with pytest.raises(IndexCorruptError):
        store.load_validated_index(
            gen_dir=artifacts.generation_dir,
            expected_sha256=artifacts.index_sha256,
            expected_dimension=384,
            expected_count=1,
        )

    # Missing file
    artifacts.index_file.unlink()
    with pytest.raises(IndexCorruptError):
        store.load_validated_index(
            gen_dir=artifacts.generation_dir,
            expected_sha256=artifacts.index_sha256,
            expected_dimension=384,
            expected_count=1,
        )

    # Corrupt manifest
    artifacts2 = store.build_and_validate_generation(
        repository_id="repo-1",
        generation_id="gen-2",
        parse_run_id=None,
        repo_fingerprint="fp",
        embedding_model="test/model",
        dimension=384,
        vectors=[_unit_vec(5)],
    )
    artifacts2.manifest_file.write_text(json.dumps({"dimension": 999}), encoding="utf-8")
    store.invalidate_generation(artifacts2.generation_dir)
    with pytest.raises(IndexCorruptError):
        store._validate_files_on_disk(
            gen_dir=artifacts2.generation_dir,
            expected_sha256=artifacts2.index_sha256,
            expected_dimension=384,
            expected_count=1,
        )


def test_manifest_validation_cached_corruption_missing_checksum_and_id_mismatch(
    tmp_path: Path,
) -> None:
    """Validates manifest/checksum/containment before cache hits and checks ID matches."""
    store = FaissVectorStore(indexes_dir=tmp_path / "indexes")
    artifacts = store.build_and_validate_generation(
        repository_id="repo-1",
        generation_id="gen-1",
        parse_run_id=None,
        repo_fingerprint="fp-1",
        embedding_model="test/model",
        dimension=384,
        vectors=[_unit_vec(1)],
    )

    # Warm in-memory cache first
    cached = store.load_validated_index(
        gen_dir=artifacts.generation_dir,
        expected_sha256=artifacts.index_sha256,
        expected_dimension=384,
        expected_count=1,
        expected_repository_id="repo-1",
        expected_generation_id="gen-1",
    )
    assert cached.ntotal == 1
    assert len(store._index_cache) == 1

    # Missing expected_sha256 must always be rejected
    with pytest.raises(IndexCorruptError):
        store.load_validated_index(
            gen_dir=artifacts.generation_dir,
            expected_sha256="",
            expected_dimension=384,
            expected_count=1,
            expected_repository_id="repo-1",
            expected_generation_id="gen-1",
        )
    assert len(store._index_cache) == 0

    # Re-warm cache, then tamper manifest.json -> rejected even though index was cached
    store.load_validated_index(
        gen_dir=artifacts.generation_dir,
        expected_sha256=artifacts.index_sha256,
        expected_dimension=384,
        expected_count=1,
        expected_repository_id="repo-1",
        expected_generation_id="gen-1",
    )
    assert len(store._index_cache) == 1

    # Mismatched repository_id in manifest
    payload = json.loads(artifacts.manifest_file.read_text(encoding="utf-8"))
    bad_repo_payload = {**payload, "repository_id": "other-repo"}
    artifacts.manifest_file.write_text(json.dumps(bad_repo_payload), encoding="utf-8")
    with pytest.raises(IndexCorruptError, match="repository_id"):
        store.load_validated_index(
            gen_dir=artifacts.generation_dir,
            expected_sha256=artifacts.index_sha256,
            expected_dimension=384,
            expected_count=1,
            expected_repository_id="repo-1",
            expected_generation_id="gen-1",
        )
    assert len(store._index_cache) == 0

    # Mismatched generation_id in manifest
    bad_gen_payload = {**payload, "generation_id": "other-gen"}
    artifacts.manifest_file.write_text(json.dumps(bad_gen_payload), encoding="utf-8")
    with pytest.raises(IndexCorruptError, match="generation_id"):
        store.load_validated_index(
            gen_dir=artifacts.generation_dir,
            expected_sha256=artifacts.index_sha256,
            expected_dimension=384,
            expected_count=1,
            expected_repository_id="repo-1",
            expected_generation_id="gen-1",
        )

    # Missing required key / truncated JSON
    missing_key_payload = {k: v for k, v in payload.items() if k != "embedding_model"}
    artifacts.manifest_file.write_text(json.dumps(missing_key_payload), encoding="utf-8")
    with pytest.raises(IndexCorruptError):
        store.load_validated_index(
            gen_dir=artifacts.generation_dir,
            expected_sha256=artifacts.index_sha256,
            expected_dimension=384,
            expected_count=1,
            expected_repository_id="repo-1",
            expected_generation_id="gen-1",
        )

    artifacts.manifest_file.write_text("{truncated", encoding="utf-8")
    with pytest.raises(IndexCorruptError):
        store.load_validated_index(
            gen_dir=artifacts.generation_dir,
            expected_sha256=artifacts.index_sha256,
            expected_dimension=384,
            expected_count=1,
            expected_repository_id="repo-1",
            expected_generation_id="gen-1",
        )

    # Path outside indexes_dir must be rejected
    outside_dir = tmp_path / "outside_gen"
    outside_dir.mkdir()
    with pytest.raises(RepositorySecurityError):
        store.load_validated_index(
            gen_dir=outside_dir,
            expected_sha256=artifacts.index_sha256,
            expected_dimension=384,
            expected_count=1,
        )


def test_faiss_lru_cache_eviction(tmp_path: Path) -> None:
    """_index_cache retains at most max_cached_indexes entries in LRU order."""
    store = FaissVectorStore(indexes_dir=tmp_path / "indexes", max_cached_indexes=2)
    built = [
        store.build_and_validate_generation(
            repository_id="repo-1",
            generation_id=f"gen-{i}",
            parse_run_id=None,
            repo_fingerprint=f"fp-{i}",
            embedding_model="test/model",
            dimension=384,
            vectors=[_unit_vec(i)],
        )
        for i in range(3)
    ]

    for art in built[:2]:
        store.load_validated_index(
            gen_dir=art.generation_dir,
            expected_sha256=art.index_sha256,
            expected_dimension=384,
            expected_count=1,
        )
    assert len(store._index_cache) == 2

    # Touch gen-0 so gen-1 becomes least recently used
    store.load_validated_index(
        gen_dir=built[0].generation_dir,
        expected_sha256=built[0].index_sha256,
        expected_dimension=384,
        expected_count=1,
    )
    # Loading gen-2 must evict gen-1
    store.load_validated_index(
        gen_dir=built[2].generation_dir,
        expected_sha256=built[2].index_sha256,
        expected_dimension=384,
        expected_count=1,
    )
    assert len(store._index_cache) == 2
    cached_dirs = {key[0] for key in store._index_cache}
    assert str(built[0].generation_dir.resolve()) in cached_dirs
    assert str(built[2].generation_dir.resolve()) in cached_dirs
    assert str(built[1].generation_dir.resolve()) not in cached_dirs
