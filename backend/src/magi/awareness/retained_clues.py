"""Recheck retained local evidence before deriving additional source search terms."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

import aiosqlite
from magi_plugin_sdk.runtime import PluginConnection, SourceChange

from ..config.memory_models import PrivacyFilterSettings
from ..memory.event_contracts import MemoryEvent
from ..memory.privacy_filter import evaluate_source_privacy, should_exclude_event_from_llm
from ..memory.source_event_governance import source_revision_identity
from .source_clues import bounded_terms, source_clues
from .source_ranges import check_source_scope
from .source_store import source_change_digest, source_object_identity

_LOCAL_SOURCES = {"git_activity": "git-activity", "calendar": "calendar"}


@dataclass(frozen=True)
class RetainedClues:
    journal: aiosqlite.Connection
    connection: PluginConnection
    package_version: str
    allowed_sources: frozenset[str]
    privacy: PrivacyFilterSettings

    async def authorize(self, event: MemoryEvent) -> dict[str, list[str]] | str:
        """Require current scope and matching snapshots of the same accepted object revision."""
        metadata = event.metadata_json or {}
        source = event.source
        if _LOCAL_SOURCES.get(source) != self.connection.plugin_id:
            return "unsupported_source"
        settings = self.connection.settings.get("sources")
        grant = settings.get(source) if isinstance(settings, dict) else None
        if (source not in self.allowed_sources or not isinstance(grant, dict)
                or grant.get("enabled") is not True or grant.get("allow_query", True) is not True
                or (source == "calendar" and grant.get("authorization_configured") is not True)):
            return "source_disabled"
        if (metadata.get("source_plugin_id") != self.connection.plugin_id
                or metadata.get("projection_rule_revision") != self.package_version
                or metadata.get("memory_owner_user_id") != event.user_id
                or metadata.get("source_connection_id") != self.connection.connection_id):
            return "identity_mismatch"
        if should_exclude_event_from_llm(
            {"source": source, "content": event.content, "metadata_json": metadata},
            is_local_provider=False, settings=self.privacy,
        ):
            return "private"
        snapshot = metadata.get("activity_snapshot")
        projection = metadata.get("projection")
        if not isinstance(snapshot, dict) or not isinstance(projection, dict):
            return "missing_snapshot"
        if projection.get("source_details"):
            return "already_projected"
        provenance = snapshot.get("provenance")
        if (snapshot.get("event_id") != event.event_id or snapshot.get("source_type") != source
                or snapshot.get("source_item_id") != event.source_item_id
                or snapshot.get("occurred_at") != event.timestamp or not isinstance(provenance, dict)):
            return "snapshot_mismatch"
        change = await self._current_revision(event, metadata)
        if isinstance(change, str):
            return change
        try:
            check_source_scope(source, grant, [change])
        except (PermissionError, ValueError, OSError, RuntimeError):
            return "out_of_scope"
        if evaluate_source_privacy(metadata={"payload": change.payload}, settings=self.privacy).action != "allow":
            return "private"
        # Neither a free-form narration nor an unrelated metadata field may supply a missing clue.
        fields = ("title", "location")
        if source == "git_activity":
            fields = ("repo_name", "representative_messages")
            if change.payload.get("sensitive_redacted") is not False or provenance.get("sensitive_redacted") is not False:
                return "sensitive"
            keywords = grant.get("sensitive_keywords", [])
            if not isinstance(keywords, list) or not all(isinstance(word, str) for word in keywords):
                return "out_of_scope"
            if any(str(word).casefold() in str(change.payload["representative_messages"]).casefold() for word in keywords):
                return "sensitive"
        verified = {
            key: provenance[key] for key in fields
            if key in provenance and provenance[key] == change.payload.get(key)
        }
        details = source_clues(source, verified, body=event.content)
        if not details:
            return "no_verified_clues"
        tags = projection.get("retrieval_terms", [])
        if not isinstance(tags, list):
            return "invalid_snapshot"
        return {"source_details": details, "retrieval_terms": [*details, *bounded_terms(tags, body=" ".join(details))]}

    async def _current_revision(self, event: MemoryEvent, metadata: dict[str, Any]) -> SourceChange | str:
        connection_id = self.connection.connection_id
        source_id = metadata["source_id"]
        object_id = metadata["source_object_id"]
        version = metadata["source_object_version"]
        if not all(isinstance(value, str) and value for value in (source_id, object_id, version)):
            return "missing_snapshot"
        identity = source_object_identity(connection_id, source_id, object_id)
        if (identity != event.source_item_id or source_revision_identity(identity, version) != event.idempotency_key):
            return "identity_mismatch"
        rows = list(await self.journal.execute_fetchall(
            """SELECT v.digest, v.receipt_json, r.reference_json, r.content
            FROM source_objects o JOIN source_versions v USING(connection_id, source_id, object_id, version)
            JOIN source_connections c USING(connection_id)
            JOIN source_checkpoints p USING(connection_id,source_id)
            JOIN source_resources r ON r.connection_id=o.connection_id AND r.resource_id=v.evidence_id
            WHERE o.connection_id=? AND o.source_id=? AND o.object_id=? AND o.version=?
              AND c.disconnected=0 AND c.plugin_id=? AND c.revision=? AND p.source_type=?
              AND o.deleted=0 AND v.accepted=1 AND v.operation='upsert'
              AND r.is_evidence=1 AND length(r.content)<=4194304""",
            (connection_id, source_id, object_id, version, self.connection.plugin_id,
             self.connection.revision, event.source),
        ))
        if not rows:
            return "unavailable_revision"
        digest, receipt_json, reference_json, content = rows[0]
        receipt = json.loads(receipt_json)
        if (not isinstance(receipt, dict) or receipt.get("event_id") != event.event_id
                or receipt.get("outcome") not in {"persisted", "duplicate"}
                or json.loads(reference_json) != metadata.get("source_evidence_ref")):
            return "receipt_mismatch"
        # Only self-contained observations can prove the digest without loading additional assets.
        change = SourceChange(
            object_id=object_id, version=version, occurred_at=event.timestamp, payload=json.loads(content),
        )
        if source_change_digest(change) != digest:
            return "unverified_payload"
        return change
