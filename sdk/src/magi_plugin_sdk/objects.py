"""Source-owned object stores and bounded worker transport."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Literal, Protocol, TypedDict, TypeVar

# Frames also carry invocation metadata and base64 encoding. Keep each raw
# chunk well below the protocol limit, independently of the total object cap.
OBJECT_CHUNK_BYTES = 512 * 1024
MAX_OBJECT_BYTES = 16 * 1024 * 1024
ReleaseResult = Literal["removed", "retained", "absent"]
ObjectData = tuple[bytes, str]
_Ref = TypeVar("_Ref", contravariant=True)


class ObjectStore(Protocol[_Ref]):
    """Read an object or relinquish one reference under its owner's policy.

    Reads return bytes and media type, or None if unavailable. Release must be
    idempotent and may intentionally retain the original. An operational
    failure raises instead of claiming success.
    """

    async def read(self, ref: _Ref) -> ObjectData | None: ...
    async def release(self, ref: _Ref) -> ReleaseResult: ...


class SourceObjectRef(TypedDict):
    """One accepted object revision in this source's connection.

    The host supplies the source's own journaled payload, never a client path.
    """

    object_id: str
    version: str
    evidence: dict[str, Any]


class ObjectTransfer:
    """Adapt one source's store to the worker's pull-based stream protocol."""

    def __init__(self, store: ObjectStore[SourceObjectRef]) -> None:
        if not callable(getattr(store, "read", None)) or not callable(getattr(store, "release", None)):
            raise ValueError("Object store must implement read and release")
        self._store = store

    async def stream(self, ref: SourceObjectRef) -> AsyncIterator[tuple[int, str] | bytes]:
        result = await self._store.read(ref)
        if result is None:
            return
        data, media_type = result
        if not isinstance(data, bytes) or not 0 < len(data) <= MAX_OBJECT_BYTES:
            raise ValueError("Invalid object size")
        if not isinstance(media_type, str) or not 0 < len(media_type) <= 128:
            raise ValueError("Invalid object media type")
        yield len(data), media_type
        for offset in range(0, len(data), OBJECT_CHUNK_BYTES):
            yield data[offset:offset + OBJECT_CHUNK_BYTES]

    async def release(self, ref: SourceObjectRef) -> ReleaseResult:
        return await self._store.release(ref)
