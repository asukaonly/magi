"""Validate object store replies at the worker boundary."""

from __future__ import annotations

from contextlib import aclosing
from typing import Any

from magi_plugin_sdk.objects import (
    MAX_OBJECT_BYTES, OBJECT_CHUNK_BYTES, ObjectData, ReleaseResult, SourceObjectRef,
)


class ObjectStoreProxy:
    def __init__(self, owner: Any, source: str, target: str) -> None:
        if not source.startswith("get_sources:") or target != f"object-store:{source.partition(':')[2]}":
            raise ValueError("Object store does not belong to this source")
        self._owner = owner
        self._target = target

    async def read(self, ref: SourceObjectRef) -> ObjectData | None:
        async with aclosing(self._owner.iter_stream(self._target, ref)) as stream:
            header = await anext(stream, None)
            if header is None:
                return None
            if not isinstance(header, tuple) or len(header) != 2:
                raise ValueError("Invalid object header")
            size, media_type = header
            if type(size) is not int or not 0 < size <= MAX_OBJECT_BYTES:
                raise ValueError("Invalid object size")
            if not isinstance(media_type, str) or not 0 < len(media_type) <= 128:
                raise ValueError("Invalid object media type")
            data = bytearray()
            async for block in stream:
                expected = min(OBJECT_CHUNK_BYTES, size - len(data))
                if not isinstance(block, bytes) or not expected or len(block) != expected:
                    raise ValueError("Invalid object block")
                data.extend(block)
            if len(data) != size:
                raise ValueError("Incomplete object")
            return bytes(data), media_type

    async def release(self, ref: SourceObjectRef) -> ReleaseResult:
        result = await self._owner.invoke(self._target, "release", ref)
        if result not in ("removed", "retained", "absent"):
            raise ValueError("Invalid object release result")
        return result
