"""Bind retrieval prompt preparation and dispatch to one request-scoped recipient."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, cast

from ...config import get_config
from ...llm.base import LLMAdapter
from ...llm.provider_bridge import LLMProviderBridge, ModelDispatchRejected
from ..model_egress import MemoryModelEgress
from ..use_context import current_use


@dataclass(frozen=True, slots=True)
class _Recipient:
    bridge: LLMProviderBridge
    policy: MemoryModelEgress


class RetrievalModel:
    """Shared handlers inherit the calling query's recipient, including parallel branches."""

    def __init__(self, resolve: Callable[[], object]) -> None:
        self._resolve = resolve
        self._recipient: ContextVar[_Recipient | None] = ContextVar("retrieval_recipient", default=None)

    @contextmanager
    def bind(self) -> Iterator[None]:
        token = self._recipient.set(self._capture())
        try:
            yield
        finally:
            self._recipient.reset(token)

    def _capture(self) -> _Recipient | None:
        try:
            adapter = self._resolve()
        except (RuntimeError, ValueError):
            # Retain rule-based retrieval when a configuration change removes the model.
            return None
        if adapter is None:
            return None
        endpoint = getattr(adapter, "base_url", None)
        agent = get_config().agent
        policy = MemoryModelEgress.for_adapter(adapter)
        policy = replace(policy, settings=policy.settings.model_copy(deep=True))
        use = current_use()

        async def before_dispatch() -> None:
            try:
                if use:
                    await use.recheck()
                current = self._resolve()
            except Exception as exc:
                raise ModelDispatchRejected("Cannot verify retrieval recipient") from exc
            if (
                current is not adapter
                or getattr(current, "base_url", None) != endpoint
                or get_config().agent is not agent
                or MemoryModelEgress.for_adapter(current) != policy
            ):
                raise ModelDispatchRejected("Retrieval recipient or privacy policy changed")

        bridge = LLMProviderBridge(cast(LLMAdapter, adapter), before_dispatch=before_dispatch)
        return _Recipient(bridge, policy)

    @property
    def policy(self) -> MemoryModelEgress:
        recipient = self._recipient.get()
        return recipient.policy if recipient else MemoryModelEgress.for_adapter(None)

    async def chat(self, **options: Any) -> str:
        recipient = self._recipient.get()
        if recipient is None:
            raise ModelDispatchRejected("No retrieval recipient available")
        return await recipient.bridge.chat(**options)
