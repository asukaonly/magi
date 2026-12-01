"""Export contracts for identity reconciliation."""

from __future__ import annotations

from .export_fields import (
    _ExportSpec,
    _field,
)

IDENTITY_RECORDS = (
    _ExportSpec(
        database="memory",
        archive_path="governance/entity_identity_tombstones.jsonl",
        table="entity_identity_tombstones",
        record_type="entity_identity_tombstone",
        layer="governance",
        description="Content-free barriers against reviving erased entity identities.",
        fields=(
            _field("entity_id", "string"),
            _field("reason", "string"),
            _field("operation_id", "string|null"),
            _field("created_at", "number"),
        ),
        order_by=("entity_id",),
    ),
    _ExportSpec(
        database="memory",
        archive_path="l2/entity_identity_reviews.jsonl",
        table="entity_identity_reviews",
        record_type="l2_entity_identity_reviews",
        layer="L2",
        description="Durable entity identity governance.",
        fields=(
            _field("review_id", "string"),
            _field("entity_id", "string"),
            _field("proposed_type", "string"),
            _field("evidence_event_ids", "string"),
            _field("status", "string"),
            _field("version", "number"),
            _field("created_at", "number"),
            _field("updated_at", "number"),
        ),
        order_by=("review_id",),
    ),
    _ExportSpec(
        database="memory",
        archive_path="l2/entity_identity_operations.jsonl",
        table="entity_identity_operations",
        record_type="l2_entity_identity_operations",
        layer="L2",
        description="Durable entity identity governance.",
        fields=(
            _field("operation_id", "string"),
            _field("request_id", "string"),
            _field("request_fingerprint", "string"),
            _field("operation_kind", "string"),
            _field("source_entity_id", "string"),
            _field("target_entity_id", "string"),
            _field("previous_type", "string"),
            _field("current_type", "string"),
            _field("actor_id", "string"),
            _field("result_json", "string"),
            _field("created_at", "number"),
        ),
        order_by=("operation_id",),
    ),
    _ExportSpec(
        database="memory",
        archive_path="l2/entity_identity_redirects.jsonl",
        table="entity_identity_redirects",
        record_type="l2_entity_identity_redirects",
        layer="L2",
        description="Durable entity identity governance.",
        fields=(
            _field("source_entity_id", "string"),
            _field("target_entity_id", "string"),
            _field("operation_id", "string"),
        ),
        order_by=("source_entity_id",),
    ),
    _ExportSpec(
        database="memory",
        archive_path="l2/entity_source_bindings.jsonl",
        table="entity_source_bindings",
        record_type="l2_entity_source_bindings",
        layer="L2",
        description="Durable entity identity governance.",
        fields=(
            _field("namespace", "string"),
            _field("source_key_hash", "string"),
            _field("entity_id", "string"),
        ),
        order_by=("namespace",),
    ),
)
