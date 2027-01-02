import asyncio
import json
import math
import re
import uuid
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from pydantic import ValidationError

from harness.adapters.base import AdapterError
from harness.adapters.inference import InferenceAdapter
from harness.adapters.vector import VectorAdapter
from harness.contracts.v1.inference import EmbeddingRequest
from harness.contracts.v1.vector import (
    VectorCollectionStatus,
    VectorDeleteRequest,
    VectorDeleteResponse,
    VectorSearchHit,
    VectorSearchRequest,
    VectorSearchResponse,
    VectorUpsertRequest,
    VectorUpsertResponse,
)
from harness.logging import current_correlation_id

_SAFE_CORRELATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
_RETRYABLE_STATUSES = {408, 429}
_MAX_METADATA_BYTES = 16384


class QdrantVectorError(AdapterError):
    """The Qdrant vector adapter failed or returned an invalid response."""


class QdrantVectorAdapter(VectorAdapter):
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        collection: str,
        distance: str,
        inference_adapter: InferenceAdapter,
        timeout: httpx.Timeout,
        max_retries: int,
        retry_backoff_ms: int,
        correlation_id_header: str,
        client: httpx.AsyncClient | None = None,
        rerank_enabled: bool = False,
        rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2",
        rerank_candidate_multiplier: int = 4,
    ) -> None:
        self._validate_base_url(base_url)
        if not api_key.strip():
            raise ValueError("api_key must be non-empty")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,127}", collection):
            raise ValueError("collection must be a safe Qdrant collection name")
        if distance not in {"Cosine", "Euclid", "Dot", "Manhattan"}:
            raise ValueError("distance must be a supported Qdrant metric")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if retry_backoff_ms < 0:
            raise ValueError("retry_backoff_ms must be non-negative")

        self.api_key = api_key
        self.collection = collection
        self.distance = distance
        self.inference_adapter = inference_adapter
        self.max_retries = max_retries
        self.retry_backoff_ms = retry_backoff_ms
        self.correlation_id_header = correlation_id_header
        self.rerank_enabled = rerank_enabled
        self.rerank_model = rerank_model
        self.rerank_candidate_multiplier = max(1, min(10, rerank_candidate_multiplier))
        self._client = client or httpx.AsyncClient(base_url=base_url, timeout=timeout)
        self._owns_client = client is None

    @staticmethod
    def _validate_base_url(base_url: str) -> None:
        try:
            parts = urlsplit(base_url)
            parts.port
        except ValueError as exc:
            raise ValueError("qdrant base URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("qdrant base URL must be an absolute http or https URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("qdrant base URL must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("qdrant base URL must not contain a query string or fragment")

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _effective_correlation_id(self, supplied: str | None) -> str:
        correlation_id = supplied or current_correlation_id()
        if correlation_id == "-":
            correlation_id = str(uuid.uuid4())
        if not _SAFE_CORRELATION_ID.fullmatch(correlation_id):
            raise QdrantVectorError("correlation ID is not safe for outbound HTTP headers")
        return correlation_id

    async def _retry_delay(self, failed_attempt: int) -> None:
        delay_ms = self.retry_backoff_ms * (2**failed_attempt)
        if delay_ms:
            await asyncio.sleep(delay_ms / 1000)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        correlation_id: str,
        payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        allow_not_found: bool = False,
    ) -> dict[str, Any] | None:
        headers = {"api-key": self.api_key, self.correlation_id_header: correlation_id}
        for attempt in range(self.max_retries + 1):
            try:
                response = await self._client.request(method, path, json=payload, params=params, headers=headers)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise QdrantVectorError(f"qdrant transport error after {attempt + 1} attempt(s)") from exc
                await self._retry_delay(attempt)
                continue

            if response.status_code == 404 and allow_not_found:
                return None
            if response.status_code < 400:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise QdrantVectorError("qdrant returned malformed JSON") from exc
                if not isinstance(data, dict):
                    raise QdrantVectorError("qdrant returned a non-object JSON response")
                return data

            retryable = response.status_code in _RETRYABLE_STATUSES or response.status_code >= 500
            if retryable and attempt < self.max_retries:
                await self._retry_delay(attempt)
                continue
            raise QdrantVectorError(f"qdrant returned HTTP {response.status_code}")

        raise QdrantVectorError("qdrant retry loop exited unexpectedly")

    @staticmethod
    def _validate_embeddings(embeddings: list[list[float]], expected_count: int) -> int:
        if len(embeddings) != expected_count:
            raise QdrantVectorError("embedding count does not match input count")
        if not embeddings or not embeddings[0]:
            raise QdrantVectorError("embeddings must be non-empty")
        dimensions = len(embeddings[0])
        for vector in embeddings:
            if len(vector) != dimensions:
                raise QdrantVectorError("embedding dimensions are inconsistent")
            if any(not isinstance(value, int | float) or isinstance(value, bool) or not math.isfinite(value) for value in vector):
                raise QdrantVectorError("embedding values must be finite numbers")
        return dimensions

    @staticmethod
    def _normalized_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
        try:
            encoded = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise QdrantVectorError("document metadata must be JSON serializable") from exc
        if len(encoded) > _MAX_METADATA_BYTES:
            raise QdrantVectorError("document metadata exceeds 16384 bytes")
        decoded = json.loads(encoded)
        if not isinstance(decoded, dict):
            raise QdrantVectorError("document metadata must normalize to an object")
        return decoded

    def _collection_path(self, collection: str) -> str:
        return f"/collections/{quote(collection, safe='')}"

    def _resolve_collection(self, requested: str | None) -> str:
        collection = requested or self.collection
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,127}", collection):
            raise QdrantVectorError("collection must be a safe Qdrant collection name")
        return collection

    async def _ensure_collection(self, collection: str, dimensions: int, correlation_id: str) -> None:
        existing = await self._request_json("GET", self._collection_path(collection), correlation_id=correlation_id, allow_not_found=True)
        if existing is None:
            await self._request_json(
                "PUT",
                self._collection_path(collection),
                correlation_id=correlation_id,
                payload={
                    "vectors": {"size": dimensions, "distance": self.distance, "on_disk": True},
                    "quantization_config": {"scalar": {"type": "int8", "quantile": 0.99, "always_ram": True}},
                },
            )
            return

        try:
            vectors = existing["result"]["config"]["params"]["vectors"]
            existing_size = int(vectors["size"])
            existing_distance = str(vectors["distance"])
        except (KeyError, TypeError, ValueError) as exc:
            raise QdrantVectorError("qdrant collection response is missing vector configuration") from exc
        if existing_size != dimensions or existing_distance != self.distance:
            raise QdrantVectorError("qdrant collection vector configuration does not match inferred embeddings")

    async def _embed(self, inputs: list[str], correlation_id: str) -> tuple[list[list[float]], int | None]:
        response = await self.inference_adapter.embed(EmbeddingRequest(inputs=inputs, correlation_id=correlation_id))
        return response.embeddings, response.load_duration_ms

    async def upsert_texts(self, request: VectorUpsertRequest) -> VectorUpsertResponse:
        correlation_id = self._effective_correlation_id(request.correlation_id)
        collection = self._resolve_collection(request.collection)
        inputs = [document.text for document in request.documents]
        normalized_metadata = [self._normalized_metadata(document.metadata) for document in request.documents]
        if any("text" in metadata for metadata in normalized_metadata):
            raise QdrantVectorError("document metadata key 'text' is reserved")
        embeddings, _embedding_load_ms = await self._embed(inputs, correlation_id)
        dimensions = self._validate_embeddings(embeddings, len(inputs))
        await self._ensure_collection(collection, dimensions, correlation_id)

        ids: list[str] = []
        points: list[dict[str, Any]] = []
        for document, vector, metadata in zip(request.documents, embeddings, normalized_metadata, strict=True):
            point_id = str(document.id or uuid.uuid4())
            ids.append(point_id)
            points.append(
                {
                    "id": point_id,
                    "vector": vector,
                    "payload": {
                        "text": document.text,
                        **metadata,
                    },
                }
            )

        data = await self._request_json(
            "PUT",
            f"{self._collection_path(collection)}/points",
            correlation_id=correlation_id,
            payload={"points": points},
            params={"wait": "true"},
        )
        result = data.get("result") if data else None
        if not isinstance(result, dict) or result.get("status") != "completed":
            raise QdrantVectorError("qdrant upsert response was not completed")
        try:
            return VectorUpsertResponse(
                collection=collection,
                upserted_count=len(points),
                ids=ids,
                correlation_id=correlation_id,
            )
        except ValidationError as exc:
            raise QdrantVectorError("qdrant upsert response failed contract validation") from exc

    async def search_text(self, request: VectorSearchRequest) -> VectorSearchResponse:
        correlation_id = self._effective_correlation_id(request.correlation_id)
        collection = self._resolve_collection(request.collection)
        embeddings, embedding_load_ms = await self._embed([request.query], correlation_id)
        self._validate_embeddings(embeddings, 1)
        fetch_limit = request.limit
        if self.rerank_enabled:
            fetch_limit = min(100, request.limit * self.rerank_candidate_multiplier)
        payload: dict[str, Any] = {
            "vector": embeddings[0],
            "limit": fetch_limit,
            "with_payload": True,
            "with_vector": False,
        }
        if request.score_threshold is not None:
            payload["score_threshold"] = request.score_threshold

        data = await self._request_json(
            "POST",
            f"{self._collection_path(collection)}/points/search",
            correlation_id=correlation_id,
            payload=payload,
        )
        raw_hits = data.get("result") if data else None
        if not isinstance(raw_hits, list):
            raise QdrantVectorError("qdrant search response is missing result list")

        hits: list[VectorSearchHit] = []
        try:
            for raw in raw_hits:
                if not isinstance(raw, dict):
                    raise ValueError("hit is not an object")
                point_id = raw["id"]
                score = raw["score"]
                payload_obj = raw.get("payload") or {}
                if not isinstance(payload_obj, dict):
                    raise ValueError("hit payload is not an object")
                metadata = {key: value for key, value in payload_obj.items() if key != "text"}
                hits.append(
                    VectorSearchHit(
                        id=str(point_id),
                        score=float(score),
                        text=str(payload_obj.get("text") or ""),
                        metadata=metadata,
                    )
                )
            if self.rerank_enabled:
                from harness.rag.rerank import rerank_hits

                reranked = await rerank_hits(request.query, hits, model_name=self.rerank_model, correlation_id=correlation_id)
                if reranked is not None:
                    hits = reranked[: request.limit]
            return VectorSearchResponse(collection=collection, hits=hits, embedding_load_duration_ms=embedding_load_ms, correlation_id=correlation_id)
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise QdrantVectorError("qdrant search response failed contract validation") from exc


    @staticmethod
    def _validate_point_ids(ids: list[str]) -> None:
        if not 1 <= len(ids) <= 128:
            raise QdrantVectorError("point id batches must contain between 1 and 128 IDs")
        if any(not isinstance(point_id, str) or not point_id or len(point_id) > 128 for point_id in ids):
            raise QdrantVectorError("point IDs must be non-empty bounded strings")

    @staticmethod
    def _completed_delete_response(collection: str, data: dict[str, Any] | None, correlation_id: str) -> VectorDeleteResponse:
        result = data.get("result") if data else None
        if not isinstance(result, dict) or result.get("status") != "completed":
            raise QdrantVectorError("qdrant delete response was not completed")
        try:
            return VectorDeleteResponse(collection=collection, status="completed", correlation_id=correlation_id)
        except ValidationError as exc:
            raise QdrantVectorError("qdrant delete response failed contract validation") from exc

    async def list_collections(self, correlation_id: str | None = None) -> list[str]:
        correlation_id = self._effective_correlation_id(correlation_id)
        data = await self._request_json("GET", "/collections", correlation_id=correlation_id)
        result = data.get("result") if data else None
        if not isinstance(result, dict) or not isinstance(result.get("collections"), list):
            raise QdrantVectorError("qdrant collections response is malformed")
        return [str(item.get("name")) for item in result["collections"] if isinstance(item, dict) and item.get("name")]

    async def collection_status(self, correlation_id: str | None = None, collection: str | None = None) -> VectorCollectionStatus:
        effective_correlation_id = self._effective_correlation_id(correlation_id)
        collection = self._resolve_collection(collection)
        data = await self._request_json(
            "GET",
            self._collection_path(collection),
            correlation_id=effective_correlation_id,
            allow_not_found=True,
        )
        if data is None:
            return VectorCollectionStatus(
                collection=collection,
                exists=False,
                points_count=None,
                vector_size=None,
                distance=None,
                correlation_id=effective_correlation_id,
            )

        try:
            result = data["result"]
            vectors = result["config"]["params"]["vectors"]
            vector_size = int(vectors["size"])
            distance = str(vectors["distance"])
        except (KeyError, TypeError, ValueError) as exc:
            raise QdrantVectorError("qdrant collection status response is missing vector configuration") from exc
        points_count = result.get("points_count")
        if points_count is not None and (not isinstance(points_count, int) or isinstance(points_count, bool) or points_count < 0):
            raise QdrantVectorError("qdrant collection status response has invalid points_count")
        return VectorCollectionStatus(
            collection=collection,
            exists=True,
            points_count=points_count,
            vector_size=vector_size,
            distance=distance,
            correlation_id=effective_correlation_id,
        )

    async def get_point_payloads(self, ids: list[str], correlation_id: str | None = None, collection: str | None = None) -> dict[str, dict[str, Any]]:
        self._validate_point_ids(ids)
        effective_correlation_id = self._effective_correlation_id(correlation_id)
        collection = self._resolve_collection(collection)
        data = await self._request_json(
            "POST",
            f"{self._collection_path(collection)}/points",
            correlation_id=effective_correlation_id,
            payload={"ids": ids, "with_payload": True, "with_vector": False},
            allow_not_found=True,
        )
        if data is None:
            return {}
        result = data.get("result")
        if not isinstance(result, list):
            raise QdrantVectorError("qdrant point retrieval response is missing result list")
        payloads: dict[str, dict[str, Any]] = {}
        for item in result:
            if not isinstance(item, dict):
                raise QdrantVectorError("qdrant point retrieval result is not an object")
            point_id = str(item.get("id") or "")
            payload = item.get("payload") or {}
            if not point_id or not isinstance(payload, dict):
                raise QdrantVectorError("qdrant point retrieval result is missing ID or payload object")
            payloads[point_id] = payload
        return payloads

    async def delete_point_ids(self, ids: list[str], correlation_id: str | None = None, collection: str | None = None) -> VectorDeleteResponse:
        effective_correlation_id = self._effective_correlation_id(correlation_id)
        collection = self._resolve_collection(collection)
        if not ids:
            return VectorDeleteResponse(collection=collection, status="completed", correlation_id=effective_correlation_id)
        self._validate_point_ids(ids)
        data = await self._request_json(
            "POST",
            f"{self._collection_path(collection)}/points/delete",
            correlation_id=effective_correlation_id,
            payload={"points": ids},
            params={"wait": "true"},
        )
        return self._completed_delete_response(collection, data, effective_correlation_id)

    async def delete_by_metadata(self, request: VectorDeleteRequest) -> VectorDeleteResponse:
        correlation_id = self._effective_correlation_id(request.correlation_id)
        collection = self._resolve_collection(request.collection)
        must = []
        for key, value in sorted(request.selector.items()):
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", key):
                raise QdrantVectorError("metadata selector keys are not safe")
            if len(value) > 1024:
                raise QdrantVectorError("metadata selector values exceed 1024 characters")
            must.append({"key": key, "match": {"value": value}})
        data = await self._request_json(
            "POST",
            f"{self._collection_path(collection)}/points/delete",
            correlation_id=correlation_id,
            payload={"filter": {"must": must}},
            params={"wait": "true"},
            allow_not_found=True,
        )
        if data is None:
            return VectorDeleteResponse(status="completed", collection=collection, correlation_id=correlation_id)
        return self._completed_delete_response(collection, data, correlation_id)
