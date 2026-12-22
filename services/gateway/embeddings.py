from __future__ import annotations

import asyncio
import hashlib
import math
from functools import lru_cache
from typing import Any

import numpy as np


@lru_cache(maxsize=2)
def _load_onnx_model(model_name: str) -> Any:
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=model_name)


class LocalEmbedder:
    """Local quantized ONNX embedder (paraphrase-multilingual-MiniLM-L12-v2, 384-dim, EN+HI)."""

    def __init__(
        self,
        model_name: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        strict: bool = False,
    ) -> None:
        self.model_name = model_name
        self.strict = strict
        self._model: Any = None
        self._init_attempted = False

    def _load(self) -> None:
        if self._init_attempted:
            return
        self._init_attempted = True
        try:
            self._model = _load_onnx_model(self.model_name)
        except Exception:
            if self.strict:
                raise
            self._model = None

    def embed_sync(self, text: str) -> list[float]:
        self._load()
        if self._model is not None:
            vecs = list(self._model.embed([f"query: {text}"]))
            arr = vecs[0].astype(np.float32)
            norm = float(np.linalg.norm(arr))
            if norm > 0:
                arr = arr / norm
            return arr.tolist()

        # Deterministic 384-dim unit-vector fallback if ONNX weights are unavailable in offline unit tests
        vec = np.zeros(384, dtype=np.float32)
        for token in text.lower().split():
            h = int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=4).digest(), "little")
            vec[h % 384] += 1.0
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec = vec / norm
        else:
            vec[0] = 1.0
        return vec.tolist()

    async def embed(self, text: str) -> list[float]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.embed_sync, text)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
