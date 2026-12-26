"""Conversation deletion boundaries applied at background task admission."""

from __future__ import annotations

from dataclasses import dataclass

from .contracts import BackgroundTaskSpec


@dataclass(frozen=True, slots=True)
class ConversationScope:
    user_id: str | None
    session_id: str | None
    origin_turn_ids: frozenset[str] | None
    task_ids: frozenset[str] | None
    pending_message_ids: frozenset[str] | None

    @property
    def is_global(self) -> bool:
        return (
            self.user_id is None
            and self.session_id is None
            and self.origin_turn_ids is None
            and self.task_ids is None
            and self.pending_message_ids is None
        )

    def matches(self, *, task_id: str | None, spec: BackgroundTaskSpec) -> bool:
        if self.user_id is not None and spec.user_id != self.user_id:
            return False
        if self.session_id is not None and spec.session_id != self.session_id:
            return False
        identifiers = (
            self.origin_turn_ids,
            self.task_ids,
            self.pending_message_ids,
        )
        if all(values is None for values in identifiers):
            return True
        return bool(
            (self.origin_turn_ids is not None and spec.origin_turn_id in self.origin_turn_ids)
            or (self.task_ids is not None and task_id is not None and task_id in self.task_ids)
            or (
                self.pending_message_ids is not None
                and str(spec.pending_message_id or "").strip() in self.pending_message_ids
            )
        )

    @classmethod
    def from_selectors(
        cls,
        *,
        user_id: str | None,
        session_id: str | None,
        origin_turn_ids: set[str] | None,
        task_ids: set[str] | None,
        pending_message_ids: set[str] | None,
    ) -> ConversationScope:
        def normalized(values: set[str] | None) -> frozenset[str] | None:
            if values is None:
                return None
            return frozenset(
                value for raw_value in values if (value := str(raw_value or "").strip())
            )

        return cls(
            user_id=str(user_id or "").strip() or None,
            session_id=str(session_id or "").strip() or None,
            origin_turn_ids=normalized(origin_turn_ids),
            task_ids=normalized(task_ids),
            pending_message_ids=normalized(pending_message_ids),
        )
