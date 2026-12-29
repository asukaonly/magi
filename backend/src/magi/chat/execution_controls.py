"""Bind persisted chat history to the current session control window."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Literal, Protocol, runtime_checkable

from magi_plugin_sdk.storage_models.chat_input import ChatRunClaim


@dataclass(frozen=True, slots=True)
class ActiveTurnControls:
    claim: ChatRunClaim
    window: Literal["cancel_only", "detach_ready", "detaching"]


@runtime_checkable
class LiveChatControls(Protocol):
    def current_session_controls(self, user_id: str, session_id: str) -> ActiveTurnControls | None: ...


ControlReader = Callable[[str, str], ActiveTurnControls | None]


def project_controls(
    page: dict[str, Any], user_id: str, session_id: str, reader: ControlReader | None,
) -> dict[str, Any]:
    """A stored running row never proves that a control is still available."""
    active = None
    for message in page.get("messages", ()):
        state = message.get("run_state")
        if state is None:
            continue
        state["can_cancel"] = state["can_detach"] = False
        if state["state"] != "running" or state["run_disposition"] != "root":
            continue
        if reader is not None:
            active = reader(user_id, session_id)
            reader = None
        if active is None:
            continue
        claim = active.claim
        if (
            (claim.owner.user_id, claim.owner.session_id) != (user_id, session_id)
            or claim.owner.attempt.turn_id != message["turn_id"]
            or (claim.run_id, claim.revision) != (state["run_id"], state["run_revision"])
        ):
            continue
        if active.window == "detaching":
            state["state"] = "detaching"
        else:
            state["can_cancel"] = True
            state["can_detach"] = active.window == "detach_ready"
    return page
