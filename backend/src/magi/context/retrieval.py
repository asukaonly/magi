"""Context-layer retrieval helpers for prompt assembly."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..memory.chat_association import ChatAssociation, related_user_quotes
from ..memory.chat_turn_links import ExchangeVerifier, OriginalVerifier
from ..memory.hybrid_retrieval import build_query
from ..memory.hybrid_retrieval.models import RetrievalQuery
from ..memory.l0.contracts import AttentionExchange
from ..memory.model_egress import MemoryModelEgress
from ..memory.person_references import resolve_person_references
from ..memory.use_context import current_use
from ..utils.model_context_messages import is_dialogue_message, is_runtime_owned_context_message, runtime_message_provenance
from .contracts import ChatAssociationRequest

logger = logging.getLogger(__name__)
_ASSOCIATION_SECONDS = 0.12


def recent_attention_exchanges(
    history: list[dict[str, Any]], *, current_turn_id: str, persona_id: str | None,
) -> tuple[AttentionExchange, ...]:
    """Bound local attention hints to two complete, already-visible exchanges."""
    replies: dict[str, str] = {}
    result: list[AttentionExchange] = []
    for message in reversed(history[-48:]):
        origin = runtime_message_provenance(message)
        turn_id = origin.get("origin_turn_id")
        if not turn_id or turn_id == current_turn_id or is_runtime_owned_context_message(message):
            continue
        if origin.get("persona_id") != persona_id:
            break
        if not is_dialogue_message(message):
            continue
        role, content = message.get("role"), message.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        if role == "assistant":
            replies.setdefault(turn_id, content[:512])
        elif role == "user" and turn_id in replies:
            result.append(AttentionExchange(turn_id, content[:512], replies.pop(turn_id)))
            if len(result) == 2:
                break
    return tuple(result)


class ContextRetrievalService:
    """Own retrieval payload construction for prompt/context assembly."""

    def __init__(
        self, unified_memory: Any = None, retrieval_service: Any = None,
        *, verify_exchange: ExchangeVerifier | None = None, verify_original: OriginalVerifier | None = None,
    ) -> None:
        self._verify_exchange = verify_exchange
        self._verify_original = verify_original
        self._unified_memory = unified_memory
        self._retrieval_service = retrieval_service

    @property
    def is_available(self) -> bool:
        """Return whether the bounded prompt-memory source can be queried."""

        return self._unified_memory is not None

    async def build_retrieved_memory_payload(
        self,
        *,
        user_id: str,
        session_id: str | None,
        query: str,
        task_category: str,
        context_text: str = "",
        persona_id: str | None = None,
        workspace_path: str | None = None,
        allowed_layers: tuple[str, ...] = ("L0",),
        include_person_references: bool = False,
        chat_association: ChatAssociationRequest | None = None,
        recent_exchanges: tuple[AttentionExchange, ...] = (),
    ) -> dict[str, Any]:
        use = current_use()
        if self._unified_memory is None or (use and not use.permits_private(user_id)):
            return self._empty_payload()

        normalized_layers = self._normalize_allowed_layers(allowed_layers)
        reference_query = RetrievalQuery(user_id=user_id, query=context_text)
        person_references = (
            await resolve_person_references(self._unified_memory, reference_query)
            if include_person_references and context_text and user_id else []
        )

        async def read_preferences() -> list[dict[str, Any]]:
            return await self._load_l4_task_preferences(
                user_id=user_id, persona_id=persona_id, task_category=task_category, context_text=context_text,
            )

        task_preferences = await read_preferences()

        async def verify_retrieved_context() -> None:
            if task_preferences and await read_preferences() != task_preferences:
                raise RuntimeError("Task preferences changed before dispatch")
            if person_references and await resolve_person_references(
                self._unified_memory, reference_query,
            ) != person_references:
                raise RuntimeError("Person references changed before dispatch")

        checks = {"verify_retrieved_context": verify_retrieved_context} if task_preferences or person_references else {}
        if normalized_layers == ("L0",):
            association = None
            if chat_association and task_category == "general" and session_id:
                try:
                    association = await asyncio.wait_for(
                        self._chat_quotes(user_id, context_text, chat_association), timeout=_ASSOCIATION_SECONDS,
                    )
                except Exception as exc:
                    logger.debug("Optional chat association skipped (error_type=%s)", type(exc).__name__)
            return {
                "l0_workbench": await self._load_l0_workbench(
                    session_id, user_id=user_id, query=query, recent_exchanges=recent_exchanges,
                ),
                "l2_entity_cards": [],
                "person_references": person_references,
                **({"chat_association": association} if association else {}),
                "l3_reflection_memory": [],
                "l4_procedural_memory": task_preferences,
                **checks,
            }

        if self._retrieval_service is None:
            raise RuntimeError("hybrid retrieval service is not initialized")

        payload = await self._retrieval_service.query(
            build_query(
                query=query,
                user_id=user_id,
                session_id=session_id,
                time_range={},
                query_mode=None,
                source_filters=[],
                domain_filters=[],
                context_signals={
                    "workspace_path": workspace_path,
                    "user_text": context_text or query,
                    "task_category": task_category,
                },
                limit=10,
            )
        )

        return {
            "l0_workbench": payload.l0_workbench if "L0" in normalized_layers else [],
            "l2_entity_cards": payload.l2_entity_cards if "L2" in normalized_layers else [],
            "person_references": person_references,
            "l3_reflection_memory": payload.l3_reflections if "L3" in normalized_layers else [],
            **checks,
            "l4_procedural_memory": self._merge_l4_procedures(
                payload.l4_procedures if "L4" in normalized_layers else [],
                task_preferences,
            ),
        }

    async def _chat_quotes(
        self, user_id: str, text: str, request: ChatAssociationRequest,
    ) -> ChatAssociation | None:
        association = await related_user_quotes(
            self._unified_memory, user_id=user_id, excluded_turn_ids=request.excluded_turn_ids, query=text,
            persona_id=request.persona_id, verify_exchange=self._verify_exchange, verify_original=self._verify_original,
        )
        # Omitted destinations inherit preferences. Only pin a plan for an
        # actual match, before any quote enters a prompt or trace snapshot.
        if association and await request.pin_owner_delivery() is True:
            return association
        return None

    @staticmethod
    def _empty_payload() -> dict[str, Any]:
        return {
            "l0_workbench": [],
            "l2_entity_cards": [],
            "person_references": [],
            "l3_reflection_memory": [],
            "l4_procedural_memory": [],
        }

    @staticmethod
    def _normalize_allowed_layers(allowed_layers: tuple[str, ...] | list[str]) -> tuple[str, ...]:
        normalized = tuple(
            str(layer).strip().upper() for layer in allowed_layers if str(layer).strip()
        )
        return normalized or ("L0",)

    async def _load_l0_workbench(
        self,
        session_id: str | None,
        *,
        user_id: str,
        query: str,
        recent_exchanges: tuple[AttentionExchange, ...],
    ) -> list[dict[str, Any]]:
        if not session_id or getattr(self._unified_memory, "l0", None) is None:
            return []
        try:
            projection = await self._unified_memory.l0.get_prompt_workbench_projection(
                session_id,
                query=query,
                recent_exchanges=recent_exchanges,
            )
        except Exception:
            return []
        workbench = projection.to_retrieval_entry()
        session = workbench.get("session")
        if (
            not isinstance(session, dict) or session.get("session_id") != session_id
            or session.get("user_id") not in (None, user_id)
        ):
            return []
        attention_items = [
            dict(item)
            for item in workbench.get("attention_items", [])
            if isinstance(item, dict)
        ]
        return [
            {
                "session": workbench["session"],
                "attention_items": attention_items[:12],
            }
        ]

    async def _load_l4_task_preferences(
        self,
        *,
        user_id: str,
        persona_id: str | None,
        task_category: str,
        context_text: str,
    ) -> list[dict[str, Any]]:
        use = current_use()
        if not persona_id or not context_text:
            return []
        if use and (not use.procedures_enabled or not use.permits_private(user_id, persona_id)):
            return []
        l4 = getattr(self._unified_memory, "l4", None) if self._unified_memory is not None else None
        if l4 is None or not hasattr(l4, "get_task_preferences"):
            return []
        try:
            rows = await l4.get_task_preferences(
                user_id=user_id, persona_id=persona_id, task_category=task_category,
                context_text=context_text, limit=4,
            )
            # A turn may select a different recipient after assembly. Do not
            # suggest a redacted or partly suppressed instruction as a default.
            guard = MemoryModelEgress.for_adapter(None)
            return [row for row in rows if guard.prepare_text(row["summary"]) == row["summary"]]
        except Exception:
            return []

    @staticmethod
    def _merge_l4_procedures(
        retrieved: list[dict[str, Any]],
        task_preferences: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in [*task_preferences, *list(retrieved or [])]:
            if not isinstance(item, dict):
                continue
            key = str(item.get("skill_id") or item.get("summary") or item.get("content") or item)
            if key in seen:
                continue
            seen.add(key)
            result.append(item)
        return result
