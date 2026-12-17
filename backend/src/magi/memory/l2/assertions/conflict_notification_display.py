"""Present conflict notifications from the L2 domain's retained assertion pairs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from magi.i18n import effective_app_language_code

from ..assertion_display import SummaryPolicy, decorate_assertion_display, render_assertion_display
from ..retrieval.shadow_conflicts import (
    ShadowConflictPair, ShadowConflictReader, ShadowConflictRef, ShadowConflictVersion,
)


def profile_conflict_title(*, language: str | None = None) -> str:
    """Return a title that does not expose an internal trait slot."""
    language = language or effective_app_language_code()
    return "有两条记忆需要核对" if language.startswith("zh") else "Two memory records need review"


async def render_profile_conflict_notifications(
    *,
    db_path: str | None,
    pairs: Sequence[ShadowConflictPair],
    language: str | None = None,
) -> list[tuple[str, str]]:
    """Describe domain-selected pairs without extending source-text visibility."""
    language = language or effective_app_language_code()
    assertions = [side or {} for pair in pairs for side in (pair.authoritative, pair.shadow)]
    projected = await decorate_assertion_display(
        db_path,
        assertions,
        summary_policy=SummaryPolicy.STRUCTURED_ONLY,
    )
    result = []
    for index in range(0, len(projected), 2):
        previous, candidate = [
            render_assertion_display(
                item,
                language=language,
                summary_policy=SummaryPolicy.STRUCTURED_ONLY,
            )
            for item in projected[index : index + 2]
        ]
        body = (
            f"已有记录：{previous}\n待确认候选：{candidate}"
            if language.startswith("zh")
            else f"Existing record: {previous}\nCandidate awaiting confirmation: {candidate}"
        )
        result.append((profile_conflict_title(language=language), body))
    return result


def notification_conflict_version(payload: Mapping[str, Any]) -> ShadowConflictVersion | None:
    """Reject incomplete references rather than filling in a different current value."""
    if payload.get("conflict_type") != "profile_conflict":
        return None
    shadow_id, authority_id = payload.get("shadow_id"), payload.get("authoritative_id")
    shadow_at, authority_at = payload.get("shadow_updated_at"), payload.get("authoritative_updated_at")
    if not isinstance(shadow_id, str) or not isinstance(authority_id, str):
        return None
    if not isinstance(shadow_at, (int, float)) or not isinstance(authority_at, (int, float)):
        return None
    return ShadowConflictVersion(shadow_id, authority_id, shadow_at, authority_at)


async def current_profile_conflicts(
    store: ShadowConflictReader | None,
    payloads: Sequence[Mapping[str, Any]],
    *,
    entity_id: str,
) -> list[ShadowConflictPair | None]:
    """Resolve only complete, current versions belonging to the active subject."""
    versions = [notification_conflict_version(payload) for payload in payloads]
    if store is None or not any(versions):
        return [None] * len(versions)
    pairs = await store.get_shadow_conflict_pairs(references=[
        ShadowConflictRef(version.shadow_id, version.authoritative_id)
        if version else ShadowConflictRef(None, None)
        for version in versions
    ])
    return [
        pair if version is not None
        and pair.shadow is not None and pair.shadow["entity_id"] == entity_id
        and version == ShadowConflictVersion.from_pair(pair)
        else None
        for version, pair in zip(versions, pairs, strict=True)
    ]
