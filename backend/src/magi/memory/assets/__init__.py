"""Memory-owned asset visibility contracts."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from ..personal_history import PersonalHistory


class AssetReferenceRepository(Protocol):
    async def is_visible_reference(self, asset_ref: str, *, history: PersonalHistory) -> bool: ...
    async def stage_upload(self, data: bytes, *, content_type: str, client_id: str) -> str: ...
    def claim_attachments(
        self, refs: list[str], *, history: PersonalHistory,
    ) -> AbstractAsyncContextManager[list[int]]: ...
    def cover_upload(self, data: bytes, *, content_type: str) -> AbstractAsyncContextManager[str]: ...
    async def reclaim_displaced_images(self) -> None: ...
