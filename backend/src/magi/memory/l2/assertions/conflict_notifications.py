"""Project live profile conflicts as opaque, version-bound notification references."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import asdict

from magi.identity.defaults import CANONICAL_LOCAL_USER
from magi.notifications.service import NotificationService

from ..retrieval.shadow_conflicts import ShadowConflictReader, ShadowConflictVersion
from .conflict_notification_display import profile_conflict_title


async def materialize_shadow_conflict_notifications(
    store: ShadowConflictReader,
    notification_service: NotificationService,
    *,
    user_id: str,
    entity_id: str = f"user:{CANONICAL_LOCAL_USER}",
    entity_type: str = "user",
    locale: str | None = None,
) -> dict[str, int]:
    """Offer the newest proposal per scoped slot, without persisting profile text."""
    scan = await store.list_shadow_conflicts(entity_id=entity_id, entity_type=entity_type)
    proposals: dict[str, str] = {}
    for pair in scan.pairs:
        version = ShadowConflictVersion.from_pair(pair)
        if version is None or pair.shadow is None or pair.authoritative is None:
            continue
        slot = json.dumps([pair.shadow["slot_key"], pair.shadow["scope_key"]])
        key = "profile_conflict:" + hashlib.sha256(slot.encode()).hexdigest()
        if key in proposals:
            continue
        # Extra evidence changes the optimistic token but leaves the choice intact.
        identity = json.dumps([
            version.authoritative_id, pair.authoritative["claim_fingerprint"],
            version.shadow_id, pair.shadow["claim_fingerprint"],
        ])
        proposals[key] = json.dumps({
            "conflict_type": "profile_conflict",
            "decision_key": hashlib.sha256(identity.encode()).hexdigest(),
            **asdict(version),
        })
    emitted = 0
    if proposals:
        emitted = await asyncio.to_thread(
            notification_service.publish_versioned_suggestions,
            user_id=user_id,
            title=profile_conflict_title(language=locale),
            proposals=proposals,
        )
    return {"shadows_seen": scan.shadows_seen, "notifications_emitted": emitted}
