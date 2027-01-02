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

# Check async boundaries and storage wiring against their real dependencies.
"$PYTHON_BIN" -m mypy --config-file ../pyproject.toml --strict \
  --cache-dir "${MYPY_CACHE_DIR:-.mypy_cache}/strict_boundaries" \
  --explicit-package-bases --follow-imports=silent \
  "${STRICT_ASYNC_FILES[@]}" "${STRICT_STORAGE_FILES[@]}"

TYPE_GATE_DIRS=(
  magi/chat/task_agent/postprocess
  magi/chat/contracts.py
  magi/agent/workers
  magi/llm/provider_bridge
  magi/llm/parsers
  magi/memory/l1/embeddings
  magi/memory/l1/entities
  magi/memory/l1/retrieval
  magi/memory/l1/storage
  magi/memory/l2/entities
  magi/memory/l2/extraction
  magi/memory/l2/governance
  magi/memory/l2/graph
  magi/memory/l2/pipeline/prompts
  magi/memory/l2/projection
  magi/memory/l2/retrieval
  magi/memory/l3/evidence
  magi/memory/l3/retrieval
  magi/memory/l3/storage
  magi/memory/l4/advisory
  magi/memory/l4/learning
  magi/memory/l4/retrieval
  magi/memory/l4/storage
  magi/memory/l4/traces
  magi/runtime_trace/chat_trace magi/runtime_trace/context_sent.py
  magi/chat/storage
  magi/chat/user_turn_delivery
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/storage_models"
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/storage_ports"
)

