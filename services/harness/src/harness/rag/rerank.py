"""Cross-encoder reranking for vector retrieval candidates.

Uses fastembed's ONNX-runtime cross-encoder (CPU, no torch) to rescore
query-document pairs. The model is lazy-loaded once per process and cached.
Reranking is fail-open: any model/loading error yields the original vector
ordering rather than failing the request — retrieval must never hard-depend
on an optional quality layer.
"""

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

_ENCODER_CACHE: dict[str, Any] = {}


def _load_encoder(model_name: str) -> Any:
    if model_name not in _ENCODER_CACHE:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        # Cap inference threads: onnxruntime sizes pools by host CPU count and
        # ignores cgroup limits, which exhausts the container pid budget.
        try:
            _ENCODER_CACHE[model_name] = TextCrossEncoder(model_name=model_name, threads=2)
        except TypeError:
            _ENCODER_CACHE[model_name] = TextCrossEncoder(model_name=model_name)
    return _ENCODER_CACHE[model_name]


def _score_pairs(model_name: str, query: str, texts: list[str]) -> list[float]:
    encoder = _load_encoder(model_name)
    return [float(score) for score in encoder.rerank(query, texts)]


async def rerank_hits(
    query: str,
    hits: list[Any],
    *,
    model_name: str,
    correlation_id: str | None = None,
) -> list[Any] | None:
    """Return hits reordered by cross-encoder score with rerank_score attached.

    ``hits`` items need ``.text`` and ``.metadata`` attributes (VectorSearchHit
    shape). Returns None when reranking is unavailable so callers can fall back
    to the original vector ordering.
    """
    if len(hits) < 2:
        return hits
    try:
        scores = await asyncio.wait_for(
            asyncio.to_thread(_score_pairs, model_name, query, [hit.text or "" for hit in hits]),
            timeout=30,
        )
    except Exception:
        logger.warning(
            "reranker unavailable; using vector ordering",
            extra={"structured_fields": {"correlation_id": correlation_id}},
        )
        return None
    updated = []
    for hit, score in zip(hits, scores):
        metadata = dict(hit.metadata or {})
        metadata["rerank_score"] = round(score, 6)
        # Contracts are frozen models; copy rather than mutate.
        updated.append(hit.model_copy(update={"metadata": metadata}))
    updated.sort(key=lambda hit: hit.metadata.get("rerank_score", 0.0), reverse=True)
    return updated
