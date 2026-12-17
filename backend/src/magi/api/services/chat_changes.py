"""Project one governed chat event into actionable receipts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...core.chat_read_models import ChatDisplayMessage
from ...events.first_context import first_context_from_metadata
from ...memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ...memory.hybrid_retrieval.models import RetrievalQuery
from ...memory.recall_events import govern_recall_events
from ...memory.l2.chat_changes import ChatAddressEdit, ChatChange, receipt_key
from ...memory.l2.corrections.service import MemoryCorrectionConflictError
from ...memory.l2.profile_protection import is_private_trait
from ...memory.l2.retrieval.shadow_conflicts import ShadowConflictRef
from ...user_profile.models import ProfileUpdatePatch
from ...user_profile.portrait_projection_scheduler import schedule_portrait_projection_refresh_after_assertion_change
from .profile_services import build_profile_services

if TYPE_CHECKING:
    from ...memory.unified_store import UnifiedMemoryStore

Action = Literal["confirm", "dismiss", "reject", "edit"]
Kind = Literal["address", "communication", "remember", "profile", "correction", "change", "stop"]


class ChatDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    session_id: str = Field(min_length=1, max_length=256)
    message_id: str = Field(min_length=1, max_length=256)
    expected_version: str = Field(min_length=1, max_length=128)
    action: Action
    value: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_edit(self) -> ChatDecision:
        if (self.action == "edit") != (self.value is not None):
            raise ValueError("Only an address edit requires a value")
        return self


class ChatChangeItem(BaseModel):
    change_id: str
    version: str
    event_id: str
    assertion_id: str | None
    state: Literal["proposed", "applied"]
    kind: Kind
    text: str
    value: str | None
    actions: list[Action]


class ChatReceipt(BaseModel):
    status: Literal["pending", "failed", "empty", "ready"]
    items: list[ChatChangeItem] = Field(default_factory=list)


@dataclass(frozen=True)
class _Target:
    item: ChatChangeItem
    change: ChatChange
    authority: dict[str, Any] | None


def _kind(change: ChatChange, trait: str) -> Kind:
    if change.action == "stop":
        return "stop"
    if change.action == "manual" or trait == "communication.address.preferred":
        return "address"
    if change.action == "remember":
        return "remember"
    if change.action == "change":
        return "change"
    if change.action == "correct":
        return "correction"
    return "communication" if trait.startswith("communication.") else "profile"


class _ChatMessageReader(Protocol):
    async def aget_display_message(
        self, user_id: str, session_id: str, message_id: str,
    ) -> ChatDisplayMessage | None: ...


class ChatChangeService:
    def __init__(self, memory: UnifiedMemoryStore, subject_id: str, chat: _ChatMessageReader) -> None:
        if memory.l2 is None or memory.l1 is None:
            raise RuntimeError("Chat memory is not available")
        self.chat = chat
        self.memory = memory
        self.l2 = memory.l2
        self.l1 = memory.l1
        self.subject_id = subject_id
        self.user_id = subject_id.removeprefix("user:")

    async def _target(self, change: ChatChange) -> _Target | None:
        row = change.assertion or {}
        authority = None
        if row.get("status") == "shadow":
            pair, = await self.l2.get_shadow_conflict_pairs(
                references=[ShadowConflictRef(row["assertion_id"], change.previous_assertion_id)]
            )
            if not pair.authoritative or not pair.shadow or pair.shadow["updated_at"] != row["updated_at"]:
                return None
            authority = pair.authoritative
        trait = str(row.get("trait_name", ""))
        kind = _kind(change, trait)
        proposed = change.action == "manual" or bool(authority) or (
            change.action in {"suggest", "conflict"} and row.get("user_feedback") != "confirmed"
        )
        text = ""
        value = None
        actions: list[Action] = ["dismiss"]
        if kind == "address":
            value = row.get("trait_value")
            if proposed:
                actions = ["confirm", "edit", "dismiss"] if value else ["edit", "dismiss"]
        elif kind not in ("stop", "remember") and not is_private_trait(trait):
            decorated, = await self.l2.presentation.decorate_assertions([row])
            text = str(decorated.get("display_text") or "").strip()
            if proposed and text:
                actions = ["confirm", "reject", "dismiss"]
        version = receipt_key(
            change.change_id, change.action, row.get("assertion_id"), row.get("updated_at"),
            row.get("status"), row.get("user_feedback"), change.previous_assertion_id,
            authority and authority["updated_at"],
        )
        return _Target(ChatChangeItem(
            change_id=change.change_id, version=version, event_id=change.event_id,
            assertion_id=row.get("assertion_id"), kind=kind, state="proposed" if proposed else "applied",
            text=text, value=value, actions=actions,
        ), change, authority)

    async def _snapshot(self, session_id: str, message_id: str) -> tuple[ChatReceipt, list[_Target]]:
        events = await self.l1.query_events(
            user_id=self.user_id, session_id=session_id, source_filters=["chat"], source_item_id=message_id,
            l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES), include_embedding_fields=False,
            include_metadata_json=True, limit=1,
        )
        if not events:
            return ChatReceipt(status="pending"), []
        event = events[0]
        if (
            event["source"] != "chat" or event["user_id"] != self.user_id or event["author_type"] != "user"
            or event["session_id"] != session_id or event["source_item_id"] != message_id
            or event.get("deleted_at") is not None or not event["cognition_eligible"]
        ):
            return ChatReceipt(status="empty"), []
        context = first_context_from_metadata(event.get("metadata_json"))
        status, changes = await self.l2.chat_changes.read(
            event_id=event["event_id"], subject_id=self.subject_id,
            allow_manual_address=bool(context and context["question_id"] == "preferred_name"),
        )
        if status == "pending":
            return ChatReceipt(status="pending"), []
        if status == "failed":
            return ChatReceipt(status="failed"), []
        if not changes:
            return ChatReceipt(status="empty"), []
        message = await self.chat.aget_display_message(self.user_id, session_id, message_id)
        if not message or message.role != "user" or message.message_id != message_id:
            return ChatReceipt(status="empty"), []
        # Standalone commands already have an authenticated host receipt with a citation.
        if any(not change.assertion and change.action == "remember" for change in changes):
            if (event.get("metadata_json") or {}).get("explicit_memory") or not await govern_recall_events(
                self.memory, [event],
                RetrievalQuery(query="", user_id=self.user_id, session_id=session_id, source_filters=["chat"]),
                time_range={}, historical=False,
            ):
                return ChatReceipt(status="empty"), []
        targets = [target for change in changes if (target := await self._target(change))]
        return ChatReceipt(status="ready" if targets else "empty", items=[t.item for t in targets]), targets

    async def read(self, session_id: str, message_id: str) -> ChatReceipt:
        receipt, _ = await self._snapshot(session_id, message_id)
        return receipt

    async def resolve(self, change_id: str, decision: ChatDecision) -> ChatReceipt:
        _, targets = await self._snapshot(decision.session_id, decision.message_id)
        target = next((t for t in targets if t.item.change_id == change_id), None)
        if not target or target.item.version != decision.expected_version or decision.action not in target.item.actions:
            raise MemoryCorrectionConflictError("This chat change is no longer available")
        if decision.action == "dismiss":
            await self.l2.chat_changes.dismiss(target.change)
        elif decision.action == "edit" and decision.value:
            await self._edit(target, decision.value)
        else:
            await self._decide(target, decision.action)
        return await self.read(decision.session_id, decision.message_id)

    async def _edit(self, target: _Target, value: str) -> None:
        row = target.change.assertion or {}
        current = target.authority or row
        _, command = build_profile_services(self.memory)
        await command.update_from_settings(
            ProfileUpdatePatch(preferred_form_of_address=value), user_id=self.user_id,
            chat_edit=ChatAddressEdit(
                target.change.event_id, target.change.change_id, current.get("assertion_id"),
                current.get("updated_at"), row.get("assertion_id") if target.authority else None,
                row.get("updated_at") if target.authority else None,
            ),
        )

    async def _decide(self, target: _Target, action: Action) -> None:
        row = target.change.assertion
        if row is None or action not in ("confirm", "reject"):
            raise MemoryCorrectionConflictError("This change requires a decision in the memory center")
        if target.authority:
            result = await self.l2.resolve_shadow_conflict(
                shadow_id=row["assertion_id"], action=action,
                expected_authoritative_id=target.authority["assertion_id"],
                expected_authoritative_updated_at=target.authority["updated_at"],
                expected_shadow_updated_at=row["updated_at"],
            )
        else:
            result = await self.l2.apply_user_feedback(
                assertion_id=row["assertion_id"], expected_updated_at=row["updated_at"],
                feedback="confirmed" if action == "confirm" else "rejected",
            )
        if result is None:
            raise MemoryCorrectionConflictError("This decision is no longer available")
        await schedule_portrait_projection_refresh_after_assertion_change(self.memory, result)
