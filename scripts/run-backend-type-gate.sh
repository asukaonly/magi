#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON:-python}"

cd "$ROOT_DIR/backend/src"

export PYTHONPATH="$ROOT_DIR/backend/src:$ROOT_DIR/sdk/src:$ROOT_DIR/chat-storage/src${PYTHONPATH:+:$PYTHONPATH}"
export MYPYPATH="$ROOT_DIR/backend/src:$ROOT_DIR/sdk/src:$ROOT_DIR/chat-storage/src${MYPYPATH:+:$MYPYPATH}"

STRICT_ASYNC_FILES=(
  magi/awareness/source_ingestion.py
  magi/awareness/source_projection.py
  magi/awareness/ingestion_gateway.py
  magi/memory/source_ingestion.py
  magi/core/sqlite.py
  magi/api/routers/local_embedding.py
  magi/api/routers/local_reranker.py
  magi/utils/model_download.py
)

STRICT_STORAGE_FILES=(
  magi/memory/l2/store.py
  magi/memory/l2/read_ports.py
  magi/memory/l2/storage/database.py
  magi/memory/l2/graph/writes.py
  magi/memory/l2/assertions/write.py
  "$ROOT_DIR/chat-storage/src/magi_chat_storage/assistant_memory_outbox.py"
  "$ROOT_DIR/chat-storage/src/magi_chat_storage/relational_read/session_summaries.py"
)

PLUGIN_INSTALL_FILES=(
  magi/api/routers/plugins_install_routes.py
  magi/plugins/install_candidates.py
  magi/plugins/operation_execution.py
)

"$PYTHON_BIN" -m ruff check --config ../pyproject.toml --extend-select B,ASYNC \
  "${STRICT_ASYNC_FILES[@]}" "${PLUGIN_INSTALL_FILES[@]}" magi/plugins/process_proxies.py \
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/sources.py"

# Check async boundaries and storage wiring against their real dependencies.
"$PYTHON_BIN" -m mypy --config-file ../pyproject.toml --strict \
  --cache-dir "${MYPY_CACHE_DIR:-.mypy_cache}/strict_boundaries" \
  --explicit-package-bases --follow-imports=silent \
  "${STRICT_ASYNC_FILES[@]}" "${STRICT_STORAGE_FILES[@]}"

TYPE_GATE_DIRS=(
  magi/agent/execution/function_calling
  magi/chat/task_agent/postprocess
  magi/agent/workers
  magi/llm/provider_bridge
  magi/llm/parsers
  magi/memory/l1/embeddings
  magi/memory/l1/entities
  magi/memory/l1/retrieval
  magi/memory/l1/storage
  magi/memory/l2/assertions
  magi/memory/l2/entities
  magi/memory/l2/extraction
  magi/memory/l2/governance
  magi/memory/l2/graph
  magi/memory/l2/pipeline/prompts
  magi/memory/l2/pipeline/validation
  magi/memory/l2/projection
  magi/memory/l2/retrieval
  magi/memory/l2/storage
  magi/memory/l3/embeddings
  magi/memory/l3/evidence
  magi/memory/l3/retrieval
  magi/memory/l3/storage
  magi/memory/l4/advisory
  magi/memory/l4/embeddings
  magi/memory/l4/learning
  magi/memory/l4/retrieval
  magi/memory/l4/storage
  magi/memory/l4/traces
  magi/runtime_trace/chat_trace/builders
  magi/chat/storage
  magi/chat/user_turn_delivery
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/storage_models"
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/storage_ports"
)

TYPE_GATE_FILES=(
  "${PLUGIN_INSTALL_FILES[@]}"
  magi/chat/cleanup_plan.py
  magi/chat/service.py
  magi/chat/read_ports.py
  magi/bootstrap/operation_freshness.py
  magi/delivery/outbox.py
  magi/delivery/worker.py
  magi/delivery/senders.py
  magi/core/delivery_policy.py
  magi/core/chat_assets/mutations.py
  magi/memory/context_scope/models.py
  magi/memory/event_contracts.py
  magi/memory/l2/corrections/fingerprints.py
  magi/chat/asset_gc.py
  magi/memory/l1/ports.py
  magi/memory/l1/storage_snapshot.py
  magi/memory/embedding/ports.py
  magi/memory/l2/assertion_display.py
  magi/memory/l2/corrections/history.py
  magi/core/chat_read_models.py
  magi/llm/base.py
  magi/llm/concurrency_limiter.py
  magi/llm/streaming_events.py
  magi/llm/usage_store.py
  magi/llm/reasoning_dialect.py
  magi/runtime_trace/usage_tracing.py
  magi/memory/l1/source_facets.py
  magi/memory/l1/cognition_handoffs.py
  magi/memory/l2/batch_models.py
  magi/memory/l2/candidate_models.py
  magi/memory/l2/assertion_family_policy.py
  magi/memory/l2/claim_text.py
  magi/memory/l2/literal_grounding.py
  magi/memory/l2/claims/preference_exclusions.py
  magi/memory/l2/semantic_routing.py
  magi/memory/l2/factual_rendering.py
  magi/memory/l2/episode_models.py
  magi/memory/evidence/policy.py
  magi/memory/l2/graph_conflicts.py
  magi/memory/l2/llm_json_client.py
  magi/memory/l2/self_report_review.py
  magi/memory/l2/maintenance_schedule.py
  magi/memory/l2/ontology.py
  magi/memory/l2/entity_types.py
  magi/memory/l2/prompt_evidence_refs.py
  magi/memory/l2/phase1_models.py
  magi/memory/l2/phase_aux_models.py
  magi/memory/l2/phase_model_utils.py
  magi/memory/l2/phase_models.py
  magi/memory/l2/pipeline/context.py
  magi/memory/l2/pipeline/entities/helpers.py
  magi/memory/l2/pipeline/entities/id_resolution.py
  magi/memory/l2/pipeline/entities/side_effects.py
  magi/memory/l2/pipeline/lifecycle.py
  magi/memory/l2/pipeline/persistence.py
  magi/memory/l2/pipeline/projection.py
  magi/memory/l2/pipeline/projection_batches.py
  magi/memory/l2/pipeline/queueing.py
  magi/memory/l2/pipeline/utils.py
  magi/memory/l2/pipeline/workers.py
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/storage.py"
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/storage_errors.py"
  "$ROOT_DIR/chat-storage/src/magi_chat_storage/host.py"
)

for target in "${TYPE_GATE_DIRS[@]}" "${TYPE_GATE_FILES[@]}"; do
  if [[ ! -e "$target" ]]; then
    echo "ERROR: backend type gate target does not exist: $target" >&2
    exit 2
  fi
done

"$PYTHON_BIN" -m mypy \
  --config-file ../pyproject.toml \
  --explicit-package-bases \
  --follow-imports=skip \
  --exclude '(^|[/\\])__init__\.py$' \
  "${TYPE_GATE_DIRS[@]}" \
  "${TYPE_GATE_FILES[@]}"
