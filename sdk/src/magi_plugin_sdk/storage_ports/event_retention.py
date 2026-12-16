"""Optional identity-preserving event retirement for retention-aware storage owners."""
from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
from typing import Any, Protocol

from ..storage_models.event_records import MemoryEventRecord

# Include source, scope and evidence. A concurrent embedding refresh alone
# does not change the original delivered to the archive.
_FIELDS = (
    "id", "event_id", "timestamp", "created_at", "event_type", "source", "source_item_id",
    "idempotency_key", "memory_domain", "retention_class", "cognition_eligible", "session_id",
    "turn_id", "session_seq", "user_id", "content", "author_type", "content_type", "importance_score",
    "media_path", "metadata_json", "evidence_status", "evidence_class", "evidence_rule_version",
    "l1_retrieval_scope",
)


def retirement_digest(original: Mapping[str, Any]) -> str:
    """Bind a bounded transfer to the exact source revision, without a second payload."""
    values = [original[key] for key in _FIELDS]
    encoded = json.dumps(values, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(encoded.encode()).hexdigest()


def stored_retirement_digest(record: MemoryEventRecord) -> str:
    """Build the same revision from a repository snapshot inside the write transaction."""
    return retirement_digest({
        **record.event.to_dict(),
        "evidence_status": record.evidence.status.label,
        "evidence_class": record.evidence.classification.label,
        "evidence_rule_version": record.evidence.rule_version,
        "l1_retrieval_scope": record.evidence.retrieval_scope.label,
    })


class EventRetentionOperations(Protocol):
    """Retire only active compressible originals matching every expected digest."""

    async def retire_events(self, expected: dict[str, str], *, deleted_at: float) -> int:
        """Atomically release payloads and retain replay and source withdrawal identities."""
        ...

    async def reclaim_retired_space(self) -> int:
        """Return physical file bytes reclaimed, excluding reusable pages."""
        ...
