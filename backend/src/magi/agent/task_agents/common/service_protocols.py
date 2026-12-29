"""Ring-2 service protocols for the unified run-loop handler.

The generic execution handler drives the agent loop without owning chat-domain
behavior. It receives collaborators through ``ChatHandlerDependencies`` and
only touches the small surface declared here.

These ``Protocol`` definitions pin exactly that surface so the dependency
bundle can be typed against ring-2 abstractions instead of the concrete chat
service classes. Inverting the typing here means a later task can relocate the
concrete services into the ``chat`` layer without creating new ``agent -> chat``
import edges through the bundle.

This module is a deliberate leaf: only stdlib / typing imports run at import
time. Parameter and return types that live in higher rings are referenced under
``TYPE_CHECKING`` with string annotations so importing the protocols never pulls
in chat (or any heavier) modules.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:

    from ..handlers.contracts import ChatReplyContext


@runtime_checkable
class PromptServiceProtocol(Protocol):
    """``ChatPromptService`` supplies the reply context for the unified handler."""

    def augment_working_context_with_reply_context(
        self,
        *,
        working_context: str,
        reply_context: "ChatReplyContext | None",
        recent_tool_state: list[dict[str, Any]] | None = None,
    ) -> str:
        ...

__all__ = [
    "PromptServiceProtocol",
]
