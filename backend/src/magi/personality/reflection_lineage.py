"""Bounded withdrawal dependencies for a whole reflection generation."""

from __future__ import annotations

import json
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .source_evidence import persona_source_refs

# Skip a predecessor before generation if its complete lineage will not fit.
# Dropping dependencies after generation would let forgotten material survive.
_MAX_EVENTS = 96
_MAX_PARENTS = 24
_Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ReflectionLineage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    events: dict[Annotated[str, Field(min_length=1)], _Digest] = Field(min_length=1, max_length=_MAX_EVENTS)
    references: list[str]
    parents: list[_Digest] = Field(max_length=_MAX_PARENTS)

    @classmethod
    def read(cls, row: dict) -> ReflectionLineage | None:
        """A list of display citations alone cannot prove withdrawal coverage."""
        try:
            return cls.model_validate_json(row["evidence_json"])
        except ValidationError:
            return None


def _revisited(row: dict, dependencies: ReflectionLineage, material: list[dict]) -> bool:
    """Only re-open an interpretation on a fresh user cue, never on assistant repetition."""
    # Recent inputs arrive in descending capture order. A remark still inside
    # yesterday's rolling window must not count as today's new user cue.
    users = [event for event in material if event["author_type"] == "user"]
    if not users:
        return False
    latest = users[0].get("session_id")
    fresh = [event["content"].casefold() for event in users
             if event.get("session_id") == latest and event["event_id"] not in dependencies.events]
    if not fresh:
        return False
    topic = row["topic"].casefold()
    phrases = re.findall(r"(?=([\u4e00-\u9fff]{3}))", topic)
    if len(topic) == 2 and topic.isalpha() and not topic.isascii():
        phrases.append(topic)
    phrases.extend(re.findall(r"[a-z]{4,}", topic))
    # The quote itself can reappear even when the title is an abstraction.
    phrases.extend(c["quote"].casefold() for c in json.loads(row["content_json"])["citations"]
                   if len(c["quote"].strip()) >= 5)
    return any(phrase in message for phrase in phrases for message in fresh)


def build_lineage(snapshot: dict[str, str], material: list[dict], previous: list[dict]) -> tuple[ReflectionLineage, list[dict]]:
    """Include every supplied event and every input behind each previous thought."""
    events = snapshot.copy()
    parents: set[str] = set()
    references = {ref for event in material for ref in persona_source_refs(
        event["user_id"], event.get("session_id") or "", event.get("turn_id") or "", (),
    )}
    thoughts = []
    for row in previous:
        if row["status"] != "active":
            continue
        dependencies = ReflectionLineage.read(row)
        if dependencies is None or not _revisited(row, dependencies, material):
            continue
        combined = parents.union(dependencies.parents, [row["id"]])
        if len(combined) > _MAX_PARENTS or len(events.keys() | dependencies.events.keys()) > _MAX_EVENTS:
            continue
        if any(events.get(key, value) != value for key, value in dependencies.events.items()):
            continue
        parents = combined
        events.update(dependencies.events)
        references.update(dependencies.references)
        thoughts.append({"topic": row["topic"], "status": row["status"],
                         "content": json.loads(row["content_json"])["content"]})
        if len(thoughts) == 10:
            break
    return ReflectionLineage(events=events, parents=sorted(parents), references=sorted(references)), thoughts
