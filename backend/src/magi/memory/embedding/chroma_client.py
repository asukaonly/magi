"""Access the external Chroma v2 HTTP API for Magi's vector indexes."""

from __future__ import annotations

import json
import math
import os
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, FiniteFloat

from ...config.memory_models import ChromaVectorSettings
from .projection import VectorProjectionOperation
from .remote_index import CurrentVectorRecords, RemoteVectorHit


class _RecordIds(BaseModel, strict=True):
    ids: list[str]


class _Vectors(_RecordIds):
    embeddings: list[list[FiniteFloat]]


class _HitMetadata(BaseModel):
    entity_id: str


class _QueryResult(BaseModel, strict=True):
    # Each search submits a single query vector.
    ids: tuple[list[str]]
    distances: tuple[list[Annotated[FiniteFloat, Field(ge=0)]]]
    metadatas: tuple[list[_HitMetadata]]


def _api_url(settings: ChromaVectorSettings) -> str:
    if "://" in settings.host:
        url = httpx.URL(settings.host)
        if (
            url.scheme not in {"http", "https"}
            or not url.host
            or url.userinfo
            or url.query
            or url.fragment
        ):
            raise ValueError("Invalid Chroma HTTP endpoint")
        if settings.ssl:
            url = url.copy_with(scheme="https")
    else:
        url = httpx.URL(
            scheme="https" if settings.ssl else "http", host=settings.host, port=settings.port
        )
    base = str(url).rstrip("/")
    return base if base.endswith("/api/v2") else f"{base}/api/v2"


def _segment(value: str) -> str:
    if value in {"", ".", ".."}:
        raise ValueError("Invalid Chroma path segment")
    return quote(value, safe="")


class ChromaVectorClient:
    def __init__(self, settings: ChromaVectorSettings) -> None:
        self._headers_env = settings.headers_env
        self._database = (
            f"tenants/{_segment(settings.tenant)}/databases/{_segment(settings.database)}"
        )
        self._collections = f"{self._database}/collections"
        # RemoteVectorIndex bounds the whole operation, including multi-request reconciliation.
        self._http = httpx.AsyncClient(base_url=_api_url(settings), timeout=None)

    async def close(self) -> None:
        await self._http.aclose()

    def _headers(self) -> dict[str, str] | None:
        if not self._headers_env:
            return None
        raw = os.environ.get(self._headers_env)
        if not raw:
            raise ValueError("Chroma authentication environment variable is missing")
        headers = json.loads(raw)
        if not isinstance(headers, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in headers.items()
        ):
            raise ValueError("Chroma authentication headers must be a string mapping")
        return headers

    async def _request(
        self, method: str, path: str, *, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        response = await self._http.request(method, path, json=body, headers=self._headers())
        return response.raise_for_status()

    async def _named_collection(self, method: str, name: str) -> httpx.Response | None:
        return await self._collection_request(method, f"{self._collections}/{_segment(name)}")

    async def _collection_request(
        self, method: str, path: str, *, body: dict[str, Any] | None = None
    ) -> httpx.Response | None:
        try:
            return await self._request(method, path, body=body)
        except httpx.HTTPStatusError as error:
            if error.response.status_code != 404:
                raise
            try:
                detail = error.response.json()
            except ValueError:
                detail = None
            if not isinstance(detail, dict) or detail.get("error") != "NotFoundError":
                raise
            # Chroma uses the same error code for a missing collection and a missing database.
            await self._request("GET", self._database)
            return None

    def _records_path(self, collection: httpx.Response) -> str:
        return f"{self._collections}/{UUID(collection.json()['id'])}"

    async def apply(self, operation: VectorProjectionOperation) -> None:
        name = operation.collection_id
        if operation.kind == "clear":
            await self.reconcile(name, None)
        elif operation.kind == "delete":
            target = await self._named_collection("GET", name)
            if target is not None:
                await self._collection_request(
                    "POST",
                    f"{self._records_path(target)}/delete",
                    body={"ids": [operation.record_id]},
                )
        elif operation.kind == "upsert":
            payload = operation.payload
            if payload is None or operation.record_id is None:
                raise ValueError("Vector upsert intent is incomplete")
            target = await self._request(
                "POST",
                self._collections,
                body={
                    "name": name,
                    "get_or_create": True,
                    "configuration": {
                        "hnsw": {"space": "l2"},
                        # Magi supplies the vectors and stores no embedding model in Chroma.
                        "embedding_function": {"type": "legacy"},
                    },
                },
            )
            metadata = {"entity_id": payload["entity_id"]}
            partition = payload["metadata"].get("partition_value")
            if partition is not None:
                metadata["partition"] = partition
            await self._request(
                "POST",
                f"{self._records_path(target)}/upsert",
                body={
                    "ids": [operation.record_id],
                    "embeddings": [payload["vector"]],
                    "metadatas": [metadata],
                },
            )
        else:
            raise ValueError("Unknown vector projection operation")

    async def search(
        self, collection: str, vector: list[float], limit: int, partition: str | None,
        *, record_ids: list[str] | None = None,
    ) -> list[RemoteVectorHit]:
        if record_ids == []:
            return []
        target = await self._named_collection("GET", collection)
        if target is None:
            return []
        path = self._records_path(target)
        response = await self._collection_request("GET", f"{path}/count")
        if response is None:
            return []
        count = response.json()
        if type(count) is not int or count < 0:
            raise ValueError("Chroma returned an invalid record count")
        if not count:
            return []
        body: dict[str, Any] = {
            "query_embeddings": [vector],
            "n_results": min(limit, count),
            "include": ["distances", "metadatas"],
        }
        if record_ids is not None:
            body["ids"] = record_ids
            body["n_results"] = min(limit, count, len(record_ids))
        if partition is not None:
            body["where"] = {"partition": partition}
        response = await self._collection_request("POST", f"{path}/query", body=body)
        if response is None:
            return []
        result = _QueryResult.model_validate_json(response.content)
        return [
            RemoteVectorHit(record_id, metadata.entity_id, math.sqrt(distance))
            for record_id, distance, metadata in zip(
                result.ids[0], result.distances[0], result.metadatas[0], strict=True
            )
        ]

    async def vectors(self, collection: str, record_ids: list[str]) -> dict[str, list[float]]:
        if not record_ids:
            return {}
        target = await self._named_collection("GET", collection)
        if target is None:
            return {}
        response = await self._collection_request(
            "POST",
            f"{self._records_path(target)}/get",
            body={
                "ids": record_ids,
                "include": ["embeddings"],
            },
        )
        if response is None:
            return {}
        result = _Vectors.model_validate_json(response.content)
        return dict(zip(result.ids, result.embeddings, strict=True))

    async def reconcile(self, collection: str, current_ids: CurrentVectorRecords | None) -> None:
        if current_ids is None:
            await self._named_collection("DELETE", collection)
            return
        target = await self._named_collection("GET", collection)
        if target is None:
            return
        path = self._records_path(target)
        offset = 0
        while True:
            response = await self._collection_request(
                "POST", f"{path}/get", body={"limit": 250, "offset": offset, "include": []}
            )
            if response is None:
                return
            ids = _RecordIds.model_validate_json(response.content).ids
            current = await current_ids(ids)
            stale = [record_id for record_id in ids if record_id not in current]
            if stale:
                deletion = await self._collection_request("POST", f"{path}/delete", body={"ids": stale})
                if deletion is None:
                    return
            offset += len(ids) - len(stale)
            if len(ids) < 250:
                return
