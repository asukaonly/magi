"""Optional working-memory and archived record exports."""

from __future__ import annotations

from .export_fields import (
    _archived_status,
    _ExportSpec,
    _field,
    _json_field,
)

_L0_EXPORT_SPECS: tuple[_ExportSpec, ...] = (
    _ExportSpec(
        database="memory",
        archive_path="l0/sessions.jsonl",
        table="l0_sessions",
        record_type="l0_session",
        layer="L0",
        description="Optional runtime attention sessions.",
        fields=(
            _field("session_id", "string"),
            _field("user_id", "string|null"),
            _field("runtime_agent_id", "string|null"),
            _field("status", "string"),
            _field("started_at", "number"),
            _field("last_active_at", "number"),
            _field("last_checkpoint_at", "number|null"),
        ),
        order_by=("started_at", "session_id"),
    ),
    _ExportSpec(
        database="memory",
        archive_path="l0/attention_items.jsonl",
        table="l0_attention_items",
        record_type="l0_attention_item",
        layer="L0",
        description="Optional short-term attention and source lineage.",
        fields=(
            _field("item_id", "string"),
            _field("session_id", "string"),
            _field("category", "string", "kind"),
            _field("summary", "string"),
            _field("status", "string"),
            _field("salience", "number"),
            _field("confidence", "number"),
            _field("evidence_mode", "string"),
            _json_field("source_turn_ids", "array"),
            _json_field("source_event_ids", "array"),
            _field("entity_id", "string|null"),
            _field("task_id", "string|null"),
            _field("first_seen_at", "number"),
            _field("last_reinforced_at", "number"),
            _field("expires_at", "number|null"),
            _field("supersedes_item_id", "string|null"),
        ),
        order_by=("first_seen_at", "item_id"),
    ),
)


_ARCHIVE_EXPORT_SPECS: tuple[_ExportSpec, ...] = (
    _ExportSpec(
        database="archive",
        archive_path="archives/{date}/l1_events.jsonl",
        table="archived_l1_events",
        visibility_sql="json_extract(payload_json, '$.deleted_at') IS NULL",
        record_type="archived_l1_event",
        layer="L1",
        description="Archived L1 events using a fixed subset of the archived payload.",
        fields=(
            _field("event_id", "string"),
            _field("occurred_at", "number", "event_timestamp"),
            _field("archived_at", "number"),
            _field("archive_date", "string", "archived_date"),
            _field("category", "string", "event_type"),
            _field("source", "string"),
            _field("session_id", "string|null"),
            _field("user_id", "string|null"),
            _field("content", "string|null", "payload_json", json_path=("content",)),
            _field("status", "string", "archived_at", decoder=_archived_status),
            _field(
                "evidence_class",
                "string|null",
                "payload_json",
                json_path=("evidence_class",),
            ),
        ),
        order_by=("event_timestamp", "event_id"),
        table_optional=True,
    ),
    _ExportSpec(
        database="archive",
        archive_path="archives/{date}/l3_summaries.jsonl",
        table="archived_l3_summaries",
        visibility_sql=(
            "COALESCE(json_extract(payload_json, '$.summary.derivation_state'), 'current') = 'current'"
        ),
        record_type="archived_l3_summary",
        layer="L3",
        description="Archived L3 summaries using a fixed subset of the archived payload.",
        fields=(
            _field("summary_id", "string"),
            _field("period_start", "number"),
            _field("period_end", "number"),
            _field("archived_at", "number"),
            _field("archive_date", "string", "archived_date"),
            _field("summary_type", "string"),
            _field("category", "string", "summary_category"),
            _field(
                "content",
                "string|null",
                "payload_json",
                json_path=("summary", "content"),
            ),
            _field(
                "source_event_ids",
                "array|null",
                "payload_json",
                json_path=("summary", "source_event_ids"),
            ),
            _field("status", "string", "archived_at", decoder=_archived_status),
        ),
        order_by=("period_start", "summary_id"),
        table_optional=True,
    ),
)