TYPE_GATE_FILES=(
  "${PLUGIN_INSTALL_FILES[@]}"
  magi/utils/workspace_access.py
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/workspace_paths.py"
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/file_validation.py"
  magi/agent/execution/child_context.py
  magi/agent/execution/child_preset.py
  magi/agent/execution/child_result.py
  magi/agent/execution/context_compactor.py
  magi/agent/execution/failures.py
  magi/i18n/__init__.py
  magi/context/summary_generation.py
  magi/core/task_limits.py
  magi/memory/retrieval_budget.py
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/deadline.py"
  magi/core/model_priority.py
  magi/llm/window_budget.py
  magi/chat/ingress.py magi/chat/ingress_models.py magi/chat/ingress_receipts.py
  magi/chat/ingress_delivery.py magi/chat/ingress_submission.py
  magi/chat/first_context_projection.py
  magi/chat/cleanup_plan.py
  magi/chat/service.py magi/chat/execution_controls.py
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
  magi/memory/embedding/ports.py magi/memory/embedding/scoped_search.py
  magi/memory/l2/storage/rows.py
  magi/memory/l2/entity_names.py
  magi/memory/l2/assertion_display.py
  magi/memory/l2/corrections/history.py
  magi/core/chat_read_models.py
  magi/llm/base.py
  magi/llm/concurrency_limiter.py
  magi/llm/streaming_events.py
  magi/llm/usage_store.py
  magi/llm/reasoning_dialect.py
  magi/llm/reasoning_choices.py
  magi/core/reasoning.py
  magi/runtime_trace/ids.py magi/runtime_trace/usage_tracing.py magi/runtime_trace/work_attribution.py
  magi/runtime_trace/writer.py magi/runtime_trace/trace_records.py
  magi/memory/l1/source_facets.py
  magi/memory/l1/cognition_handoffs.py
  magi/memory/l2/batch_models.py
  magi/memory/l2/extraction_profiles.py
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

# Check the product and runtime boundaries against their imported contracts.
BOUNDARY_TARGETS=(
  magi/core/tool_context.py magi/agent/execution/child_context.py magi/agent/child_owner.py
  # agent
  magi/memory/post_turn_history.py magi/chat/task_agent/previous_exchange.py
  "$ROOT_DIR/chat-storage/src/magi_chat_storage"
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/storage_models/chat_input.py"
  magi/agent/post_turn_batch.py magi/memory/l0/working/workbench.py
  magi/agent/asset_refs.py magi/agent/background/contracts.py magi/agent/background/executor.py
  magi/agent/background/launch.py
  magi/agent/background/manager.py magi/agent/background/memory_isolation.py
  magi/agent/background/notifications.py magi/agent/background/provider.py
  magi/agent/background/query.py magi/agent/background/retention.py
  magi/agent/background/presentation.py
  magi/agent/background/store.py magi/agent/background/store_mapping.py
  magi/agent/background/store_schema.py magi/agent/batch/contracts.py magi/control/cancel.py
  magi/agent/execution/capability_resolver.py magi/agent/execution/checkpoint.py
  magi/agent/execution/completion_gate.py magi/agent/execution/completion_policy.py
  magi/agent/execution/context_fingerprint.py magi/agent/execution/contracts.py
  magi/agent/execution/evidence.py magi/agent/execution/journal.py
  magi/control/run_plan.py magi/agent/execution/plan_evidence.py
  magi/agent/execution/action_receipts.py magi/agent/execution/action_binding.py
  magi/agent/execution/instructions.py magi/agent/execution/memory_proposal.py
  magi/agent/execution/local_tool_rendering.py magi/agent/execution/model_capabilities.py
  magi/agent/execution/model_context_port.py magi/agent/execution/reasoning.py
  magi/agent/execution/task_budget.py magi/agent/execution/tool_invocation_service.py
  magi/agent/execution/plugin_operation_invoker.py magi/agent/execution/function_calling
  magi/agent/workers
  magi/agent/execution/tool_metadata.py magi/agent/execution/tool_output_text.py
  magi/agent/execution/web_tool_rendering.py magi/agent/message_utils.py
  magi/agent/response_rhythm.py magi/agent/runtime magi/agent/scheduled_agent_task.py
  magi/agent/task_agents/common/handlers.py magi/agent/task_agents/handlers/handlers.py
  magi/agent/task_agents/handlers/handler_helpers.py
  magi/agent/task_agents/common/contracts.py magi/agent/task_agents/common/service_protocols.py
  magi/agent/task_agents/handlers/contracts.py magi/agent/task_agents/handlers/run_contracts.py
  magi/agent/task_agents/timeline magi/agent/turn_input.py
  # api
  magi/api/avatar_paths.py magi/api/data_epoch.py
  magi/api/routers/asr.py magi/api/routers/attention_watches.py magi/api/routers/delivery.py
  magi/api/routers/availability_routes.py magi/api/routers/availability_schemas.py
  magi/api/routers/background_tasks.py magi/api/routers/channel_endpoints.py
  magi/api/routers/channels_bindings.py magi/api/routers/chat_preview_schemas.py
  magi/api/routers/code_agent.py magi/api/routers/config_schemas.py magi/api/routers/files.py
  magi/api/routers/hooks.py magi/api/routers/llm.py magi/api/routers/memory/asset_uploads.py
  magi/api/routers/memory/clear.py magi/api/routers/memory/dashboard_routes.py
  magi/api/routers/memory/device_access.py
  magi/api/routers/memory/dependencies.py magi/api/routers/memory/embedding_routes.py
  magi/api/routers/memory/forget_workflow.py magi/api/routers/memory/helpers.py
  magi/api/routers/memory/history_import_routes.py magi/api/routers/memory/l0
  magi/api/routers/memory/l1 magi/api/routers/memory/l2/consolidation_routes.py
  magi/api/routers/memory/l2/context_routes.py magi/api/routers/memory/l2/correction_routes.py
  magi/api/routers/memory/l2/episodes_routes.py
  magi/api/routers/memory/l2/forget_routes.py magi/api/routers/memory/l2/knowledge_routes.py
  magi/api/routers/memory/l2/operations_routes.py magi/api/routers/memory/l2/review_routes.py
  magi/api/routers/memory/l2/status.py magi/api/routers/memory/l2/status_routes.py
  magi/api/routers/memory/l4 magi/api/routers/memory/library_routes.py
  magi/api/routers/memory/manual_entries_routes.py magi/api/routers/memory/operation_boundary.py
  magi/api/routers/memory/post_turn_status.py magi/api/routers/memory/quality_routes.py
  magi/api/routers/memory/router.py magi/api/routers/memory/schemas.py
  magi/api/routers/memory/search_routes.py magi/api/routers/memory/statistics.py
  magi/api/routers/memory/stories_routes.py magi/api/routers/memory/story_feed_projection.py
  magi/api/routers/messages.py magi/api/routers/messages_common.py
  magi/api/routers/messages_content.py magi/api/routers/messages_models.py
  magi/api/routers/messages_mutations.py magi/api/routers/messages_run_control.py
  magi/api/routers/messages_sessions.py magi/api/routers/notifications_routes.py
  magi/api/routers/personal_tasks.py
  magi/api/routers/personality_bootstrap_routes.py magi/api/routers/personality_config.py
  magi/api/routers/personality_config_schemas.py magi/api/routers/personality_presets.py
  magi/api/routers/personas.py magi/api/routers/plugins.py magi/api/routers/plugins_common.py
  magi/api/routers/plugins_core_routes.py magi/api/routers/plugins_registry_routes.py
  magi/api/routers/schedules.py magi/api/routers/skills.py
  magi/api/routers/source_status_projection.py magi/api/routers/sources.py
  magi/api/routers/system_suggestions_schemas.py magi/api/routers/tts.py magi/api/routes.py
  magi/api/routers/timeline_curation.py magi/api/routers/timeline_experiences.py
  magi/api/runtime_dependencies.py magi/api/services/center_files.py
  magi/api/services/config_secrets.py magi/api/services/file_transfers.py
  magi/api/services/llm_plugin_providers.py magi/api/services/memory_application.py
  magi/api/services/personality_adjustment.py magi/api/services/personality_compare.py
  magi/api/services/personality_generation magi/api/services/personality_generation_prompts.py
  magi/api/services/personality_reference_tools.py magi/api/services/personality_registry.py
  magi/api/services/revisions.py
  # awareness
  magi/awareness/contracts.py
  magi/awareness/lifecycle.py magi/awareness/remote_collection.py magi/awareness/source_base.py
  magi/awareness/source_output.py magi/awareness/source_sync.py
  magi/awareness/retrieval/service.py
  # bootstrap
  magi/bootstrap/api_dependencies.py magi/bootstrap/backend.py magi/bootstrap/background_tasks.py
  magi/bootstrap/builder.py magi/bootstrap/channel_storage_transfer.py
  magi/bootstrap/chat_storage_transfer.py magi/bootstrap/context.py
  magi/bootstrap/control_plane.py magi/bootstrap/event_storage_transfer.py
  magi/bootstrap/exports.py magi/bootstrap/maintenance.py magi/bootstrap/maintenance_worker.py
  magi/bootstrap/memory_storage_usage.py magi/bootstrap/persona_reflection.py
  magi/bootstrap/personal_tasks.py magi/bootstrap/plugin_system.py
  magi/bootstrap/portable_event_storage.py magi/bootstrap/process_roles.py
  magi/bootstrap/runtime_startup_state.py magi/bootstrap/runtime_tools.py
  magi/bootstrap/runtime_worker_builder.py magi/bootstrap/schedule_readiness.py
  magi/bootstrap/storage_selection.py magi/bootstrap/storage_transfer.py
  magi/bootstrap/tool_capabilities.py magi/bootstrap/user_projections.py
  # channels
  magi/channels/persistence magi/channels/private_access.py magi/channels/attachment_store.py
  magi/channels/endpoints.py magi/channels/session_mapper.py
  # chat
  magi/chat/asset_validation.py magi/chat/assistant_memory_projection.py
  magi/chat/attachment_ingestion.py magi/chat/attachment_payloads.py
  magi/chat/attachment_storage.py magi/chat/channel_sessions.py magi/chat/client_environment.py
  magi/chat/code_delegation_artifacts.py magi/chat/contracts.py magi/chat/conversation_log
  magi/chat/errors.py magi/chat/first_context_projection.py magi/chat/memory_projection_clear.py
  magi/chat/memory_withdrawal.py
  magi/chat/message_frontier.py magi/chat/message_notifications.py magi/chat/model_context.py
  magi/chat/ownership_ports.py magi/chat/pdf_attachment_parser.py magi/chat/portrait/contracts.py
  magi/chat/ports.py magi/chat/projector.py magi/chat/provider.py
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/storage_models/chat_rhythm.py"
  magi/chat/runtime_forgetting.py magi/chat/session_mutations.py magi/chat/storage_snapshot.py
  magi/chat/surface_writes.py magi/chat/task_agent/delivery_dispatch.py magi/chat/task_agent/memory_access.py
  magi/chat/task_agent/fact_classifier.py magi/chat/task_agent/run_ownership.py
  magi/chat/task_agent/run_cleanup.py magi/chat/task_agent/session_control.py
  magi/agent/execution/run_plan_port.py magi/control/session_store.py
  magi/agent/lifecycle.py
  magi/chat/task_agent/coordinator.py magi/chat/execution_controls.py magi/channels/chat_delivery_dispatcher.py
  magi/chat/task_agent/postprocess_service.py magi/chat/task_agent/postprocess
  magi/chat/task_agent/context_assembler.py magi/chat/task_agent/persona_boundary.py magi/chat/task_agent/tool_state_view.py
  magi/chat/task_agent/runtime_handler_builder.py magi/chat/task_agent/record_lookup.py
  magi/chat/task_agent/factory.py magi/chat/task_agent/forget_handler.py
  magi/chat/task_agent/prompt_service.py magi/chat/task_agent/recall_feedback_context.py
  magi/chat/task_agent/remember_handler.py magi/chat/task_agent/run_input_queue.py
  magi/chat/task_agent/run_store.py magi/chat/task_agent/session_run_coordinator.py
  magi/chat/task_agent/runtime_contracts.py magi/chat/task_agent/runtime_dependencies.py
  magi/chat/task_agent/chat_task_agent.py
  magi/chat/task_agent/streaming.py magi/chat/task_agent/turn_admission_service.py
  magi/chat/text_attachment_parser.py
  magi/chat/workspace_identity.py magi/chat/workspace_preferences.py
  # chat_preview
  magi/chat_preview
  # commands
  magi/commands
  # config
  magi/config/llm_registry_models.py magi/config/memory_models.py magi/config/models.py
  magi/config/plugin_models.py magi/config/pricing_models.py magi/config/storage_models.py
  # context
  magi/context/contracts.py magi/context/association_rendering.py
  magi/context/conversation_language.py magi/personality/communication.py
  magi/personality/reflection_situation.py magi/personality/reflection_selection.py
  magi/personality/reflection_policy.py magi/personality/reflection_grounding.py
  magi/personality/reflection_models.py magi/personality/reflection_inference.py
  magi/personality/reflection_lineage.py magi/personality/reflection_feedback.py
  magi/personality/reflection_store.py magi/personality/persona_journal_service.py
  # control
  magi/control/common
  # core
  magi/core/chat_assets magi/core/client_models.py magi/core/client_events.py magi/core/workspace
  # delivery
  magi/delivery
  # events
  magi/events
  # identity
  magi/identity
  # ipc
  magi/ipc
  # llm
  magi/llm/base.py magi/llm/plugin_adapter.py
  magi/llm/background_budget.py magi/llm/cache_observability.py magi/llm/interrupts.py
  magi/llm/draft.py magi/llm/error_classifier.py magi/llm/image_generation
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/image_generation"
  magi/llm/model_context.py magi/llm/output_limit.py
  magi/llm/stream_errors.py
  # location
  magi/location/sources
  # media
  magi/media/source_presentation.py
  # memory
  magi/memory/answering magi/memory/context_scope magi/memory/eval_support/contracts.py
  magi/memory/evidence/models.py magi/memory/forgetting/models.py
  magi/memory/evidence/recall.py magi/memory/recall_events.py
  magi/memory/fact_guidance.py magi/memory/fact_literals.py magi/memory/fact_delivery.py magi/memory/fact_application.py magi/memory/evidence/released.py
  magi/memory/recall_rendering.py magi/memory/tool_context_historical.py
  magi/memory/experience_evidence.py magi/memory/forgetting/cleanup.py
  magi/memory/personal_history.py magi/memory/privacy_filter.py magi/memory/use_context.py magi/memory/statements.py
  magi/memory/hybrid_retrieval/model_egress.py magi/memory/hybrid_retrieval/statement_governance.py
  magi/memory/chat_association.py magi/memory/chat_turn_links.py
  magi/memory/history_imports/models.py magi/memory/hybrid_retrieval/evidence
  magi/memory/history_discovery.py magi/memory/history_scan.py magi/memory/history_ranking.py
  magi/memory/history_anchor.py magi/memory/history_signals.py
  magi/memory/hybrid_retrieval/models.py magi/memory/hybrid_retrieval/protocols.py
  magi/memory/hybrid_retrieval/l2_subdomain_retrievers.py
  magi/memory/retrieval_projection.py magi/memory/retrieval_projection_summary.py
  magi/memory/hybrid_retrieval/reducers magi/memory/l0/contracts.py
  magi/memory/l0/working/projection.py magi/memory/hybrid_retrieval/planned_mentions.py
  magi/memory/hybrid_retrieval/query_temporal.py magi/memory/hybrid_retrieval/recall_shape.py
  magi/memory/embedding/derived_store.py magi/memory/embedding/embedding_pipeline.py
  magi/memory/embedding/vector_admin.py magi/memory/l2/edge_embedding_drain.py
  magi/memory/store_l2_operations.py magi/memory/store_lifecycle.py
  magi/memory/l3/embeddings magi/memory/l4/embeddings
  magi/memory/l1/embedding_contracts.py magi/memory/l1/maintenance_contracts.py
  magi/memory/l1/overview_contracts.py magi/memory/l2/corrections/models.py
  magi/memory/l2/corrections/ports.py magi/memory/l2/experiences/models.py
  magi/memory/l2/experiences/chapter_membership.py magi/memory/l2/experiences/curation.py
  magi/memory/l2/experiences/curation_drafts.py magi/memory/l2/experiences/curation_reader.py
  magi/memory/l2/experiences/organization.py magi/memory/l2/experiences/store.py
  magi/memory/l2/experiences/source_event_forgetting.py
  magi/memory/l2/models.py
  magi/memory/l2/assertions magi/memory/l2/storage magi/memory/l2/episode_formation.py
  magi/memory/hybrid_retrieval/entity_semantic_builder.py magi/memory/unified_store.py
  magi/memory/l2/pipeline/runtime.py magi/memory/l2/pipeline/state.py
  magi/memory/l2/pipeline/entities magi/memory/l2/pipeline/extraction.py magi/memory/l2/pipeline/validation
  magi/memory/l2/pipeline/extraction_contracts.py magi/memory/l2/reviews magi/memory/l3/models.py
  magi/memory/l3/summary_output.py magi/memory/l3/temporal_llm_service.py
  magi/memory/l3/temporal_prompt_renderer.py magi/memory/l3/temporal_model_client.py
  magi/memory/l3/topic_llm_service.py magi/memory/l3/temporal_policy.py
  magi/memory/layers magi/memory/portability/models.py magi/memory/portrait
  magi/memory/post_turn_contracts.py magi/context/user_profile_service.py
  # plugins
  magi/plugins/base.py magi/plugins/connection_settings.py magi/plugins/contracts.py
  magi/plugins/history_importers.py magi/plugins/i18n.py magi/plugins/icon_assets.py
  magi/plugins/install_admission.py magi/plugins/library_upgrade_plan.py
  magi/plugins/operations.py magi/plugins/operation_authorization.py magi/core/json_schema.py
  magi/plugins/host_services.py "$ROOT_DIR/sdk/src/magi_plugin_sdk/capabilities.py"
  magi/plugins/process_proxies.py magi/awareness/ingestion_gateway.py magi/awareness/source_projection.py
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/sources.py"
  magi/plugins/operation_progress.py magi/plugins/package_integrity.py
  magi/plugins/process_confinement.py magi/plugins/process_invocation.py magi/plugins/provider.py
  magi/plugins/provisional_dependencies.py magi/plugins/registry_provenance.py
  magi/plugins/settings_service.py magi/plugins/storage_proxy.py magi/plugins/storage_registry.py
  magi/plugins/storage_runtime.py magi/plugins/user_content_clear_checkpoint.py
  # runtime_trace
  magi/runtime_trace/chat_trace magi/runtime_trace/context_sent.py magi/runtime_trace/contracts.py magi/runtime_trace/ids.py
  magi/runtime_trace/writer.py magi/runtime_trace/trace_records.py
  magi/runtime_trace/timing.py magi/runtime_trace/notification_payloads.py
  # scheduler
  magi/scheduler/contracts.py
  # timeline
  magi/timeline/standout
  magi/timeline/device_reads.py magi/timeline/context_bundle_builder.py
  magi/timeline/experiences/suggestions.py magi/timeline/lifecycle.py magi/timeline/service.py
  # tools
  magi/tools
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/tools.py"
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/providers.py"
  "$ROOT_DIR/sdk/src/magi_plugin_sdk/capability_tools.py"
  # user_profile
  magi/user_profile
)

"$PYTHON_BIN" - "${STRICT_ASYNC_FILES[@]}" "${STRICT_STORAGE_FILES[@]}" \
  "${TYPE_GATE_DIRS[@]}" "${TYPE_GATE_FILES[@]}" "${BOUNDARY_TARGETS[@]}" <<'PY'
from pathlib import Path
import sys

targets = {Path(path).resolve() for path in sys.argv[1:]}
sources = {path for path in Path("magi").resolve().rglob("*.py") if path.name != "__init__.py"}
covered = {path for path in sources if path in targets or any(parent in targets for parent in path.parents)}
ratio = len(covered) / len(sources)
if len(covered) < 750 or ratio < 0.4:
    sys.exit(f"Too few backend sources checked by mypy: {len(covered)}/{len(sources)} ({ratio:.1%})")
print(f"Backend sources checked by mypy: {len(covered)}/{len(sources)} ({ratio:.1%})")
PY

"$PYTHON_BIN" -m mypy --config-file ../pyproject.toml \
  --cache-dir "${MYPY_CACHE_DIR:-.mypy_cache}/product_boundaries" \
  --explicit-package-bases --follow-imports=silent \
  --exclude '(^|[/\\])__init__\.py$' \
  "${BOUNDARY_TARGETS[@]}"
