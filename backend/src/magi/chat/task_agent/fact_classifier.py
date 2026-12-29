"""Select a single execution source from the current chat batch."""

from __future__ import annotations

from dataclasses import dataclass

from magi.agent.runtime.contracts import FactRecord
from magi.agent.task_agents.common import GenericFactPayload, IncomingFactKind, TaskFactPayload, UserMessagePayload
from magi.events.events import EventTypes


@dataclass(frozen=True, slots=True)
class ClassifiedFact:
    """The same fact owns execution admission, model input and settlement."""

    source_fact: FactRecord
    payload: TaskFactPayload
    kind: IncomingFactKind
    user_id: str
    session_id: str
    user_message: str


def classify_chat_batch(*, agent_id: str, batch_facts: list[FactRecord]) -> ClassifiedFact:
    """A batch contains at most one user command, independently of observation order."""
    if not batch_facts:
        raise ValueError("An execution batch cannot be empty")
    commands = [fact for fact in batch_facts if fact.event_type == EventTypes.USER_MESSAGE]
    if len(commands) > 1:
        raise ValueError("An execution batch cannot contain multiple user turns")
    if commands:
        command = commands[0]
        payload = UserMessagePayload.from_dict(command.payload, fallback_user_id=agent_id)
        return ClassifiedFact(
            command, payload, IncomingFactKind.USER_MESSAGE, payload.user_id, payload.session_id, payload.content,
        )
    latest = batch_facts[-1]
    raw = dict(latest.payload)
    return ClassifiedFact(
        latest, GenericFactPayload(raw=raw), IncomingFactKind.OTHER_FACT,
        str(raw.get("user_id") or agent_id), str(raw.get("session_id") or ""), str(raw.get("content") or "").strip(),
    )
