"""Select and order the public previews for one chat execution."""

from __future__ import annotations

import asyncio

from magi_plugin_sdk.delivery import DeliveryChunk
from magi_plugin_sdk.storage_models.chat_client import ProductTextPreview

from magi.core.chat_expression import ChatExpressionStreamBuffer
from magi.core.logger import get_logger
from magi.llm.parsers import ProtocolTextFilter, sanitize_llm_text
from magi.llm.streaming_events import LLMStreamEvent

from .delivery_dispatch import ChatPreviewPort

logger = get_logger(__name__)


class ChatPreviewStream:
    """Own text filters and a single preview sequence for this turn."""

    def __init__(
        self, publisher: ChatPreviewPort, *, user_id: str, session_id: str, turn_id: str, persona_id: str | None = None,
    ) -> None:
        self._publisher = publisher
        self._user_id = user_id
        self._session_id = session_id
        self._turn_id = turn_id
        self._persona_id = persona_id
        self._expression = ChatExpressionStreamBuffer()
        self._projection = ProtocolTextFilter()
        self._lock = asyncio.Lock()
        self._seq = 0
        self._closed = False

    async def _emit(self, preview: ProductTextPreview) -> None:
        chunk = DeliveryChunk(turn_id=self._turn_id, seq=self._seq, event=preview, persona_id=self._persona_id)
        self._seq += 1
        try:
            await self._publisher.dispatch_stream_chunk(
                session_id=self._session_id, user_id=self._user_id, chunk=chunk,
            )
        except Exception as exc:
            # A transient preview cannot invalidate a durable reply or mask its original error.
            logger.warning("chat.preview_unavailable", turn_id=self._turn_id, error_type=type(exc).__name__)

    async def __call__(self, event: LLMStreamEvent) -> None:
        """Keep tool inputs, private reasoning, provider errors and usage off the product feed."""
        async with self._lock:
            if self._closed:
                return
            if event.kind == "text_delta":
                text = self._projection.feed(self._expression.feed(event.text or ""))
                if text:
                    await self._emit(ProductTextPreview(kind="text_delta", text=text))
            elif event.kind == "text_flush" or event.kind == "done":
                pending = self._projection.feed(self._expression.flush()) + self._projection.flush()
                if pending:
                    await self._emit(ProductTextPreview(kind="text_delta", text=pending))
                await self._emit(ProductTextPreview(kind=event.kind))
            elif event.kind == "text_reset" or event.kind == "error":
                self._expression.flush()
                self._projection.flush()
                await self._emit(ProductTextPreview(kind=event.kind))
            elif event.kind == "status_update":
                text = sanitize_llm_text(event.text or "")
                if text:
                    await self._emit(ProductTextPreview(kind="status_update", text=text, step_label=event.step_label))

    async def show_failure(self, notice: str) -> None:
        """Replace provisional text with the same safe notice used for the terminal reply."""
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._seq:
                await self._emit(ProductTextPreview(kind="text_reset"))
            await self._emit(ProductTextPreview(kind="text_delta", text=notice))
            await self._emit(ProductTextPreview(kind="text_flush"))

    async def close(self) -> None:
        """Drain the current preview and reject late writes from inherited stream scopes."""
        async with self._lock:
            self._closed = True
