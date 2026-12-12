"""Short-lived scope and exact membership checks for source deletion."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass

from .models import ForgetSelector
from .selectors import ForgetSelectorResolver

_PREVIEW_LIFETIME_SECONDS = 300
_MAX_ACTIVE_PREVIEWS = 128


class SourcePreviewConflict(Exception):
    """The user needs a fresh review before any destructive change."""


@dataclass(frozen=True, slots=True)
class SourcePreview:
    record_count: int
    preview_token: str


@dataclass(frozen=True, slots=True)
class SourceSelection:
    event_ids: list[str]
    digest: str


class SourceDeletionReviews:
    """Bind one confirmation to an account and its visible L1 and archive IDs."""

    def __init__(self, resolver: ForgetSelectorResolver) -> None:
        self._resolver = resolver
        self._issued: dict[str, tuple[float, str]] = {}

    async def _selection(self, selector: ForgetSelector) -> SourceSelection:
        selected: list[str] = []
        digest = hashlib.sha256(selector.selector_hash.encode("ascii"))
        while True:
            page = await self._resolver.list_source_event_ids(
                selector, after_event_id=selected[-1] if selected else "", limit=500, active_only=True,
            )
            digest.update(json.dumps(page, separators=(",", ":")).encode())
            selected.extend(page)
            if len(page) < 500:
                return SourceSelection(selected, digest.hexdigest())

    async def preview(self, selector: ForgetSelector) -> SourcePreview:
        selection = await self._selection(selector)
        token = secrets.token_hex(32)
        if len(self._issued) >= _MAX_ACTIVE_PREVIEWS:
            self._issued.pop(next(iter(self._issued)))
        self._issued[token] = (time.monotonic() + _PREVIEW_LIFETIME_SECONDS, selection.digest)
        return SourcePreview(len(selection.event_ids), token)

    async def confirm(self, selector: ForgetSelector, token: str) -> SourceSelection:
        issued = self._issued.pop(token, None)
        if issued is None or issued[0] <= time.monotonic():
            raise SourcePreviewConflict()
        selection = await self._selection(selector)
        if selection.digest != issued[1] or issued[0] <= time.monotonic():
            raise SourcePreviewConflict()
        return selection
