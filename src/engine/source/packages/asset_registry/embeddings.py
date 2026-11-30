from __future__ import annotations

from typing import Protocol

import numpy as np  # type: ignore[import-not-found]


class EmbeddingProvider(Protocol):
    @property
    def dimension(self) -> int: ...

    @property
    def model_name(self) -> str: ...

    def encode_passages(self, values: list[str]) -> np.ndarray: ...

    def encode_queries(self, values: list[str]) -> np.ndarray: ...


class E5EmbeddingProvider:
    def __init__(
        self,
        model_name: str = "intfloat/multilingual-e5-small",
        *,
        device: str | None = None,
        batch_size: int = 128,
    ) -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore[import-not-found]
        except ImportError as error:
            raise RuntimeError(
                "sentence-transformers is required; install robothousegen[asset-index]"
            ) from error
        self._model_name = model_name
        self._model = SentenceTransformer(model_name, device=device)
        self._batch_size = batch_size
        dimension_method = getattr(
            self._model,
            "get_embedding_dimension",
            self._model.get_sentence_embedding_dimension,
        )
        self._dimension = int(dimension_method())

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def model_name(self) -> str:
        return self._model_name

    def _encode(self, values: list[str], prefix: str) -> np.ndarray:
        if not values:
            return np.empty((0, self.dimension), dtype=np.float32)
        vectors = self._model.encode(
            [f"{prefix}: {value}" for value in values],
            batch_size=self._batch_size,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=len(values) > self._batch_size,
        )
        return np.asarray(vectors, dtype=np.float32)

    def encode_passages(self, values: list[str]) -> np.ndarray:
        return self._encode(values, "passage")

    def encode_queries(self, values: list[str]) -> np.ndarray:
        return self._encode(values, "query")
