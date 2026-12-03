"""Unit tests for lazy thread-safe CPU embedding provider and deterministic fake embedder."""

import math
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.core import config as config_mod
from app.core.exceptions import EmbeddingModelError
from app.embeddings.embedder import LocalSentenceTransformerProvider


class FakeDeterministicEmbedder:
    """Offline deterministic 384-dim L2-normalized embedder for unit tests."""

    model_name = "fake/all-MiniLM-L6-v2"
    dimension = 384

    def embed_texts(self, texts, *, batch_size=None):
        vectors = []
        for text in texts:
            vec = [0.0] * self.dimension
            for token in text.lower().split():
                idx = sum(ord(ch) for ch in token) % self.dimension
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


def test_fake_embedder_dimensions_and_normalization() -> None:
    """Embeddings match 384 dimensions and unit L2 norm."""
    embedder = FakeDeterministicEmbedder()
    vecs = embedder.embed_texts(["def verify_jwt_token(token):", "SELECT * FROM users"])
    assert len(vecs) == 2
    assert all(len(v) == 384 for v in vecs)
    for v in vecs:
        norm = math.sqrt(sum(x * x for x in v))
        assert math.isclose(norm, 1.0, rel_tol=1e-6, abs_tol=1e-6)


def test_local_provider_lazy_thread_safe_singleton_and_batching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Model loads lazily once across threads on CPU and respects batch_size=16."""
    load_calls: list[dict[str, object]] = []
    encode_batches: list[int] = []

    class DummyArray:
        def __init__(self, rows: list[list[float]]) -> None:
            self._rows = rows
            self.ndim = 2
            self.shape = (len(rows), 384)

        def tolist(self) -> list[list[float]]:
            return self._rows

    class DummyModel:
        def __init__(self, model_name: str, **kwargs) -> None:
            load_calls.append({"model_name": model_name, **kwargs})

        def encode(self, batch, **kwargs):
            encode_batches.append(len(batch))
            assert kwargs["normalize_embeddings"] is True
            assert kwargs["batch_size"] == 16
            return DummyArray([[1.0] + [0.0] * 383 for _ in batch])

    fake_st_mod = types.ModuleType("sentence_transformers")
    fake_st_mod.SentenceTransformer = DummyModel  # type: ignore[attr-defined]
    fake_np_mod = types.ModuleType("numpy")
    fake_np_mod.float32 = "float32"  # type: ignore[attr-defined]
    fake_np_mod.asarray = lambda arr, dtype=None: arr  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_st_mod)
    monkeypatch.setitem(sys.modules, "numpy", fake_np_mod)

    provider = LocalSentenceTransformerProvider(default_batch_size=16)
    # Construction must not load the model
    assert load_calls == []
    assert provider.embed_texts([]) == []
    assert load_calls == []

    # Concurrent calls only instantiate the model once on CPU
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda i: provider.embed_texts([f"chunk {i} item {j}" for j in range(10)]),
                range(4),
            )
        )

    assert len(load_calls) == 1
    assert load_calls[0]["device"] == "cpu"
    assert all(len(r) == 10 for r in results)
    assert encode_batches == [10, 10, 10, 10]

    # Larger input splits into batches of 16
    encode_batches.clear()
    out = provider.embed_texts([f"item {i}" for i in range(35)])
    assert len(out) == 35
    assert encode_batches == [16, 16, 3]


def test_local_provider_raises_503_when_load_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """Model load failures raise EmbeddingModelError cleanly."""
    fake_st_mod = types.ModuleType("sentence_transformers")

    def broken_loader(*_args, **_kwargs):
        raise OSError("model cache missing offline")

    fake_st_mod.SentenceTransformer = broken_loader  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_st_mod)

    provider = LocalSentenceTransformerProvider()
    with pytest.raises(EmbeddingModelError, match="Failed to load embedding model"):
        provider.embed_texts(["hello"])


def test_local_provider_sanitizes_credentials_in_error_messages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Model download/proxy errors strip URL credentials before raising EmbeddingModelError."""
    fake_st_mod = types.ModuleType("sentence_transformers")

    def auth_error_loader(*_args, **_kwargs):
        raise RuntimeError(
            "Proxy failed at https://alice:super_secret_pw@proxy.corp:8080/models"
        )

    fake_st_mod.SentenceTransformer = auth_error_loader  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_st_mod)

    provider = LocalSentenceTransformerProvider()
    with pytest.raises(EmbeddingModelError) as exc_info:
        provider.embed_texts(["hello"])
    msg = str(exc_info.value)
    assert "super_secret_pw" not in msg
    assert "alice:" not in msg
    assert "https://***@" in msg


def test_settings_default_data_dir_avoids_mnt_c_on_wsl2(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """WSL2 defaults storage to $HOME/.local/share/repomind/data while Windows keeps ./data."""
    monkeypatch.delenv("REPOMIND_DATA_DIR", raising=False)
    monkeypatch.setattr(config_mod.Path, "home", classmethod(lambda _cls: tmp_path))

    monkeypatch.setattr(config_mod, "_is_wsl_environment", lambda: True)
    wsl_settings = config_mod.Settings(_env_file=None)
    assert wsl_settings.data_dir == tmp_path / ".local" / "share" / "repomind" / "data"
    assert not str(wsl_settings.indexes_dir).startswith("/mnt/c")

    monkeypatch.setattr(config_mod, "_is_wsl_environment", lambda: False)
    win_settings = config_mod.Settings(_env_file=None)
    assert win_settings.data_dir == Path("./data")
