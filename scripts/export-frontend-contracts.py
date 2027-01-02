#!/usr/bin/env python3
"""Export response contracts from the production configuration models."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from pydantic import TypeAdapter
from pydantic.json_schema import GenerateJsonSchema, models_json_schema
from pydantic_core import core_schema

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))
sys.path.insert(0, str(ROOT / "sdk" / "src"))
sys.path.insert(0, str(ROOT / "chat-storage" / "src"))


class ResponseJsonSchema(GenerateJsonSchema):
    """Describe full model serialization, including default-valued fields."""

    def field_is_required(
        self,
        field: core_schema.ModelField | core_schema.DataclassField | core_schema.TypedDictField,
        total: bool,
    ) -> bool:
        if self.mode == "serialization" and field["type"] in {"model-field", "dataclass-field"}:
            return field.get("serialization_exclude_if") is None
        return super().field_is_required(field, total)


def build_contract() -> dict:
    from magi.api.routers.config import config_router
    from magi.api.routers.config_schemas import (
        ConfigResponse,
        OnboardingStatusResponse,
        OnboardingTemplateResponse,
        PrivacyFilterTestResponse,
        SecurityStatusResponse,
    )
    from magi.api.routers.tools import (
        ToolConfigResponse,
        ToolsListResponse,
        tools_router,
    )
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    from magi.api.routers.code_agent import (
        code_agent_router, CodeAgentSettingsResponse, CodeAgentProbeResponse,
    )
    from magi.api.routers.hooks import HooksListResponse, hooks_router

    from magi.api.routers.commands import (
        CommandRunResult, ListCommandsResponse, RunSkillAsBackgroundResponse, commands_router,
    )
    public_commands = _build_public_router(commands_router, _PUBLIC_ROUTE_METHODS["commands"])
    for method, path, model in [
        ("GET", "/", ListCommandsResponse), ("POST", "/run", CommandRunResult),
        ("POST", "/run-skill-as-background", RunSkillAsBackgroundResponse),
    ]:
        if not any(route.path == path and method in route.methods and route.response_model is model
                   for route in public_commands.routes):
            raise RuntimeError(f"Command contract is missing from the public router: {path}")

    public_hooks = _build_public_router(hooks_router, _PUBLIC_ROUTE_METHODS["hooks"])
    if not any(route.path == "/api/hooks" and "GET" in route.methods
               and route.response_model is HooksListResponse for route in public_hooks.routes):
        raise RuntimeError("Hook inventory is missing from the public router")

    public_code = _build_public_router(code_agent_router, _PUBLIC_ROUTE_METHODS["code_agent"])
    for method, path, model in [
        ("GET", "/settings", CodeAgentSettingsResponse), ("PATCH", "/settings", CodeAgentSettingsResponse),
        ("POST", "/settings/reset", CodeAgentSettingsResponse),
        ("GET", "/probe", CodeAgentProbeResponse), ("POST", "/rescan", CodeAgentProbeResponse),
    ]:
        if not any(route.path == path and method in route.methods and route.response_model is model for route in public_code.routes):
            raise RuntimeError(f"Code tool settings contract is not exposed: {method} {path}")

    public = _build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"])
    contracts = {
        ("GET", "/"): ConfigResponse,
        ("PUT", "/"): ConfigResponse,
        ("PUT", "/preferences/language"): ConfigResponse,
        ("GET", "/template"): ConfigResponse,
        ("PUT", "/onboarding-draft"): ConfigResponse,
        ("POST", "/onboarding-prepare"): ConfigResponse,
        ("POST", "/onboarding-complete"): ConfigResponse,
        ("GET", "/onboarding-status"): OnboardingStatusResponse,
        ("GET", "/onboarding-template"): OnboardingTemplateResponse,
        ("GET", "/security-status"): SecurityStatusResponse,
        ("POST", "/privacy-filter/test"): PrivacyFilterTestResponse,
    }
    for (method, path), model in contracts.items():
        route = next((route for route in public.routes if route.path == path and method in route.methods), None)
        if route is None or route.response_model is not model:
            raise RuntimeError(f"Configuration contract is not exposed by the public router: {method} {path}")
        if route.response_model_exclude_none or route.response_model_exclude_unset or route.response_model_exclude_defaults:
            raise RuntimeError(f"Configuration response must serialize complete fields: {method} {path}")

    public_tools = _build_public_router(tools_router, _PUBLIC_ROUTE_METHODS["tools"])
    for path, model in [("/config", ToolsListResponse), ("/{tool_name}/config", ToolConfigResponse)]:
        if not any(route.path == path and "GET" in route.methods and route.response_model is model for route in public_tools.routes):
            raise RuntimeError(f"Tool configuration contract is not exposed: {path}")

    _, document = models_json_schema(
        [(model, "serialization") for model in (
            ConfigResponse,
            OnboardingStatusResponse,
            OnboardingTemplateResponse,
            SecurityStatusResponse,
            PrivacyFilterTestResponse,
            ToolConfigResponse,
            ToolsListResponse,
            CodeAgentSettingsResponse,
            CodeAgentProbeResponse,
            HooksListResponse,
            CommandRunResult,
            ListCommandsResponse,
            RunSkillAsBackgroundResponse,
        )],
        schema_generator=ResponseJsonSchema,
        ref_template="#/components/schemas/{model}",
    )
    return {
        "openapi": "3.1.0",
        "info": {"title": "Magi configuration response contracts", "version": "1"},
        "paths": {},
        "components": {"schemas": document["$defs"]},
    }


def build_examples() -> dict:
    from magi.api.routers.commands import CommandRunResult, ListCommandsResponse, RunSkillAsBackgroundResponse
    from magi.core.command_models import CommandDescriptor
    from magi.api.routers.hooks import HooksListResponse
    from magi.hooks.registry import HookDescription
    from magi_plugin_sdk.hooks import HookEventType
    from magi.api.routers.config_schemas import (
        ConfigResponse,
        LLMProviderConfigModel,
        OnboardingStatusDataModel,
        OnboardingStatusResponse,
        OnboardingTemplateDataModel,
        OnboardingTemplateResponse,
        PrivacyFilterTestDataModel,
        PrivacyRecipientSettings,
        PrivacyFilterTestResponse,
        SecretStorageStatusModel,
        SecurityStatusDataModel,
        SecurityStatusResponse,
        SystemConfigModel,
    )
    from magi.api.routers.tools import ToolConfigResponse, ToolConfigSpecResponse

    from magi.api.routers.code_agent import CodeAgentSettingsResponse, CodeAgentProbeResponse, CodeAgentProbeResults
    from magi.tools.code_agent.settings import CodeAgentSettings
    from magi.tools.code_agent.contracts import ProbeResult
    from magi.config.models import LLMModelMetadataOverrideSettings
    from magi.config.pricing_models import LLMModelCostModel, LLMPricingRule
    from magi.core.reasoning import ReasoningEffort, ReasoningOptions

    config = SystemConfigModel()
    config.memory.db_path = "/fixture/magi/data/memory"
    config.memory.archive_path = "/fixture/magi/data/memory/archive"
    config.preferences.default_chat_workspace_path = "/fixture/magi/chat-workspace"
    config.llm.providers["openai"] = LLMProviderConfigModel()
    config.llm.core_reasoning = ReasoningOptions(
        model_key="a" * 64, efforts=(ReasoningEffort.LOW, ReasoningEffort.HIGH)
    )
    config.llm.providers["openai"].model_metadata_overrides["fixture-model"] = LLMModelMetadataOverrideSettings(
        cost=LLMModelCostModel(input_per_million_tokens=2, output_per_million_tokens=10,
            rules=[LLMPricingRule(min_input_tokens=272001, rates={"input_per_million_tokens": 4})]),
    )
    for selection in config.llm.selections.values():
        selection.provider_id = "openai"
        selection.model = "fixture-model"
    return {
        "commands": ListCommandsResponse(data=[
            CommandDescriptor(name="echo", kind="tool", execution_owner="command_runner"),
        ]).model_dump(mode="json"),
        "commandResult": CommandRunResult(
            success=True, message_id="msg_2", invocation_message_id="msg_1", output="example",
            error=None, error_code=None, execution_time_ms=120,
        ).model_dump(mode="json"),
        "backgroundSkill": RunSkillAsBackgroundResponse(
            task_id="task", title="Demo", invocation_text="/demo", selected_tools=["read"],
            pending_message_id="msg_3",
        ).model_dump(mode="json"),
        "hooks": HooksListResponse(entries=[
            HookDescription(HookEventType.PRE_TOOL_USE, "bash", "hooks.json:PreToolUse"),
            HookDescription(HookEventType.USER_PROMPT_SUBMIT, None, "plugin:sample:demo"),
        ]).model_dump(mode="json"),
        "codeAgentSettings": CodeAgentSettingsResponse(settings=CodeAgentSettings(), workspace_used=None, revision="a" * 64).model_dump(mode="json"),
        "codeAgentProbe": CodeAgentProbeResponse(results=CodeAgentProbeResults(**{
            name: ProbeResult(name=name, installed=False, binary_path=None, version=None, detected_at=1, error=None, extras={})
            for name in ("claude_code", "codex")
        })).model_dump(mode="json"),
        "tool": ToolConfigResponse(
            name="fixture-tool", revision="a" * 64, configurable=True, display_name="Fixture tool", description="Contract fixture", category="file",
            config_specs=[ToolConfigSpecResponse(path="limit", type="integer", default=5)],
            current_values={"limit": 5},
        ).model_dump(mode="json"),
        "config": ConfigResponse(success=True, message="OK", data=config).model_dump(mode="json"),
        "failure": ConfigResponse(success=False, message="Configuration unavailable").model_dump(mode="json"),
        "onboardingStatus": OnboardingStatusResponse(
            success=True, message="OK", data=OnboardingStatusDataModel(completed=False),
        ).model_dump(mode="json"),
        "onboardingTemplate": OnboardingTemplateResponse(
            success=True, message="OK", data=OnboardingTemplateDataModel(config=config),
        ).model_dump(mode="json"),
        "securityStatus": SecurityStatusResponse(
            success=True,
            message="OK",
            data=SecurityStatusDataModel(
                secret_storage=SecretStorageStatusModel(
                    backend="macos_keychain",
                    secure=True,
                    detail="macOS Keychain Services active",
                ),
                privacy_filter_enabled=True,
                default_action="local_only",
                redact_cloud_egress=True,
                blocked_domain_count=len(config.memory.privacy_filter.blocked_domain_patterns),
                blocked_path_count=len(config.memory.privacy_filter.blocked_path_patterns),
            ),
        ).model_dump(mode="json"),
        "privacyFilterTest": PrivacyFilterTestResponse(
            success=True,
            message="OK",
            data=PrivacyFilterTestDataModel(
                recipients=PrivacyRecipientSettings(
                    core="remote_or_unknown", auxiliary="remote_or_unknown", memory_summarizer="remote_or_unknown",
                    embedding="off", vector_storage="service",
                ),
                action="local_only",
                matched_rule="*.bank",
                reason="blocked_domain_pattern",
                evaluated_rules="draft",
                chat_llm_is_local=False,
                cloud_egress_outcome="blocked_local_only",
                redacted_text="",
                was_redacted=False,
            ),
        ).model_dump(mode="json"),
    }


def build_plugin_contract() -> dict:
    from magi.api.routers.plugins_source_catalog import SourceCatalogResponse
    from magi.api.routers.plugins import plugins_router
    from magi.api.routers.plugins_connection_routes import (
        PluginConnectionResponse,
        PluginConnectionsResponse,
    )
    from magi.api.routers.plugins_schemas import (
        PluginInstallCandidateResponse,
        PluginInstallJobSnapshot,
        PluginInstallPlanRequest,
        PluginInstallPlanResponse,
        PluginInstallRequest,
        PluginPackageResponse,
        PluginRegistryApprovalRequest,
        PluginRegistryResponse,
        PluginSettingsActionRunResponse,
        PluginSettingsResourceResponse,
        PluginsListResponse,
    )
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    models = [
        PluginConnectionResponse,
        PluginConnectionsResponse,
        PluginPackageResponse,
        PluginInstallCandidateResponse,
        PluginInstallJobSnapshot,
        PluginRegistryResponse,
        PluginInstallPlanResponse,
        PluginSettingsActionRunResponse,
        PluginSettingsResourceResponse,
        PluginsListResponse,
        SourceCatalogResponse,
    ]
    public = _build_public_router(plugins_router, _PUBLIC_ROUTE_METHODS["plugins"])
    for model in models:
        if not any(route.response_model is model for route in public.routes):
            raise RuntimeError(
                f"Plugin contract is not exposed by the public router: {model.__name__}"
            )
    requests = [
        PluginInstallPlanRequest,
        PluginInstallRequest,
        PluginRegistryApprovalRequest,
    ]
    for model in requests:
        if not any(
            parameter.field_info.annotation is model
            for route in public.routes
            for parameter in route.dependant.body_params
        ):
            raise RuntimeError(
                f"Plugin request is not exposed by the public router: {model.__name__}"
            )
    _, document = models_json_schema(
        [(model, "serialization") for model in models]
        + [(model, "validation") for model in requests],
        schema_generator=ResponseJsonSchema,
        ref_template="#/components/schemas/{model}",
    )
    return {
        "openapi": "3.1.0",
        "info": {"title": "Magi plugin response contracts", "version": "1"},
        "paths": {},
        "components": {"schemas": document["$defs"]},
    }


def build_plugin_examples() -> dict:
    from magi.api.routers.plugins_source_catalog import SourceCatalogItem, SourceCatalogResponse
    from magi.api.routers.plugins_connection_routes import PluginConnectionResponse
    from magi.api.routers.plugins_schemas import (
        ExtensionFieldResponse,
        PluginContributionResponse,
        PluginInstallJobSnapshot,
        PluginManifestResponse,
        PluginPackageResponse,
        PluginSettingsActionRunResponse,
        PluginsListResponse,
    )

    package = PluginPackageResponse(
        manifest=PluginManifestResponse(
            protocol_version=2,
            min_sdk_version="0.2.0",
            execution_mode="restricted_process",
            settings_fields=[],
            plugin_id="fixture-source",
            name="Fixture source",
            version="1.0.0",
            description="Contract fixture",
            author="Magi",
            official=False,
            contribution_types=["source"],
            source="local",
            plugin_dir="/fixture",
            manifest_path="/fixture/plugin.toml",
        ),
        enabled=True,
        trusted=True,
        loaded=True,
        healthy=True,
        contributions=[
            PluginContributionResponse(
                plugin_id="fixture-source",
                contribution_id="source",
                contribution_type="source",
                display_name="Source",
                description="",
                surface="timeline",
                fields=[
                    ExtensionFieldResponse(
                        key="enabled", type="switch", label="Enabled", default=True
                    )
                ],
            )
        ],
        current_settings={"enabled": True},
    )
    from magi.plugins.contracts import PluginCapability, PluginRegistryEntry
    from magi.plugins.library_upgrade_plan import (
        RegistryInstallPlan,
        RegistryPackageChange,
    )

    entries = [
        PluginRegistryEntry(
            plugin_id="fixture_library",
            name="Shared library",
            version="2.0.0",
            kind="library",
            package_sha256="a" * 64,
        ),
        PluginRegistryEntry(
            plugin_id="fixture-source",
            name="Fixture source",
            version="2.0.0",
            depends_on=["fixture_library"],
            package_sha256="b" * 64,
        ),
        PluginRegistryEntry(
            plugin_id="fixture-consumer",
            name="Other consumer",
            version="2.0.0",
            depends_on=["fixture_library"],
            package_sha256="c" * 64,
            capabilities=[
                PluginCapability(
                    capability="network",
                    scope=["api.example.test"],
                    reason="Read remote entries",
                )
            ],
        ),
    ]
    plan = RegistryInstallPlan(
        target_id="fixture-source",
        update=True,
        registry_fingerprint="f" * 64,
        changes=tuple(
            RegistryPackageChange(
                entry=entry,
                action="update",
                reason="requested"
                if entry.plugin_id == "fixture-source"
                else "dependency of fixture-source"
                if entry.kind == "library"
                else "consumer of fixture_library",
                current_version="1.0.0",
                current_package_sha256="d" * 64,
                current_installed_package_sha256="e" * 64,
                current_dependency_package_sha256={
                    key: "d" * 64 for key in entry.depends_on
                },
                dependency_package_sha256={key: "a" * 64 for key in entry.depends_on},
            )
            for entry in entries
        ),
    )
    return {
        "source_catalog": SourceCatalogResponse(items=[SourceCatalogItem(
            plugin_id="fixture-source", name="Fixture source", installed=True,
            scope={"en": "Recent records", "zh": "近期记录"}, status="available",
        )], catalog_mode="full").model_dump(mode="json"),
        "plan": plan.to_dict(),
        "optional_field": ExtensionFieldResponse(
            key="optional_path", type="input", label="Optional path"
        ).model_dump(mode="json"),
        "connection": PluginConnectionResponse(
            connection_id="fixture-connection",
            plugin_id="fixture-source",
            display_name="Fixture account",
            readiness=[],
        ).model_dump(mode="json"),
        "package": package.model_dump(mode="json"),
        "list": PluginsListResponse(plugins=[package], total=1).model_dump(mode="json"),
        "job": PluginInstallJobSnapshot(
            job_id="fixture-job",
            operation="install",
            plugin_id="fixture-source",
            status="completed",
            stage="completed",
            message="Installed",
            progress_pct=100,
            result=package,
            created_at_ms=1000,
            updated_at_ms=2000,
            finished_at_ms=2000,
        ).model_dump(mode="json"),
        "action": PluginSettingsActionRunResponse(
            connection_id="fixture-connection",
            plugin_id="fixture-source",
            action_id="connect",
            session_id="fixture-action",
            status="succeeded",
            message="Connected",
            settings_updates={"configured": True},
        ).model_dump(mode="json"),
    }

def build_event_contract() -> dict:
    from magi.agent.background.presentation import BackgroundTaskView, BackgroundTaskEventView
    from magi.api.routers.messages_models import HistoryPageResponse, SessionPageResponse
    from magi.core.chat_read_models import ChatDisplayMessage, ChatSessionSummary
    from magi.tools.code_agent.contracts import DelegateResult, RunEvent

    models = [ChatDisplayMessage, ChatSessionSummary, HistoryPageResponse, SessionPageResponse, BackgroundTaskView, BackgroundTaskEventView, RunEvent, DelegateResult]
    _, definitions = ResponseJsonSchema(ref_template="#/components/schemas/{model}").generate_definitions([
        (model.__name__, "serialization", TypeAdapter(model).core_schema) for model in models
    ])
    return {
        "openapi": "3.1.0",
        "info": {"title": "Magi chat and task serialization contracts", "version": "1"},
        "paths": {}, "components": {"schemas": definitions},
    }


def build_event_examples() -> dict:
    from unittest.mock import patch

    from magi.agent.background.contracts import (
        BackgroundTask,
        BackgroundTaskSpec,
        BackgroundTaskStatus,
    )
    from magi.api.routers.messages_models import HistoryPageResponse, SessionPageResponse
    from magi.core.chat_read_models import ChatDisplayMessage, ChatSessionSummary
    from magi.core.client_events import ProductMessageIdentity
    from magi_plugin_sdk.delivery import DeliveryChunk, DeliveryContent
    from magi.runtime_trace import notification_payloads as notifications
    from magi.tools.code_agent.contracts import DelegateResult, DiffStats, RunEvent

    message = ChatDisplayMessage(
        role="assistant", content="Hello", timestamp=1000, kind="assistant", attachments=[],
        message_id="fixture-message", message_kind="assistant_final", turn_id="fixture-turn",
    )
    session = ChatSessionSummary(
        session_id="fixture-session", title="Chat", last_message_preview="Hello",
        last_user_message_preview="Hi", title_overridden=False, last_timestamp=1000, message_count=2,
    )
    from magi.agent.background.presentation import BackgroundTaskView
    from magi_plugin_sdk.run_trigger import RunTrigger
    task = BackgroundTask(
        task_id="fixture-task", spec=BackgroundTaskSpec(
            user_id="fixture-user", session_id="fixture-session", origin_turn_id="fixture-turn",
            title="Task", goal="Inspect workspace", run_id="fixture-run",
            trigger=RunTrigger("user_message", "chat_sse", "fixture-user", "foreground"),
        ), status=BackgroundTaskStatus.SUSPENDED_WAITING_USER, created_at=1.0, updated_at=1.0,
    )
    with patch.object(notifications.time, "time", return_value=1.0):
        return {
            "message": message.to_dict(), "session": session.to_dict(), "task": BackgroundTaskView.from_task(task, can_retry=False).model_dump(mode="json"),
            "historyPage": HistoryPageResponse(
                user_id="fixture-user", session_id=session.session_id, messages=[message], count=1,
                history_version=1, context_usage=None, revision="fixture:1", not_modified=False,
                has_more=False, next_before=None,
            ).model_dump(mode="json"),
            "sessionPage": SessionPageResponse(
                user_id="fixture-user", sessions=[session], count=1, revision="fixture:1",
                not_modified=False, has_more=False, next_before=None,
            ).model_dump(mode="json"),
            "runEvent": RunEvent(kind="status", ts_ms=1000, payload={"text": "Working"}).model_dump(mode="json"),
            "delegateResult": DelegateResult(
                delegation_id="fixture-delegation", success=True, exit_code=0, duration_ms=100,
                adapter="codex", diff_path=None, diff_stats=DiffStats(), summary="Completed",
                logs_path="/fixture/logs", events_path="/fixture/events", error=None, cost=None,
            ).model_dump(mode="json"),
            "upsert": notifications.chat_message_upsert_payload(
                user_id="fixture-user", session_id=session.session_id, message_id=message.message_id,
                message=message, session_summary=session,
            ),
            "hidden": notifications.chat_message_hidden_payload(
                user_id="fixture-user", session_id=session.session_id, message_id=message.message_id,
                session_summary=session,
            ),
            "memoryProjected": ProductMessageIdentity(
                user_id="fixture-user", session_id=session.session_id, message_id=message.message_id,
            ).model_dump(),
            "response": notifications.agent_response_payload(
                user_id="fixture-user", session_id=session.session_id,
                reply=DeliveryContent(text="Hello", turn_id="fixture-turn", message_id=message.message_id,
                                      message_kind=message.message_kind),
            ),
            "chunk": notifications.agent_response_chunk_payload(
                user_id="fixture-user", session_id=session.session_id,
                chunk=DeliveryChunk.model_validate({
                    "turn_id": "fixture-turn", "event": {"kind": "text_delta", "text": "Hello"}, "seq": 1,
                }),
            ),
            "usage": notifications.context_usage_payload(
                user_id="fixture-user", session_id=session.session_id, turn_id="fixture-turn",
                context_usage={
                    "used_tokens": 100, "context_window": 8192, "input_capacity": 7168,
                    "compaction_threshold": 6144, "measurement": "actual", "updated_at_ms": 1000,
                },
            ),
            "presentation": notifications.turn_ux_plan_payload(
                user_id="fixture-user", session_id=session.session_id, turn_id="fixture-turn",
                ux_plan={"assistant_surface_mode": "reaction_only", "reaction_emoji": "👌"}, timestamp_ms=1000,
            ),
            "control": notifications.execution_control_payload(
                user_id="fixture-user", session_id=session.session_id, turn_id="fixture-turn",
                run_id="fixture-run", state="cancelling", can_cancel=False, label=None,
            ),
        }


def lifecycle_models_and_routes():
    from magi.api.routers.memory import memory_router
    from magi.api.routers.memory.storage_routes import MemoryStorageReport, HistoryCacheUsage
    from magi.api.routers.memory.clear import ClearMemoryResponseModel
    from magi.api.routers.memory.history_import_routes import (
        HistoryImportAppendResponse, HistoryImportJobResponse, HistoryImportEventsResponse,
        HistoryImporterResponse, HistoryImportSourcePreviewResponse,
    )
    from magi.api.routers.memory.schemas import (
        DeleteL1EventResponse,
        ForgetEntityResponse,
        ForgetEpisodeResponse,
        ForgetSourcePreview,
        ForgetSourceResponse,
    )
    from magi.api.routers.messages import user_messages_router
    from magi.api.routers.messages_models import ClearHistoryResponse, DeleteMessageResponse, DeleteSessionResponse
    from magi.memory.portability.operations import MemoryPortabilityOperation

    memory_routes = {
        ("GET", "/storage"): MemoryStorageReport,
        ("DELETE", "/history-cache"): HistoryCacheUsage,
        ("POST", "/history-imports/markdown/preview"): HistoryImportJobResponse,
        ("POST", "/history-imports/{job_id}/markdown/append"): HistoryImportAppendResponse,
        ("GET", "/history-imports/importers"): list[HistoryImporterResponse],
        ("GET", "/history-imports/{job_id}/source-preview"): HistoryImportSourcePreviewResponse,
        ("GET", "/history-imports"): list[HistoryImportJobResponse],
        ("GET", "/history-imports/{job_id}"): HistoryImportJobResponse,
        ("GET", "/history-imports/{job_id}/events"): HistoryImportEventsResponse,
        ("PATCH", "/history-imports/{job_id}/selection"): HistoryImportJobResponse,
        ("POST", "/history-imports/{job_id}/confirm"): HistoryImportJobResponse,
        ("POST", "/history-imports/{job_id}/resume"): HistoryImportJobResponse,
        ("POST", "/portability/backups"): MemoryPortabilityOperation,
        ("POST", "/portability/exports"): MemoryPortabilityOperation,
        ("POST", "/portability/restores/inspect"): MemoryPortabilityOperation,
        ("POST", "/portability/restores/{candidate_id}/confirm"): MemoryPortabilityOperation,
        ("GET", "/portability/operations/{operation_id}"): MemoryPortabilityOperation,
        ("GET", "/portability/operations/active"): MemoryPortabilityOperation | None,
        ("GET", "/portability/operations/latest"): MemoryPortabilityOperation | None,
        ("DELETE", "/clear"): ClearMemoryResponseModel,
        ("DELETE", "/l1/events/{event_id}"): DeleteL1EventResponse,
        ("POST", "/forget/entity"): ForgetEntityResponse,
        ("POST", "/forget/time-range"): ForgetEntityResponse,
        ("POST", "/forget/episode"): ForgetEpisodeResponse,
        ("POST", "/forget/source/preview"): ForgetSourcePreview,
        ("POST", "/forget/source"): ForgetSourceResponse,
    }
    message_routes = {
        ("POST", "/history/clear"): ClearHistoryResponse,
        ("DELETE", "/session/{session_id}/message/{message_id}"): DeleteMessageResponse,
        ("DELETE", "/session/{session_id}"): DeleteSessionResponse,
    }
    models = [MemoryStorageReport, HistoryCacheUsage, HistoryImportAppendResponse, HistoryImportJobResponse, HistoryImporterResponse,
              HistoryImportSourcePreviewResponse, HistoryImportEventsResponse, MemoryPortabilityOperation, ClearMemoryResponseModel,
              DeleteL1EventResponse, ForgetEntityResponse, ForgetEpisodeResponse, ForgetSourcePreview, ForgetSourceResponse,
              ClearHistoryResponse, DeleteMessageResponse, DeleteSessionResponse]
    return models, [("memory", memory_router, memory_routes), ("messages", user_messages_router, message_routes)]


def build_lifecycle_contract() -> dict:
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    models, groups = lifecycle_models_and_routes()
    for group, router, contracts in groups:
        public = _build_public_router(router, _PUBLIC_ROUTE_METHODS[group])
        for (method, path), model in contracts.items():
            route = next((route for route in public.routes if route.path == path and method in route.methods), None)
            if route is None or route.response_model != model:
                raise RuntimeError(f"Lifecycle response contract is not exposed: {method} {group}{path}")
            if route.response_model_exclude_none or route.response_model_exclude_unset or route.response_model_exclude_defaults:
                raise RuntimeError(f"Lifecycle response must serialize complete fields: {group}{path}")
    _, document = models_json_schema(
        [(model, "serialization") for model in models], schema_generator=ResponseJsonSchema,
        ref_template="#/components/schemas/{model}",
    )
    return {"openapi": "3.1.0", "info": {"title": "Magi data lifecycle response contracts", "version": "1"},
            "paths": {}, "components": {"schemas": document["$defs"]}}


def build_lifecycle_examples() -> dict:
    from magi.api.routers.memory.storage_routes import MemoryStorageReport, HistoryCacheUsage
    from magi.api.routers.memory.clear import ClearMemoryResponseModel, build_clear_memory_response
    from magi.api.routers.memory.history_import_routes import (
        _response, HistoryImportAppendResponse, HistoryImporterResponse,
        HistoryImportSourcePreviewResponse, HistoryImportEventsResponse,
    )
    from magi.api.routers.memory.schemas import (
        DeleteL1EventResponse,
        ForgetEntityResponse,
        ForgetEpisodeResponse,
        ForgetSourcePreview,
        ForgetSourceResponse,
    )
    from magi.api.routers.messages_models import ClearHistoryResponse, DeleteMessageResponse, DeleteSessionResponse
    from magi.memory.history_imports.models import HistoryImportJob, HistoryImportParticipant, HistoryImportSourceSummary
    from magi.memory.portability.operations import MemoryPortabilityOperation, ReadyMemoryRestoreInspection

    job = _response(HistoryImportJob(
        job_id="fixture-import", source_type="markdown", source_fingerprint="fixture-fingerprint",
        source_ids=["fixture-source"], included_source_ids=["fixture-source"], detected_kind="document",
        status="preview_ready", total_records=1, meaningful_records=1, quick_target_records=1, quick_max_records=10,
        quick_imported_count=0, imported_count=0, projected_count=0, projection_target_count=0,
        self_participant_ids=[], warnings=[],
        quick_ready=False, created_at=1.0, updated_at=1.0,
        participants=[HistoryImportParticipant("document_author", "Author", 1, 1, "A note")],
        sources=[HistoryImportSourceSummary("fixture-source", "note.md", "document", 1, 1, 1.0, 1.0, "exact", "A note", True)],
    ))
    operation = MemoryPortabilityOperation(operation_id="fixture-export", kind="export", created_at="2026-09-05T00:00:00Z")
    inspection = ReadyMemoryRestoreInspection(
        state="ready", candidate_id="fixture-candidate", encrypted=False, format_version=1, magi_version="0.1.29",
        created_at="2026-09-05T00:00:00Z", scope=["l1"], record_counts={"l1": 1}, compatibility="compatible",
        warnings=[], expires_at="2026-09-05T01:00:00Z", source_fingerprint="fixture-fingerprint",
    )
    return {
        "importJob": job.model_dump(mode="json"),
        "importEvents": HistoryImportEventsResponse.model_validate({
            "job_id": "fixture-import",
            "items": [{
                "event_id": "fixture-event", "event_type": "history_import.document",
                "source": "history_import", "author_type": "user", "timestamp": 1.0,
                "content": "A note", "metadata_json": {"history_import": {"source_kind": "document"}},
            }],
        }).model_dump(mode="json"),
        "sourcePreview": HistoryImportSourcePreviewResponse(source_id="fixture-source", source_name="note.md", detected_kind="document", records=[], truncated=False).model_dump(mode="json"),
        "importAppend": HistoryImportAppendResponse(job=job, added_source_count=1, duplicate_source_count=0).model_dump(mode="json"),
        "importer": HistoryImporterResponse(connection_id="fixture-connection", connection_display_name="Fixture", plugin_id="fixture-plugin", importer_id="history", display_name="History",
            display_name_i18n={}, description="Import history", description_i18n={}, accepted_extensions=[".json"],
            participant_identity_scope="source", export_help_url=None, month_timezone=None).model_dump(mode="json"),
        "operation": operation.model_dump(mode="json"),
        "completedExport": operation.model_copy(update={"status": "succeeded", "phase": "completed", "progress_percent": 100.0,
            "output_path": "/fixture/export.zip", "file_size_bytes": 42, "completed_at": "2026-09-05T00:01:00Z"}).model_dump(mode="json"),
        "inspection": MemoryPortabilityOperation(operation_id="fixture-inspect", kind="inspect", status="succeeded",
            created_at="2026-09-05T00:00:00Z", inspection=inspection).model_dump(mode="json"),
        "memoryStorage": MemoryStorageReport.model_validate({
            "disk": {"active": 65536, "archives": 0, "models": 0, "resources": 0, "backups": 0,
                     "active_pages": {"vectors": 8192, "full_text": 4096, "other_indexes": 4096, "reusable": 0},
                     "semantic": {"active_events": 3, "active_chunk_events": 2, "active_chunks": 3,
                                  "active_chunk_floor": 4, "archived_events": 0, "archived_vector_events": 0,
                                  "archived_chunks": 0, "dimension": 512, "estimated_vector_bytes": 8192},
                     "archive_pages": {"vectors": 0, "full_text": 0, "other_indexes": 0, "reusable": 0}},
            "cache": {"used_bytes": 8192, "budget_bytes": 167772160}, "inspected": True,
        }).model_dump(mode="json"),
        "historyCache": HistoryCacheUsage(used_bytes=0, budget_bytes=167772160).model_dump(mode="json"),
        "clearMemory": ClearMemoryResponseModel.model_validate(build_clear_memory_response(
            l0_count=1, l1_count=2, l2_count=3, l3_count=0, l4_count=0, chat_context_count=1)).model_dump(mode="json"),
        "deleteEvent": DeleteL1EventResponse(event_id="fixture-event", deleted=True, deletion_scope="source_event").model_dump(mode="json"),
        "forgetEntity": ForgetEntityResponse(l2_counts={"entities": 1}, l1_events_deleted=1).model_dump(mode="json"),
        "forgetEpisode": ForgetEpisodeResponse(episode_id="fixture-episode", event_ids=["fixture-event"], l1_events_deleted=1).model_dump(mode="json"),
        "forgetSourcePreview": ForgetSourcePreview(source_name="chrome_history", connection_id="conn-chrome", record_count=4, preview_token="f" * 64).model_dump(mode="json"),
        "forgetSource": ForgetSourceResponse(source_name="chrome_history", connection_id="conn-chrome", l1_events_deleted=3, archived_events_deleted=1).model_dump(mode="json"),
        "clearHistory": ClearHistoryResponse(success=True, message="Cleared", user_id="fixture-user", session_id="fixture-session",
            cleared_message_ids=["fixture-message"], cleared_turn_ids=["fixture-turn"]).model_dump(mode="json"),
        "deleteMessage": DeleteMessageResponse(success=True, user_id="fixture-user", session_id="fixture-session",
            deleted_message_id="fixture-message").model_dump(mode="json"),
        "deleteSession": DeleteSessionResponse(success=True, user_id="fixture-user", deleted_session_id="fixture-session").model_dump(mode="json"),
    }



def build_entity_identity_contract() -> dict:
    from magi.memory.l2.entities.governance_models import (
        EntityChangeCommand, EntityChangeApplyRequest, EntityChangePreview, EntityChangeResult,
        EntityIdentityAudit, EntityTypeReviewGroups, EntityReviewRejectRequest, EntityReviewRejectResult,
        EntityReviewKeepRequest, EntityReviewKeepResult, EntityReviewKeepBatchRequest, EntityReviewKeepBatchResult,
    )
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.api.routers.memory import memory_router

    contracts = {
        ("POST", "/l2/entities/changes/preview"): EntityChangePreview,
        ("POST", "/l2/entities/changes/apply"): EntityChangeResult,
        ("GET", "/l2/entities/reviews"): EntityTypeReviewGroups,
        ("POST", "/l2/entities/reviews/keep"): EntityReviewKeepResult,
        ("POST", "/l2/entities/reviews/keep-batch"): EntityReviewKeepBatchResult,
        ("POST", "/l2/entities/reviews/{review_id}/reject"): EntityReviewRejectResult,
        ("GET", "/l2/entities/identity-audit"): EntityIdentityAudit,
    }
    public = _build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"])
    for (method, path), model in contracts.items():
        if not any(route.path == path and method in route.methods and route.response_model is model for route in public.routes):
            raise RuntimeError(f"Entity identity contract is not exposed: {method} {path}")
    models = list(contracts.values()) + [EntityChangeCommand, EntityChangeApplyRequest, EntityReviewRejectRequest, EntityReviewKeepRequest, EntityReviewKeepBatchRequest]
    _, document = models_json_schema([(model, "serialization") for model in models], schema_generator=ResponseJsonSchema, ref_template="#/components/schemas/{model}")
    return {"openapi": "3.1.0", "info": {"title": "Magi entity identity contracts", "version": "1"}, "paths": {}, "components": {"schemas": document["$defs"]}}


def build_entity_identity_examples() -> dict:
    from magi.memory.l2.entities.governance_models import (
        EntityChangeCommand, EntityChangePreview, EntityChangeImpact, EntityChangeResult, IdentityEntity,
    )
    command = EntityChangeCommand(kind="type_correction", entity_id="entity:apple", new_type="food")
    preview = EntityChangePreview(command=command,
        entity=IdentityEntity(entity_id="entity:apple", canonical_name="苹果", entity_type="other"),
        fingerprint="a" * 64,
        impact=EntityChangeImpact(relationships=1, assertions=1, mentions=1, claims=1, corrections=0, source_bindings=0, affected_subjects=1),
        correction_history_may_block_revert=False, evidence_event_ids={"entity:apple": ["fixture-event"]})
    result = EntityChangeResult(operation_id="fixture-operation", kind=command.kind,
        entity_id=command.entity_id, current_type="food", impact=preview.impact)
    return {"preview": preview.model_dump(mode="json"), "result": result.model_dump(mode="json")}


def build_asr_contract() -> dict:
    from magi.api.routers.asr import asr_router
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.speech.asr.contracts import ASRJob, ASRStatus, ASRModel, ASRModels
    public = _build_public_router(asr_router, _PUBLIC_ROUTE_METHODS["asr"])
    models = [ASRJob, ASRStatus, ASRModel, ASRModels]
    for model in models:
        if not any(route.response_model is model for route in public.routes):
            raise RuntimeError(f"ASR contract is not exposed: {model.__name__}")
    _, document = models_json_schema([(model, "serialization") for model in models],
        schema_generator=ResponseJsonSchema, ref_template="#/components/schemas/{model}")
    return {"openapi": "3.1.0", "info": {"title": "Magi ASR contracts", "version": "1"},
            "paths": {}, "components": {"schemas": document["$defs"]}}


def build_entity_type_metadata() -> list[dict]:
    from dataclasses import asdict
    from magi.memory.l2.entity_types import ENTITY_TYPES
    return [asdict(item) for item in ENTITY_TYPES]


def build_model_download_contract() -> dict:
    from magi.utils.model_download import ModelDownloadStatus
    from magi.api.routers import local_embedding, local_reranker
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    for module, name in ((local_embedding, "local_embedding"), (local_reranker, "local_reranker")):
        public = _build_public_router(getattr(module, name + "_router"), _PUBLIC_ROUTE_METHODS[name])
        for path, method in (("/models/{model_id}/status", "GET"), ("/models/{model_id}/download", "POST"), ("/models/{model_id}/download/cancel", "POST")):
            if not any(route.path == path and method in route.methods and route.response_model is module.DownloadStatusResponse for route in public.routes):
                raise RuntimeError(f"Model download contract is not exposed: {name} {path}")
    _, document = models_json_schema([(ModelDownloadStatus, "serialization")],
        schema_generator=ResponseJsonSchema, ref_template="#/components/schemas/{model}")
    return {"openapi": "3.1.0", "info": {"title": "Magi model download contracts", "version": "1"},
            "paths": {}, "components": {"schemas": document["$defs"]}}


def build_tts_contract() -> dict:
    from magi.speech.tts.contracts import (
        SynthesisRequest, SynthesisJob, TTSConfiguration, TTSConfigurationUpdate, TTSModelStatus, TTSDirectoryRequest,
    )
    from magi.api.routers.tts import tts_router
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    public = _build_public_router(tts_router, _PUBLIC_ROUTE_METHODS["tts"])
    if len(public.routes) != len(tts_router.routes):
        raise RuntimeError("TTS routes must all be public-router reachable")
    _, document = models_json_schema(
        [(model, "serialization") for model in (
            SynthesisRequest, SynthesisJob, TTSConfiguration, TTSConfigurationUpdate, TTSModelStatus, TTSDirectoryRequest,
        )], schema_generator=ResponseJsonSchema, ref_template="#/components/schemas/{model}")
    return {"openapi": "3.1.0", "info": {"title": "Magi TTS contracts", "version": "1"},
            "paths": {}, "components": {"schemas": document["$defs"]}}


def build_client_contract() -> dict:
    from fastapi.openapi.utils import get_openapi
    from magi.api.routers.messages import user_messages_router
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    public = _build_public_router(user_messages_router, _PUBLIC_ROUTE_METHODS["messages"])
    paths = {"/confirmation", "/session/{session_id}/turn/{turn_id}"}
    routes = [route for route in public.routes if route.path in paths]
    if {route.path for route in routes} != paths:
        raise RuntimeError("Client status contracts must be public-router reachable")
    result = get_openapi(title="Magi client product contracts", version="1", routes=routes)
    result["paths"] = {"/api/messages" + path: value for path, value in result["paths"].items()}
    return result


def build_device_contract() -> dict:
    from fastapi.openapi.utils import get_openapi
    from magi.api.routers.delivery import delivery_router
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.core.device_models import CapabilityIdentity

    public = _build_public_router(delivery_router, _PUBLIC_ROUTE_METHODS["delivery"])
    operations = {("/events", "POST"), ("/collector/{connection_id}", "GET"), ("/collector/{connection_id}", "POST")}
    routes = [route for route in public.routes if any((route.path, method) in operations for method in route.methods)]
    if {(route.path, method) for route in routes for method in route.methods} != operations:
        raise RuntimeError("Device contracts must be public-router reachable")
    result = get_openapi(title="Magi device capability contracts", version="1", routes=routes)
    result["components"]["schemas"]["CapabilityIdentity"] = CapabilityIdentity.model_json_schema()
    result["paths"] = {"/api/delivery" + path: value for path, value in result["paths"].items()}
    return result


def build_product_client_contract() -> dict:
    """Publish the reachable product boundary for independently built clients."""
    from fastapi import FastAPI
    from magi.api.routes import register_api_routes

    app = FastAPI()
    register_api_routes(app)
    document = app.openapi()
    native = json.loads((ROOT / "contracts/api/gateway_openapi.json").read_text())
    document["paths"].update(native["paths"])
    document["components"]["schemas"].update(native["components"]["schemas"])
    events = build_product_event_contract()
    for name, schema in events["components"]["schemas"].items():
        document["components"]["schemas"].setdefault(name, schema)
    paths = {}
    for path, operations in document["paths"].items():
        if (
            (path.startswith(("/api/messages", "/api/personal-tasks", "/api/notifications"))
             and "/trace" not in path and "/workspace" not in path)
            or path in {
                "/api/health", "/api/auth/pair", "/api/auth/session", "/api/server/info", "/api/events",
                "/api/server/collector-grants", "/api/server/clients", "/api/server/clients/{client_id}",
                "/api/timeline/experiences/{experience_id}/evidence",
                "/api/timeline/keeps/read", "/api/timeline/keeps",
                "/api/timeline/seals/chat/read", "/api/timeline/seals/chat",
                "/api/memory/library", "/api/memory/library/evidence/{event_id}",
                "/api/memory/l2/corrections", "/api/memory/l1/events/{event_id}",
                "/api/memory/stories/{summary_id}/evidence", "/api/memory/stories/{summary_id}/review",
                "/api/speech/asr/status",
                "/api/speech/asr/transcriptions/{request_id}",
                "/api/speech/asr/transcriptions/{request_id}/cancel",
                "/api/speech/tts/syntheses",
                "/api/speech/tts/syntheses/by-request/{request_id}",
                "/api/speech/tts/syntheses/by-request/{request_id}/cancel",
                "/api/speech/tts/syntheses/{job_id}",
                "/api/speech/tts/syntheses/{job_id}/segments/{seq}",
                "/api/speech/tts/syntheses/{job_id}/cancel",
            }
            or path.startswith(("/api/plugins", "/api/delivery", "/api/sources/shared"))
            or (path.startswith("/api/control/") and (path.endswith(("/ask", "/permissions", "/respond"))))
        ):
            paths[path] = operations
        elif path == "/api/speech/tts/settings" and "get" in operations:
            paths[path] = {"get": operations["get"]}
    schemas = {}

    def collect(value):
        if isinstance(value, dict):
            reference = value.get("$ref", "")
            if reference.startswith("#/components/schemas/"):
                name = reference.rsplit("/", 1)[1]
                if name not in schemas:
                    schemas[name] = document["components"]["schemas"][name]
                    collect(schemas[name])
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(paths)
    collect({"$ref": "#/components/schemas/ProductEvent"})
    return {"openapi": "3.1.0", "info": {"title": "Magi product client API", "version": "3"},
            "paths": paths, "components": {"schemas": schemas}}


def build_product_event_contract() -> dict:
    from magi.core.client_events import ProductEvent

    _, document = models_json_schema([(ProductEvent, "validation")], ref_template="#/components/schemas/{model}")
    return {"openapi": "3.1.0", "info": {"title": "Magi product event contracts", "version": "1"},
            "paths": {}, "components": {"schemas": document["$defs"]}}


def build_client_surface() -> dict:
    from fastapi import FastAPI
    from magi.api.routes import register_api_routes

    app = FastAPI()
    register_api_routes(app)
    paths = app.openapi()["paths"]
    native = json.loads((ROOT / "contracts/api/gateway_openapi.json").read_text())
    paths.update(native["paths"])
    def surface(path: str, method: str) -> str:
        if path.startswith("/api/sources/shared"):
            return "product"
        if path.startswith("/api/delivery"):
            return "device"
        if path in {
            "/api/speech/asr/status",
            "/api/speech/asr/transcriptions/{request_id}",
            "/api/speech/asr/transcriptions/{request_id}/cancel",
        }:
            return "product"
        if path.startswith("/api/speech/tts/syntheses") or (path == "/api/speech/tts/settings" and method == "get"):
            return "product"
        if path.startswith(("/api/memory/library", "/api/memory/l2/corrections", "/api/memory/stories")) or path == "/api/memory/l1/events/{event_id}":
            return "product"
        if path.startswith(("/api/messages", "/api/personal-tasks", "/api/timeline", "/api/notifications")):
            return "management" if "/trace" in path or "/workspaces" in path else "product"
        if path.startswith(("/api/control/ask/", "/api/control/permission/")) or path.endswith(("/ask", "/permissions")):
            return "product"
        if path in {"/api/auth/pair", "/api/auth/session", "/api/server/info", "/api/events", "/api/private-resource-tickets", "/api/health", "/api/ready"}:
            return "product"
        return "management"
    return {"version": 1, "description": "Client implementation surfaces, not authorization scopes. Diagnostics use the optional events scope. OpenAPI owns wire schemas.",
            "operations": [{"method": method.upper(), "path": path, "surface": surface(path, method)}
                           for path, operations in sorted(paths.items()) for method in sorted(operations)
                           if method in {"get", "post", "put", "patch", "delete", "head", "options"}]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    # Router imports initialize logging. Contract generation must never touch user data.
    from magi.utils.runtime import set_runtime_dir

    with tempfile.TemporaryDirectory(prefix="magi-contract-export-") as runtime_dir:
        set_runtime_dir(runtime_dir)
        outputs = {
            "client-surface.json": build_client_surface(),
            "frontend-product-events.json": build_product_event_contract(),
            "frontend-client.json": build_client_contract(),
            "frontend-device.json": build_device_contract(),
            "client-product.json": build_product_client_contract(),
            "frontend-tts.json": build_tts_contract(),
            "frontend-asr.json": build_asr_contract(),
            "frontend-model-download.json": build_model_download_contract(),
            "frontend-identity.json": build_entity_identity_contract(),
            "frontend-identity-examples.json": build_entity_identity_examples(),
            "entity-types.json": build_entity_type_metadata(),
            "frontend-lifecycle.json": build_lifecycle_contract(), "frontend-lifecycle-examples.json": build_lifecycle_examples(),
            "frontend-config.json": build_contract(), "frontend-config-examples.json": build_examples(),
            "frontend-plugins.json": build_plugin_contract(), "frontend-plugins-examples.json": build_plugin_examples(),
            "frontend-events.json": build_event_contract(), "frontend-events-examples.json": build_event_examples(),
        }
    for name, payload in outputs.items():
        target = ROOT / "contracts" / "api" / name
        content = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        if args.check:
            if not target.exists() or target.read_text(encoding="utf-8") != content:
                print(f"{name} is stale; run scripts/export-frontend-contracts.py", file=sys.stderr)
                return 1
        else:
            target.write_text(content, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
