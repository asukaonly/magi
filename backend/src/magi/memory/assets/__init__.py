"""Memory-owned asset visibility contracts."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from ..personal_history import PersonalHistory


class AssetReferenceRepository(Protocol):
    async def is_visible_reference(self, asset_ref: str, *, history: PersonalHistory) -> bool: ...
    async def reclaim_displaced_covers(self) -> None: ...
