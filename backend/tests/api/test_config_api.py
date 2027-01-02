"""Tests for config router extensions."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers import config as config_module
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.routers.config import (
    SystemConfigModel,
    _build_system_config,
    _build_onboarding_template,
    _build_update_paths,
    config_router,
)
from magi.api.routers.config_schemas import (
    LLMProviderConfigModel,
    LLMSelectionConfigModel,
    MemoryL0ConfigModel,
)
from magi.api.routers.config_response_builders import _build_memory_l0_config
from magi.api.services.llm_testing_service import _default_llm_provider_registry
from magi.api.services.config_secrets import (
    mask_system_config_secrets,
    normalize_masked_llm_settings_secrets,
    normalize_masked_secrets,
)
from magi.api.routers.llm import llm_router
from magi.config.loader import get_config
from magi.config.models import (
    LLMCapabilityOverridesSettings,
    LLMConcurrencyOverrideSettings,
    LLMLimitsOverrideSettings,
    LLMModelMetadataOverrideSettings,
    LLMProviderSettings,
    LLMSelectionSettings,
    LLMSettings,
)
from magi.config.llm_registry import (
    build_provider_catalog,
    build_runtime_llm_defaults,
    resolve_provider_model_catalog,
    resolve_llm_profile,
)
from magi.llm.pricing import calculate_chat_cost
from magi.i18n import language_context
from magi.system_suggestions.contracts import DismissalKind, DismissalRecord


def _config_client():
    app = FastAPI()
    app.include_router(_build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"]), prefix="/config")
    return TestClient(app)


def _config_write_payload(payload):
    """Attach the read baseline to existing route-isolation fixtures."""
    from magi.api.services.revisions import snapshot_revision
    current = config_module._build_system_config()
    if current.revision is None:
        current.revision = snapshot_revision(current.model_dump(mode="json", exclude={"revision"}))
    body = payload.model_dump(mode="json") if isinstance(payload, SystemConfigModel) else dict(payload)
    body["revision"] = current.revision
    return body


@pytest.mark.parametrize("field,value", [
    ("summary_interval_minutes", 15),
    ("digest_enabled", False),
    ("digest_interval_hours", 12),
])
def test_public_config_rejects_ineffective_l3_fields_before_saving(monkeypatch, field, value):
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    def reject_save(_updates):
        pytest.fail("Invalid L3 configuration must not reach persistence")

    monkeypatch.setattr(config_module, "save_config", reject_save)
    app = FastAPI()
    app.include_router(_build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"]), prefix="/api/config")
    payload = SystemConfigModel().model_dump(mode="json")
    payload["memory"]["l3"][field] = value
    response = TestClient(app).put("/api/config/", json=payload)
    assert response.status_code == 422
    assert any(
        error["loc"] == ["body", "memory", "l3", field] and error["type"] == "extra_forbidden"
        for error in response.json()["detail"]
    )


def _provider_settings(
    provider_type: str = "openai",
    *,
    display_name: str = "OpenAI",
    api_key: str = "sk-test",
    base_url: str = "https://api.openai.com/v1",
) -> LLMProviderSettings:
    provider = LLMProviderSettings(provider_type=provider_type, display_name=display_name)
    provider.api_key = api_key
    provider.base_url = base_url
    provider.services.chat.api_key = api_key
    provider.services.chat.base_url = base_url
    provider.services.embedding.api_key = api_key
    provider.services.embedding.base_url = base_url
    provider.services.image_generation.enabled = True
    provider.services.image_generation.api_key = api_key
    provider.services.image_generation.base_url = base_url
    return provider


def _provider_config_model(
    provider_type: str = "openai",
    *,
    display_name: str = "OpenAI",
    api_key: str = "sk-test",
    base_url: str = "https://api.openai.com/v1",
) -> LLMProviderConfigModel:
    return LLMProviderConfigModel(
        enabled=True,
        provider_type=provider_type,
        display_name=display_name,
        api_key=api_key,
        base_url=base_url,
        services={
            "chat": {"enabled": True, "api_key": api_key, "base_url": base_url},
            "embedding": {"enabled": True, "api_key": api_key, "base_url": base_url},
            "image_generation": {
                "enabled": True,
                "api_key": api_key,
                "base_url": base_url,
                "timeout": 180,
            },
        },
    )


def _remote_embedding_config(
    *,
    model: str = "text-embedding-3-small",
    base_url: str = "https://api.openai.com/v1",
) -> SystemConfigModel:
    config = SystemConfigModel()
    config.memory.embedding.mode = "remote"
    config.llm.providers["embedding-provider"] = _provider_config_model(
        api_key="embedding-key",
        base_url=base_url,
    )
    config.llm.selections["embedding"] = LLMSelectionConfigModel(
        provider_id="embedding-provider",
        model=model,
        embedding_dimension=1536,
        provider_options={"encoding_format": "float"},
    )
    return config


def test_embedding_execution_signature_tracks_vector_inputs_but_not_secrets_or_idle_timeout():
    original = _remote_embedding_config()
    secret_only = original.model_copy(deep=True)
    provider = secret_only.llm.providers["embedding-provider"]
    provider.api_key = "rotated-provider-key"
    provider.services.embedding.api_key = "rotated-service-key"
    secret_only.memory.embedding.local.idle_timeout_seconds += 60

    assert config_module._embedding_execution_signature(
        original
    ) == config_module._embedding_execution_signature(secret_only)

    changed_provider = original.model_copy(deep=True)
    changed_provider.llm.providers[
        "embedding-provider"
    ].services.embedding.base_url = "https://embedding.example/v1"
    assert config_module._embedding_execution_signature(
        original
    ) != config_module._embedding_execution_signature(changed_provider)

    changed_options = original.model_copy(deep=True)
    changed_options.llm.selections["embedding"].provider_options = {"encoding_format": "base64"}
    assert config_module._embedding_execution_signature(
        original
    ) != config_module._embedding_execution_signature(changed_options)

    changed_layer = original.model_copy(deep=True)
    changed_layer.memory.l3.vectors_enabled = False
    assert config_module._embedding_execution_signature(
        original
    ) != config_module._embedding_execution_signature(changed_layer)

    local_original = SystemConfigModel()
    local_original.memory.embedding.mode = "local"
    local_original.memory.embedding.local.managed_model_id = "local-model"
    local_original.memory.embedding.local.variant = "fp16"

    local_idle_change = local_original.model_copy(deep=True)
    local_idle_change.memory.embedding.local.idle_timeout_seconds += 60
    assert config_module._embedding_execution_signature(
        local_original
    ) == config_module._embedding_execution_signature(local_idle_change)

    local_variant_change = local_original.model_copy(deep=True)
    local_variant_change.memory.embedding.local.variant = "int8"
    assert config_module._embedding_execution_signature(
        local_original
    ) != config_module._embedding_execution_signature(local_variant_change)


def test_image_catalog_projects_metadata_without_mutating_the_registry():
    registry = _default_llm_provider_registry().model_copy(deep=True)
    source = next(
        provider for provider in registry.providers if provider.id == "openai"
    ).image_generation_models[0]
    source.supported_sizes = ["canary-size"]
    source.supported_qualities = ["canary-quality"]
    source.max_n = 7
    resolved = resolve_provider_model_catalog(registry, "openai").image_generation_models[0]
    assert resolved.id == source.id
    assert resolved.supported_sizes == ["canary-size"]
    assert resolved.supported_qualities == ["canary-quality"]
    assert resolved.max_n == 7
    assert resolved.native_protocol == source.native_protocol
    resolved.supported_sizes.append("result-only")
    assert source.supported_sizes == ["canary-size"]


def test_public_configuration_defaults_preserve_policy_and_ownership(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGI_HOME", str(tmp_path))
    config = SystemConfigModel()

    assert config.memory.db_path == str(tmp_path / "data/memory")
    assert config.memory.reranker.top_k == 8
    assert config.memory.reranker.cross_encoder.enabled is False
    assert config.memory.reranker.cross_encoder.managed_model_id is None
    assert config.memory.query_expansion.enabled is True
    assert config.memory.query_expansion.max_expansions == 2
    assert config.memory.graph_spreading.enabled is True
    assert config.memory.l0.enabled is True
    assert config.memory.l4.enabled is True
    assert config.memory.retention_days == 90
    assert config.memory.history_behavior == "archive"
    assert config.memory.archive_path == str(tmp_path / "data/memory/archive")
    assert config.memory.l0.checkpoint_interval_seconds == 30
    assert config.memory.l0.attention_update_turn_threshold == 3
    assert config.memory.l0.attention_update_idle_seconds == 30
    assert config.memory.l0.attention_update_max_delay_seconds == 90
    assert config.memory.l2.batch_flush_interval_seconds == 60
    assert config.memory.l2.shadow_conflict_notification_enabled is True
    assert config.memory.l2.portrait_projection_refresh_delay_seconds == 120
    assert config.memory.l1.retention_days == 90
    assert config.memory.background_llm_daily_token_budget == 0
    assert config.memory.l3.hour_llm_summary_enabled is False
    assert config.memory.l3.temporal_llm_timeout_seconds is None
    assert config.memory.l3.temporal_llm_min_event_count == 2
    assert config.memory.l3.retention_days == 365
    assert config.memory.l4.inactive_skill_retention_days == 30
    assert config.memory.l4.inactive_skill_min_attempts == 5
    assert config.memory.l1.vectors_enabled is True
    assert config.memory.l3.vectors_enabled is True
    assert "async_embeddings" not in config.memory.model_dump(mode="json")
    assert config.memory.embedding.mode == "remote"
    assert config.memory.embedding.local.model_source == "managed"
    assert config.memory.embedding.local.idle_timeout_seconds == 1800
    assert config.memory.embedding.local.variant is None
    assert "backend" not in config.memory.embedding.model_dump(mode="json")

    payload = config.model_dump(mode="json")
    assert not {"loop", "message_bus", "websocket"}.intersection(payload)
    assert not {
        "close_to_tray_enabled",
        "desktop_notifications_enabled",
        "desktop_notification_previews_enabled",
    }.intersection(payload["preferences"])
    assert config.preferences.allow_media_grounding_for_conversation is True
    assert config.preferences.default_chat_workspace_path == str(tmp_path / "chat-workspace")
    assert "product_tour_completed" not in payload["preferences"]
    assert config.diagnostics.full_content_logging_enabled is False
    assert not {"enabled", "expert_mode_edge_override"}.intersection(payload["timeline"])
    assert not {"browser_history", "chat", "manual_journal"}.intersection(
        payload["timeline"]["sources"]
    )
    assert config.timeline.sources.photo_library.default_retention_mode == "analyze_only"
    assert "CAPTURED" in config.timeline.sources.photo_library.edge_whitelist
    assert "DISLIKES" not in config.timeline.sources.photo_library.edge_whitelist


@pytest.mark.parametrize("field,value", [
    ("strategy_extraction_threshold", 5), ("skill_extraction_enabled", True), ("maintenance_enabled", False),
    ("inactive_skill_min_attempts", 0), ("inactive_skill_retention_days", -1),
])
def test_public_configuration_rejects_unknown_or_invalid_l4_settings(field, value):
    payload = SystemConfigModel().model_dump(mode="json")
    payload["memory"]["l4"][field] = value
    response = _config_client().put("/config/", json=payload)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "memory", "l4", field]


def test_public_l4_policy_controls_runtime_across_unrelated_saves_and_restart(monkeypatch):
    import magi.config.loader as loader

    async def skip_refresh(**kwargs):
        return None

    monkeypatch.setattr(config_module, "_refresh_or_initialize_runtime_after_config_update", skip_refresh)
    monkeypatch.setattr(config_module, "_enqueue_runtime_channels_refresh_command", skip_refresh)
    with _config_client() as client:
        current = client.get("/config/").json()["data"]
        policy = current["memory"]["l4"]
        assert set(policy) == {"enabled", "vectors_enabled", "inactive_skill_retention_days", "inactive_skill_min_attempts"}
        policy["inactive_skill_retention_days"] = 50
        assert client.put("/config/", json=current).status_code == 200
        assert get_config().agent.memory.l4.inactive_skill_retention_days == 50
        changed = client.get("/config/").json()["data"]
        changed["memory"]["l4"] = {"inactive_skill_min_attempts": 8}
        assert client.put("/config/", json=changed).status_code == 200
        monkeypatch.setattr(loader, "_loader", loader.ConfigLoader())
        saved = client.get("/config/").json()["data"]["memory"]["l4"]
        assert saved == {**policy, "inactive_skill_min_attempts": 8}
        assert get_config().agent.memory.l4.inactive_skill_retention_days == 50


def test_history_performance_settings_round_trip_without_changing_retention():
    from magi.api.routers.config_response_builders import build_memory_config

    runtime = get_config().model_copy(deep=True)
    preferences = runtime.agent.memory.history_performance
    preferences.mode = "speed"
    preferences.prewarm = False
    preferences.cache_mib = 0
    current = SystemConfigModel(memory=build_memory_config({}, runtime))
    assert current.memory.history_performance.model_dump() == {
        "mode": "speed", "cache_mib": 0, "prewarm": False,
    }
    proposed = current.model_copy(deep=True)
    proposed.memory.history_performance = SystemConfigModel().memory.history_performance
    assert _build_update_paths(proposed, current_config=current) == {
        "agent.memory.history_performance.mode": "auto",
        "agent.memory.history_performance.cache_mib": None,
        "agent.memory.history_performance.prewarm": None,
    }


@pytest.mark.parametrize("field,value", [
    ("cache_mib", -1), ("cache_mib", 1025), ("cache_mib", True), ("prewarm", "no"), ("mode", "recent"),
])
def test_public_configuration_rejects_invalid_history_performance(field, value):
    payload = SystemConfigModel().model_dump(mode="json")
    payload["memory"]["history_performance"][field] = value
    response = _config_client().put("/config/", json=payload)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "memory", "history_performance", field]


def test_memory_l0_api_config_validates_attention_update_delays():
    config = MemoryL0ConfigModel(
        attention_update_idle_seconds=90,
        attention_update_max_delay_seconds=90,
    )

    assert config.attention_update_turn_threshold == 3
    assert config.attention_update_idle_seconds == 90
    assert config.attention_update_max_delay_seconds == 90

    with pytest.raises(
        ValueError,
        match=(
            "attention_update_max_delay_seconds must be greater than or equal to "
            "attention_update_idle_seconds"
        ),
    ):
        MemoryL0ConfigModel(
            attention_update_idle_seconds=91,
            attention_update_max_delay_seconds=90,
        )


def test_memory_l0_api_response_round_trips_attention_update_settings():
    memory_config = SimpleNamespace(
        l0=SimpleNamespace(
            enabled=True,
            checkpoint_interval_seconds=15,
            attention_update_turn_threshold=7,
            attention_update_idle_seconds=80,
            attention_update_max_delay_seconds=240,
        )
    )

    response = _build_memory_l0_config(memory_config)

    assert response.checkpoint_interval_seconds == 15
    assert response.attention_update_turn_threshold == 7
    assert response.attention_update_idle_seconds == 80
    assert response.attention_update_max_delay_seconds == 240


def test_build_update_paths_keeps_preferences_yaml_safe_with_dismissals(
    monkeypatch: pytest.MonkeyPatch,
):
    """Preferences must serialize to YAML even when a dismissal record is present.

    Regression: ``suggestion_dismissals`` is typed ``dict[str, DismissalRecord]``,
    so a full-config save round-trips the on-disk string ``"explicit"`` back into
    a ``DismissalKind`` enum. ``_build_update_paths`` dumped preferences with
    ``model_dump(exclude_none=True)`` (python mode), leaving the enum/datetime as
    native objects that ``yaml.safe_dump`` cannot represent — which truncated
    agent.yaml mid-write. The dump must be JSON-mode so values are plain scalars.
    """
    monkeypatch.setattr(
        "magi.api.routers.config._build_system_config",
        lambda mask_secrets=True: SystemConfigModel(),
    )
    config = SystemConfigModel()
    config.preferences.suggestion_dismissals = {
        "demo.suggestion": DismissalRecord(
            dedupe_key="demo.suggestion",
            dismissed_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
            kind=DismissalKind.EXPLICIT,
        )
    }

    updates = _build_update_paths(config)

    # The exact operation that corrupted agent.yaml in production.
    yaml.safe_dump(updates["preferences.suggestion_dismissals"], allow_unicode=True, sort_keys=False)
    dumped = updates["preferences.suggestion_dismissals"]["demo.suggestion"]
    assert isinstance(dumped["kind"], str)
    assert dumped["kind"] == "explicit"


def test_build_system_config_excludes_device_preferences_from_raw_yaml(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "magi.api.routers.config._read_raw_yaml",
        lambda: {"preferences": {"close_to_tray_enabled": False}},
    )

    config = _build_system_config()

    assert "close_to_tray_enabled" not in config.preferences.model_dump()


@pytest.mark.parametrize("interval,valid", [(29, False), (30, True), (60, True)])
def test_l2_flush_interval_accepts_the_lower_bound(interval, valid):
    from pydantic import ValidationError

    if valid:
        assert (
            SystemConfigModel(
                memory={"l2": {"batch_flush_interval_seconds": interval}}
            ).memory.l2.batch_flush_interval_seconds
            == interval
        )
    else:
        with pytest.raises(ValidationError) as error:
            SystemConfigModel(memory={"l2": {"batch_flush_interval_seconds": interval}})
        assert error.value.errors()[0]["loc"] == ("memory", "l2", "batch_flush_interval_seconds")
        assert error.value.errors()[0]["type"] == "greater_than_equal"


def test_llm_settings_allow_multiple_instances_of_same_provider_type():
    settings = LLMSettings(
        providers={
            "openai_primary": {"provider_type": "openai", "display_name": "OpenAI"},
            "openai_image": {
                "provider_type": "openai",
                "display_name": "OpenAI Image",
            },
        },
        selections={
            "auxiliary": LLMSelectionSettings(provider_id="openai_primary", model="gpt-5.2"),
            "core": LLMSelectionSettings(provider_id="openai_primary", model="gpt-5.2"),
        },
    )

    assert set(settings.providers) == {"openai_primary", "openai_image"}


@pytest.mark.parametrize("with_core", [False, True])
def test_runtime_llm_settings_require_core_selection(with_core):
    from pydantic import ValidationError

    selections = {"auxiliary": LLMSelectionSettings(provider_id="openai", model="gpt-5.2")}
    if with_core:
        selections["core"] = LLMSelectionSettings(provider_id="openai", model="gpt-5.2")
        assert LLMSettings(selections=selections).selections["core"].model == "gpt-5.2"
    else:
        with pytest.raises(ValidationError, match="core"):
            LLMSettings(selections=selections)


def test_custom_provider_default_model_must_be_in_model_list():
    with pytest.raises(ValueError):
        LLMProviderSettings(
            provider_type="custom",
            display_name="Proxy",
            custom_models=["foo-1"],
            custom_default_model="foo-2",
        )


def test_persona_settings_persist_only_independent_runtime_switches():
    from magi.api.routers.config_update_paths import build_full_update_paths
    from magi.config.models import PersonalitySettings

    config = SystemConfigModel()
    config.personalitySettings.state_memory_enabled = False
    config.personalitySettings.state_transition_enabled = True
    updates = build_full_update_paths(config)
    assert updates["agent.personality.enable_state_memory"] is False
    assert updates["agent.personality.enable_state_transition"] is True
    assert "agent.personality.enable_evolution" not in updates
    assert "enable_evolution" not in PersonalitySettings.model_fields


def test_build_update_paths_contains_new_sections():
    current = _build_system_config(mask_secrets=False)
    config = SystemConfigModel.model_validate(current.model_dump(mode="json"))
    config.memory.db_path = "/tmp/magi-data/custom-memories"
    config.memory.archive_path = "/tmp/magi-data/custom-archive"
    config.memory.reranker.top_k = 12
    config.memory.reranker.cross_encoder.enabled = True
    config.memory.reranker.cross_encoder.managed_model_id = "bge-reranker-v2-m3"
    config.memory.embedding.local.variant = "test-variant"
    config.memory.query_expansion.enabled = False
    config.memory.query_expansion.max_expansions = 3
    config.memory.graph_spreading.enabled = not current.memory.graph_spreading.enabled
    config.memory.l0.enabled = not current.memory.l0.enabled
    config.memory.l0.attention_update_turn_threshold = 5
    config.memory.l0.attention_update_idle_seconds = 45
    config.memory.l0.attention_update_max_delay_seconds = 120
    config.preferences.default_chat_workspace_path = "/tmp/magi"
    config.memory.l1.retention_days = 14
    config.memory.l2.batch_flush_interval_seconds = 90
    config.memory.l2.vectors_enabled = not current.memory.l2.vectors_enabled
    config.llm.model_runtime_overrides["openai::gpt-5.2::chat"] = LLMConcurrencyOverrideSettings(
        max_concurrency=7
    )
    config.memory.l2.shadow_conflict_notification_enabled = False
    config.memory.l2.portrait_projection_refresh_delay_seconds = 45
    config.memory.l3.retention_days = 210
    config.memory.l4.inactive_skill_retention_days = 45
    config.memory.l4.inactive_skill_min_attempts = 9
    config.memory.l3.temporal_llm_timeout_seconds = 1.5
    config.memory.l3.temporal_llm_min_event_count = 3
    config.timeline.sources.photo_library.enabled = (
        not current.timeline.sources.photo_library.enabled
    )
    updates = _build_update_paths(config)

    assert updates["agent.memory.db_path"] == "/tmp/magi-data/custom-memories"
    assert updates["agent.memory.archive_path"] == "/tmp/magi-data/custom-archive"
    assert updates["agent.memory.reranker.top_k"] == 12
    assert updates["agent.memory.reranker.cross_encoder.enabled"] is True
    assert updates["agent.memory.reranker.cross_encoder.managed_model_id"] == "bge-reranker-v2-m3"
    assert updates["agent.memory.embedding.local.variant"] == "test-variant"
    assert updates["agent.memory.query_expansion.enabled"] is False
    assert updates["agent.memory.query_expansion.max_expansions"] == 3
    assert updates["agent.memory.graph_spreading.enabled"] is config.memory.graph_spreading.enabled
    assert "agent.memory.l0.enabled" in updates
    assert updates["agent.memory.l0.enabled"] == config.memory.l0.enabled
    assert updates["agent.memory.l0.attention_update_turn_threshold"] == 5
    assert updates["agent.memory.l0.attention_update_idle_seconds"] == 45
    assert updates["agent.memory.l0.attention_update_max_delay_seconds"] == 120
    assert updates["agent.memory.l1.retention_days"] == 14
    assert updates["agent.memory.l2.batch_flush_interval_seconds"] == 90
    assert updates["agent.memory.l2.vectors_enabled"] == config.memory.l2.vectors_enabled
    assert updates["llm.model_runtime_overrides"]["openai::gpt-5.2::chat"]["max_concurrency"] == 7
    assert "max_concurrency" not in config.llm.selections["core"].limits.model_dump()
    assert updates["agent.memory.l2.shadow_conflict_notification_enabled"] is False
    assert updates["agent.memory.l2.portrait_projection_refresh_delay_seconds"] == 45
    assert updates["agent.memory.l3.retention_days"] == 210
    assert updates["agent.memory.l4.inactive_skill_retention_days"] == 45
    assert updates["agent.memory.l4.inactive_skill_min_attempts"] == 9
    assert updates["agent.memory.l3.temporal_llm_timeout_seconds"] == 1.5
    assert updates["agent.memory.l3.temporal_llm_min_event_count"] == 3
    assert "timeline" in updates
    assert "enabled" not in updates["timeline"]
    assert "expert_mode_edge_override" not in updates["timeline"]
    assert (
        updates["timeline"]["sources"]["photo_library"]["enabled"]
        == config.timeline.sources.photo_library.enabled
    )
    assert updates["preferences.default_chat_workspace_path"] == "/tmp/magi"
    assert "agent.memory.async_embeddings" not in updates
    assert "agent.memory.embedding.backend" not in updates
    assert "agent.memory.l4.enabled" not in updates
    assert "memory_layers" not in updates
    assert "tools.skills" not in updates
    assert "agent.personality.name" not in updates


def test_build_update_paths_persists_model_metadata_overrides():
    current = _build_system_config(mask_secrets=False)
    config = SystemConfigModel.model_validate(current.model_dump(mode="json"))
    config.llm.providers["openai"] = _provider_config_model()
    config.llm.providers["openai"].model_metadata_overrides = {
        "gpt-4o-mini": LLMModelMetadataOverrideSettings(
            label="OpenAI Compact",
            capabilities=LLMCapabilityOverridesSettings(vision=True),
            limits=LLMLimitsOverrideSettings(max_output_tokens=4096),
        )
    }

    updates = _build_update_paths(config)

    assert (
        updates["llm.providers"]["openai"]["model_metadata_overrides"]["gpt-4o-mini"]["label"]
        == "OpenAI Compact"
    )
    assert (
        updates["llm.providers"]["openai"]["model_metadata_overrides"]["gpt-4o-mini"][
            "capabilities"
        ]["vision"]
        is True
    )
    assert (
        updates["llm.providers"]["openai"]["model_metadata_overrides"]["gpt-4o-mini"]["limits"][
            "max_output_tokens"
        ]
        == 4096
    )


def test_build_update_paths_prunes_empty_null_fields_from_model_metadata_overrides():
    current = _build_system_config(mask_secrets=False)
    config = SystemConfigModel.model_validate(current.model_dump(mode="json"))
    config.llm.providers["openai"] = _provider_config_model()
    config.llm.providers["openai"].model_metadata_overrides = {
        "gpt-5.2": LLMModelMetadataOverrideSettings(
            capabilities=LLMCapabilityOverridesSettings(vision=True),
        ),
        "gpt-empty": LLMModelMetadataOverrideSettings(),
    }

    updates = _build_update_paths(config)

    override_payload = updates["llm.providers"]["openai"]["model_metadata_overrides"]
    assert override_payload["gpt-5.2"] == {
        "capabilities": {
            "vision": True,
        }
    }
    assert "gpt-empty" not in override_payload


def test_build_update_paths_skip_masked_api_key():
    runtime_config = get_config()
    original_provider = runtime_config.llm.providers.get("openai")
    runtime_config.llm.providers["openai"] = _provider_settings(api_key="sk-openai")
    runtime_config.llm.providers["openai"].services.image_generation.api_key = "sk-image-openai"

    try:
        current = _build_system_config(mask_secrets=False)
        config = SystemConfigModel.model_validate(current.model_dump(mode="json"))
        config.llm.providers["openai"].display_name = "OpenAI Override"
        config.llm.providers["openai"].services.chat.api_key = "***"
        config.llm.providers["openai"].services.image_generation.api_key = "***"
        updates = _build_update_paths(config)
        assert (
            updates["llm.providers"]["openai"]["services"]["chat"].get("api_key")
            == current.llm.providers["openai"].services.chat.api_key
        )
        assert (
            updates["llm.providers"]["openai"]["services"]["image_generation"].get("api_key")
            == "sk-image-openai"
        )
    finally:
        if original_provider is None:
            runtime_config.llm.providers.pop("openai", None)
        else:
            runtime_config.llm.providers["openai"] = original_provider


def test_build_system_config_masks_llm_api_keys_by_default(
    monkeypatch: pytest.MonkeyPatch,
):
    runtime_config = get_config()
    original_provider = runtime_config.llm.providers.get("openai")
    runtime_config.llm.providers["openai"] = _provider_settings(api_key="sk-visible-openai")

    try:
        config = _build_system_config()
        assert config.llm.providers["openai"].api_key == "***"
        assert config.llm.providers["openai"].services.chat.api_key == "***"
        assert (
            _build_system_config(mask_secrets=False)
            .llm.providers["openai"]
            .services.chat.api_key
            == "sk-visible-openai"
        )
    finally:
        if original_provider is None:
            runtime_config.llm.providers.pop("openai", None)
        else:
            runtime_config.llm.providers["openai"] = original_provider


def test_system_config_secrets_are_write_only_with_keep_replace_delete_semantics():
    config = SystemConfigModel()
    config.network.password = "proxy-secret"

    masked = mask_system_config_secrets(config)

    assert masked.network.password == "***"
    assert config.network.password == "proxy-secret"

    runtime = SimpleNamespace(
        llm=SimpleNamespace(providers={}),
        network=SimpleNamespace(password="proxy-secret"),
    )
    kept = normalize_masked_secrets(masked, runtime)
    assert kept.network.password == "proxy-secret"

    replaced = masked.model_copy(deep=True)
    replaced.network.password = "rotated-proxy-secret"
    normalized_replacement = normalize_masked_secrets(replaced, runtime)
    assert normalized_replacement.network.password == "rotated-proxy-secret"

    cleared = masked.model_copy(deep=True)
    cleared.network.password = ""
    normalized_clear = normalize_masked_secrets(cleared, runtime)
    assert normalized_clear.network.password == ""


def test_masked_llm_settings_override_restores_backend_owned_keys():
    masked = LLMSettings(
        providers={"openai": _provider_settings(api_key="***")},
        selections={
            "auxiliary": LLMSelectionSettings(
                provider_id="openai",
                model="gpt-5.6-mini",
            ),
            "core": LLMSelectionSettings(provider_id="openai", model="gpt-5.6"),
        },
    )
    runtime = SimpleNamespace(
        llm=LLMSettings(
            providers={"openai": _provider_settings(api_key="sk-backend-owned")},
            selections=masked.selections,
        )
    )

    normalized = normalize_masked_llm_settings_secrets(masked, runtime)

    assert normalized.providers["openai"].api_key == "sk-backend-owned"
    assert (
        normalized.providers["openai"].services.chat.api_key
        == "sk-backend-owned"
    )
    assert masked.providers["openai"].api_key == "***"
    assert masked.providers["openai"].services.chat.api_key == "***"


def test_build_update_paths_applies_builtin_provider_defaults_before_save():
    config = SystemConfigModel()
    config.llm.providers = {
        "glm": _provider_config_model(
            provider_type="glm",
            display_name="",
            api_key="glm-key",
            base_url="",
        )
    }
    config.llm.selections["auxiliary"] = LLMSelectionConfigModel(provider_id="glm", model="")
    config.llm.selections["core"] = LLMSelectionConfigModel(provider_id="glm", model="")
    config.llm.selections["embedding"] = LLMSelectionConfigModel(provider_id="glm", model="")

    updates = _build_update_paths(config)

    assert updates["llm.providers"]["glm"]["provider_type"] == "glm"
    assert updates["llm.providers"]["glm"]["display_name"] == "Z.ai"
    assert updates["llm.providers"]["glm"]["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
    assert updates["llm.selections"]["auxiliary"]["model"] == "glm-5.3-flash"
    assert updates["llm.selections"]["core"]["model"] == "glm-5.4"
    assert updates["llm.selections"]["embedding"]["model"] == "embedding-3"
    assert updates["llm.selections"]["embedding"]["embedding_dimension"] == 1024


def test_build_update_paths_does_not_depend_on_legacy_llm_env_vars(
    monkeypatch: pytest.MonkeyPatch,
):
    config = SystemConfigModel()
    config.llm.providers["glm"] = _provider_config_model(
        provider_type="glm",
        display_name="Z.ai",
        api_key="glm-key",
        base_url="https://open.bigmodel.cn/api/paas/v4",
    )
    config.llm.selections["core"] = LLMSelectionSettings(provider_id="glm", model="glm-4.7-flash")
    monkeypatch.setenv("LLM_API_KEY", "conflicting-legacy-key")

    updates = _build_update_paths(config)

    assert updates["llm.providers"]["glm"]["services"]["chat"]["api_key"] == "glm-key"
    assert "conflicting-legacy-key" not in str(updates)


def test_build_update_paths_rejects_selection_pointing_to_disabled_provider():
    config = SystemConfigModel()
    config.llm.providers["openai"] = _provider_config_model()
    config.llm.providers["openai"].enabled = False
    config.llm.selections["core"] = LLMSelectionConfigModel(provider_id="openai", model="gpt-5.2")

    with pytest.raises(ValueError):
        _build_update_paths(config)


def test_builtin_catalog_preserves_provider_and_model_contracts():
    registry = _default_llm_provider_registry()
    catalog = {entry.id: entry for entry in build_provider_catalog(registry)}
    assert set(catalog) == {provider.id for provider in registry.providers}
    for provider in registry.providers:
        entry = catalog[provider.id]
        assert entry.default_model == provider.default_model
        assert entry.default_classify_model == provider.default_classify_model
        assert entry.default_base_url == provider.default_base_url
        expected_models = [
            model for model in provider.chat_models
            if provider.recommended_models is None or model.id in provider.recommended_models
        ]
        assert [model.id for model in entry.resolved_chat_models] == [model.id for model in expected_models]
        for source, result in zip(expected_models, entry.resolved_chat_models, strict=True):
            assert result.capabilities.tool_calling == source.capabilities.tool_calling
            assert result.limits == source.limits
        for model in [*entry.resolved_chat_models, *entry.resolved_embedding_models]:
            assert "max_concurrency" not in model.limits.model_dump()


def test_build_update_paths_assigns_embedding_dimension_from_registry_default():
    config = SystemConfigModel()
    config.llm.providers["openai"] = _provider_config_model()
    config.llm.selections["embedding"] = LLMSelectionConfigModel(
        provider_id="openai",
        model="text-embedding-3-small",
        embedding_dimension=None,
    )

    updates = _build_update_paths(config)

    assert updates["llm.selections"]["embedding"]["embedding_dimension"] == 1536


def test_resolve_llm_profile_prefers_registry_defaults_until_override_enabled():
    registry = _default_llm_provider_registry()
    config = SystemConfigModel()
    config.llm.selections["core"].provider_id = "glm"
    config.llm.selections["core"].model = "glm-5"
    config.llm.selections["core"].capabilities.vision = True
    config.llm.selections["core"].capability_override_enabled = False

    resolved = resolve_llm_profile(config.llm.selections["core"], registry)
    assert resolved.capabilities.vision is False
    assert resolved.limits.context_window == 204800

    config.llm.selections["core"].capability_override_enabled = True
    resolved = resolve_llm_profile(config.llm.selections["core"], registry)
    assert resolved.capabilities.vision is True


def test_resolve_llm_profile_applies_custom_provider_model_overrides():
    registry = _default_llm_provider_registry()
    selection = LLMSelectionSettings(
        provider_id="custom_proxy",
        model="foo-vision",
        capability_override_enabled=False,
    )
    provider = LLMProviderSettings(
        provider_type="custom",
        display_name="Proxy",
        custom_models=["foo-vision"],
        model_metadata_overrides={
            "foo-vision": LLMModelMetadataOverrideSettings(
                capabilities=LLMCapabilityOverridesSettings(vision=True),
            )
        },
    )

    resolved = resolve_llm_profile(selection, registry, provider_settings=provider)

    assert resolved.capabilities.vision is True


def test_resolve_provider_model_catalog_applies_builtin_and_manual_overrides():
    registry = _default_llm_provider_registry()
    provider = LLMProviderSettings(
        provider_type="openai",
        display_name="OpenAI",
        custom_models=["acme-vision-embed"],
        model_metadata_overrides={
            "gpt-4o-mini": LLMModelMetadataOverrideSettings(
                label="Compact 4o",
                capabilities=LLMCapabilityOverridesSettings(vision=True),
                hidden=True,
            ),
            "acme-vision-embed": LLMModelMetadataOverrideSettings(
                label="Acme Vision Embed",
                capabilities=LLMCapabilityOverridesSettings(vision=True, embedding=True),
            ),
        },
    )

    resolved = resolve_provider_model_catalog(registry, "openai", provider)

    builtin_model = next(model for model in resolved.chat_models if model.id == "gpt-4o-mini")
    manual_chat_model = next(
        model for model in resolved.chat_models if model.id == "acme-vision-embed"
    )
    manual_embedding_model = next(
        model for model in resolved.embedding_models if model.id == "acme-vision-embed"
    )

    assert builtin_model.label == "Compact 4o"
    assert builtin_model.capabilities.vision is True
    assert builtin_model.hidden is True
    assert manual_chat_model.source == "manual"
    assert manual_chat_model.capabilities.vision is True
    assert manual_embedding_model.source == "manual"
    assert manual_embedding_model.capabilities.embedding is True


@pytest.mark.parametrize(
    "provider_id,plan_id",
    [
        ("glm", "codeplan"),
        ("dashscope", "codeplan"),
        ("dashscope", "tokenplan"),
        ("minimax", "tokenplan"),
        ("xiaomimimo", "tokenplan"),
    ],
)
def test_selected_plan_drives_resolver_catalog_defaults_and_pricing(provider_id, plan_id):
    registry = _default_llm_provider_registry()
    metadata = next(item for item in registry.providers if item.id == provider_id)
    original = registry.model_dump()
    plan = next(plan for plan in metadata.plans if plan.id == plan_id)
    provider = LLMProviderSettings(provider_type=provider_id, provider_plan=plan_id)
    resolved = resolve_provider_model_catalog(registry, provider_id, provider)
    entry = next(
        item
        for item in build_provider_catalog(registry, {provider_id: provider})
        if item.id == provider_id
    )

    assert [model.id for model in resolved.chat_models] == [model.id for model in plan.chat_models]
    assert entry.resolved_chat_models == resolved.chat_models
    assert entry.provider_plan == plan_id
    assert entry.plans == metadata.plans
    assert entry.default_base_url == plan.default_base_url
    assert entry.default_model == plan.default_model
    assert entry.default_classify_model == plan.default_classify_model
    assert resolved.embedding_models == entry.resolved_embedding_models == []
    assert resolved.image_generation_models == entry.resolved_image_generation_models == []
    for source, result in zip(plan.chat_models, resolved.chat_models, strict=True):
        expected_vendor = {
            "kimi-k2.5": "kimi",
            "glm-5": "glm",
            "glm-4.7": "glm",
            "glm-5.4": "glm",
            "deepseek-v4.1-flash": "deepseek",
            "DeepSeek-Flash": "deepseek",
            "MiniMax-M2.5": "minimax",
        }.get(result.id, provider_id)
        assert result.vendor.value == expected_vendor
        assert result.cost == source.cost
        assert result.cost is not None
        assert result.cost.input_per_million_tokens is None
        assert calculate_chat_cost(
            provider=provider_id,
            provider_plan=plan_id,
            model=result.id,
            prompt_tokens=1_000_000,
            completion_tokens=1_000_000,
            registry=registry,
        ) == (None, None)
    assert registry.model_dump() == original


def test_update_paths_apply_provider_plan_defaults():
    config = SystemConfigModel()
    config.llm.providers = {
        "glm": LLMProviderConfigModel(
            provider_type="glm",
            display_name="Z.ai",
            provider_plan="codeplan",
            api_key="sk-glm",
            base_url="",
        )
    }
    config.llm.selections["auxiliary"] = LLMSelectionConfigModel(
        provider_id="glm",
        model="",
    )
    config.llm.selections["core"] = LLMSelectionConfigModel(
        provider_id="glm",
        model="",
    )

    updates = _build_update_paths(config)

    persisted_provider = updates["llm.providers"]["glm"]
    assert persisted_provider["provider_type"] == "glm"
    assert persisted_provider["provider_plan"] == "codeplan"
    assert persisted_provider["base_url"] == "https://open.bigmodel.cn/api/coding/paas/v4"
    assert updates["llm.selections"]["auxiliary"]["model"] == "glm-5.3-flash"
    assert updates["llm.selections"]["core"]["model"] == "glm-5.4"


def test_provider_plan_pricing_does_not_inherit_pay_as_you_go_rates():
    registry = _default_llm_provider_registry()

    standard_amount, _ = calculate_chat_cost(
        provider="glm",
        model="glm-5.2",
        prompt_tokens=1_000_000,
        completion_tokens=1_000_000,
        registry=registry,
    )
    plan_amount, currency = calculate_chat_cost(
        provider="glm",
        provider_plan="codeplan",
        model="glm-5.2",
        prompt_tokens=1_000_000,
        completion_tokens=1_000_000,
        registry=registry,
    )

    assert standard_amount == pytest.approx(36)
    assert plan_amount is None
    assert currency is None


def test_resolve_provider_model_catalog_ignores_manual_image_generation_overrides():
    registry = _default_llm_provider_registry()
    provider = LLMProviderSettings(
        provider_type="openai",
        display_name="OpenAI",
        model_metadata_overrides={
            "acme-image-1": LLMModelMetadataOverrideSettings(
                label="Acme Image 1",
                capabilities=LLMCapabilityOverridesSettings(image_output=True),
            ),
        },
    )

    resolved = resolve_provider_model_catalog(registry, "openai", provider)

    assert all(model.id != "acme-image-1" for model in resolved.image_generation_models)
    assert all(model.id != "acme-image-1" for model in resolved.chat_models)


def test_resolve_llm_profile_does_not_accept_manual_image_generation_models():
    registry = _default_llm_provider_registry()
    selection = LLMSelectionSettings(
        provider_id="openai",
        model="acme-image-1",
        capability_override_enabled=False,
    )
    provider = LLMProviderSettings(
        provider_type="openai",
        display_name="OpenAI",
        model_metadata_overrides={
            "acme-image-1": LLMModelMetadataOverrideSettings(
                capabilities=LLMCapabilityOverridesSettings(image_output=True),
            ),
        },
    )

    resolved = resolve_llm_profile(selection, registry, provider_settings=provider)

    assert resolved.capabilities.image_output is False
    assert resolved.capabilities.embedding is False


def test_onboarding_template_endpoint_returns_config_only(
    monkeypatch: pytest.MonkeyPatch,
):
    client = _config_client()
    monkeypatch.setattr("magi.api.routers.config._read_onboarding_completed", lambda: False)

    response = client.get("/config/onboarding-template")

    assert response.status_code == 200
    payload = response.json()
    assert "config" in payload["data"]
    assert "llm_providers" not in payload["data"]

    config = payload["data"]["config"]
    assert not {"browser_history", "manual_journal"}.intersection(config["timeline"]["sources"])
    assert config["timeline"]["sources"]["photo_library"]["fetch_page_content"] is False
    assert config["llm"]["selections"]["core"]["capabilities"]["tool_calling"] is True
    assert config["llm"]["selections"]["core"]["limits"]["max_output_tokens"] is None


def test_onboarding_template_ignores_llm_environment_variables(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "glm")
    monkeypatch.setenv("LLM_MODEL", "glm-5")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://env.example.com/v1")

    template = _build_onboarding_template()

    assert template.llm.providers == {}
    assert template.llm.selections["core"].provider_id == ""
    assert template.llm.selections["core"].model == ""


def test_runtime_and_public_llm_defaults_share_first_run_contract():
    runtime = build_runtime_llm_defaults(_default_llm_provider_registry())
    public = SystemConfigModel().llm.model_dump(mode="json")
    for data in [runtime, public]:
        assert data["providers"] == {}
        assert data["model_runtime_overrides"] == {}
        assert "provider" not in data and "model" not in data
        for scenario in ["auxiliary", "core"]:
            assert data["selections"][scenario]["provider_id"] == ""
            assert data["selections"][scenario]["model"] == ""
            assert "max_concurrency" not in data["selections"][scenario]["limits"]
        assert data["selections"]["image_generation"]["capabilities"]["image_output"] is True


def test_discover_llm_models_returns_models_from_provider_endpoint(
    monkeypatch: pytest.MonkeyPatch,
):
    app = FastAPI()
    app.include_router(_build_public_router(llm_router, _PUBLIC_ROUTE_METHODS["llm"]), prefix="/llm")
    client = TestClient(app)

    calls = []

    async def _fake_discover(base_url, api_key, api_format, service):
        assert service == "chat"
        calls.append((base_url, api_key, api_format))
        return ["foo-1", "foo-2"]

    monkeypatch.setattr(
        "magi.api.routers.llm._discover_provider_models",
        _fake_discover,
    )

    with language_context("zh-CN"):
        response = client.post(
            "/llm/providers/discover-models",
            json={
                "provider_id": "custom",
                "service": "chat",
                "provider": {
                    "provider_type": "custom",
                    "base_url": "https://proxy.example.com/v1",
                    "api_key": "sk-test",
                    "api_format": "openai",
                },
            },
        )

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["message"] == "LLM 提供商模型已发现"
    assert response.json()["data"]["models"] == ["foo-1", "foo-2"]
    assert response.json()["data"]["default_model"] == "foo-1"
    assert calls == [("https://proxy.example.com/v1", "sk-test", "openai")]


def test_discover_llm_models_returns_clear_error_for_unsupported_format():
    app = FastAPI()
    app.include_router(_build_public_router(llm_router, _PUBLIC_ROUTE_METHODS["llm"]), prefix="/llm")
    client = TestClient(app)

    with language_context("en"):
        response = client.post(
            "/llm/providers/discover-models",
            json={
                "provider_id": "custom",
                "service": "chat",
                "provider": {
                    "provider_type": "custom",
                    "base_url": "https://proxy.example.com/v1",
                    "api_key": "sk-test",
                    "api_format": "custom",
                },
            },
        )

    assert response.status_code == 400
    assert "Unsupported" in response.json()["detail"]


@pytest.mark.parametrize("with_core", [True, False])
def test_config_validation_reports_success_or_localized_missing_core(with_core):
    payload = SystemConfigModel().model_dump(mode="json")
    if not with_core:
        payload["llm"]["selections"].pop("core")
    response = _config_client().post(
        "/config/test", json=payload, headers={"Accept-Language": "zh-CN"}
    )
    assert response.status_code == 200
    assert response.json()["success"] is with_core
    if not with_core:
        assert response.json()["message"] == "必须配置 LLM 场景选择"


def test_config_update_validation_error_is_localized(monkeypatch):
    from unittest.mock import Mock

    client = _config_client()
    before = client.get("/config/").json()["data"]
    save = Mock()
    monkeypatch.setattr(config_module, "save_config", save)
    payload = SystemConfigModel()
    payload.llm.providers["openai"] = _provider_config_model()
    payload.llm.providers["openai"].enabled = False
    payload.llm.selections["core"] = LLMSelectionConfigModel(provider_id="openai", model="gpt-5.2")

    response = client.put(
        "/config/",
        json=_config_write_payload(payload),
        headers={"Accept-Language": "zh-CN"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "LLM 选择“core”引用了已禁用的提供商“openai”"
    save.assert_not_called()
    assert client.get("/config/").json()["data"] == before


@pytest.mark.parametrize("failure", [False, ValueError("Storage write failed")])
def test_config_storage_failure_remains_server_error(monkeypatch, failure):
    from unittest.mock import Mock

    client = _config_client()
    payload = client.get("/config/").json()["data"]
    save = Mock(side_effect=failure) if isinstance(failure, Exception) else Mock(return_value=failure)
    monkeypatch.setattr(config_module, "save_config", save)
    response = client.put("/config/", json=payload)
    assert response.status_code == 500
    save.assert_called_once()


def test_telegram_connection_invalid_token_returns_localized_detail():
    client = _config_client()

    response = client.post(
        "/config/channels/telegram/test",
        json={"bot_token": "", "proxy": ""},
        headers={"Accept-Language": "zh-CN"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "需要有效的机器人令牌"


def test_llm_provider_test_endpoint_uses_request_provider_payload(
    monkeypatch: pytest.MonkeyPatch,
):
    app = FastAPI()
    app.include_router(_build_public_router(llm_router, _PUBLIC_ROUTE_METHODS["llm"]), prefix="/llm")
    client = TestClient(app)

    captured: dict[str, object] = {}

    async def _fake_probe(provider_id: str, provider, model: str):  # type: ignore[no-untyped-def]
        captured["provider_id"] = provider_id
        captured["provider_type"] = provider.provider_type
        captured["api_key"] = provider.services.chat.api_key
        captured["base_url"] = provider.base_url
        captured["model"] = model
        return {"model": model, "latency_ms": 42, "preview": "hello"}

    monkeypatch.setattr(
        "magi.api.routers.llm._test_llm_provider_connection",
        _fake_probe,
        raising=False,
    )

    with language_context("en"):
        response = client.post(
            "/llm/providers/test",
            json={
                "provider_id": "openai",
                "model": "gpt-5.2",
                "provider": {
                    "enabled": True,
                    "provider_type": "openai",
                    "display_name": "OpenAI",
                    "services": {
                        "chat": {
                            "enabled": True,
                            "api_key": "sk-live",
                            "base_url": "https://api.openai.com/v1",
                        }
                    },
                },
            },
        )

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["message"] == "LLM provider connection succeeded"
    assert response.json()["data"]["model"] == "gpt-5.2"
    assert captured == {
        "provider_id": "openai",
        "provider_type": "openai",
        "api_key": "sk-live",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-5.2",
    }


def test_llm_provider_test_endpoint_inherits_provider_connection_defaults(
    monkeypatch: pytest.MonkeyPatch,
):
    app = FastAPI()
    app.include_router(_build_public_router(llm_router, _PUBLIC_ROUTE_METHODS["llm"]), prefix="/llm")
    client = TestClient(app)

    captured: dict[str, object] = {}

    async def _fake_probe(provider_id: str, provider, model: str):  # type: ignore[no-untyped-def]
        captured["provider_id"] = provider_id
        captured["provider_type"] = provider.provider_type
        captured["provider_api_key"] = provider.api_key
        captured["provider_base_url"] = provider.base_url
        captured["chat_api_key"] = provider.services.chat.api_key
        captured["chat_base_url"] = provider.services.chat.base_url
        captured["model"] = model
        return {"model": model, "latency_ms": 42, "preview": "hello"}

    monkeypatch.setattr(
        "magi.api.routers.llm._test_llm_provider_connection",
        _fake_probe,
        raising=False,
    )

    response = client.post(
        "/llm/providers/test",
        json={
            "provider_id": "openai",
            "model": "gpt-5.2",
            "provider": {
                "enabled": True,
                "provider_type": "openai",
                "display_name": "OpenAI",
                "api_key": "sk-parent",
                "base_url": "https://api.openai.com/v1",
                "services": {
                    "chat": {
                        "enabled": True,
                        "api_key": "",
                        "base_url": "",
                    }
                },
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert captured == {
        "provider_id": "openai",
        "provider_type": "openai",
        "provider_api_key": "sk-parent",
        "provider_base_url": "https://api.openai.com/v1",
        "chat_api_key": "sk-parent",
        "chat_base_url": "https://api.openai.com/v1",
        "model": "gpt-5.2",
    }


def test_llm_provider_test_endpoint_falls_back_to_registry_default_base_url(
    monkeypatch: pytest.MonkeyPatch,
):
    app = FastAPI()
    app.include_router(_build_public_router(llm_router, _PUBLIC_ROUTE_METHODS["llm"]), prefix="/llm")
    client = TestClient(app)

    captured: dict[str, object] = {}

    async def _fake_probe(provider_id: str, provider, model: str):  # type: ignore[no-untyped-def]
        captured["provider_id"] = provider_id
        captured["provider_type"] = provider.provider_type
        captured["base_url"] = provider.base_url
        captured["model"] = model
        return {"model": model, "latency_ms": 12, "preview": "hello"}

    monkeypatch.setattr(
        "magi.api.routers.llm._test_llm_provider_connection",
        _fake_probe,
        raising=False,
    )

    response = client.post(
        "/llm/providers/test",
        json={
            "provider_id": "glm",
            "model": "glm-4.7-flash",
            "provider": {
                "enabled": True,
                "provider_type": "glm",
                "display_name": "GLM",
                "services": {
                    "chat": {
                        "enabled": True,
                        "api_key": "glm-key",
                        "base_url": "",
                    }
                },
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert captured == {
        "provider_id": "glm",
        "provider_type": "glm",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4.7-flash",
    }


def test_llm_provider_test_endpoint_resolves_masked_key_from_backend_draft(
    monkeypatch: pytest.MonkeyPatch,
):
    app = FastAPI()
    app.include_router(_build_public_router(llm_router, _PUBLIC_ROUTE_METHODS["llm"]), prefix="/llm")
    client = TestClient(app)
    captured: dict[str, object] = {}

    async def _fake_probe(provider_id: str, provider, model: str):  # type: ignore[no-untyped-def]
        captured["provider_id"] = provider_id
        captured["provider_api_key"] = provider.api_key
        captured["service_api_keys"] = {
            service_name: getattr(provider.services, service_name).api_key
            for service_name in ("chat", "embedding", "image_generation", "tts")
        }
        captured["model"] = model
        return {"model": model, "latency_ms": 12, "preview": "hello"}

    runtime_provider = _provider_settings(api_key="sk-backend-owned")
    runtime_provider.services.tts.api_key = "sk-backend-owned"
    runtime_provider.services.tts.base_url = "https://api.openai.com/v1"
    monkeypatch.setattr(
        "magi.api.routers.llm.get_config",
        lambda: SimpleNamespace(
            llm=SimpleNamespace(providers={"openai": runtime_provider}),
        ),
    )
    monkeypatch.setattr(
        "magi.api.routers.llm._test_llm_provider_connection",
        _fake_probe,
        raising=False,
    )

    response = client.post(
        "/llm/providers/test",
        json={
            "provider_id": "openai",
            "model": "gpt-5.6",
            "provider": {
                "enabled": True,
                "provider_type": "openai",
                "display_name": "OpenAI",
                "api_key": "***",
                "base_url": "https://api.openai.com/v1",
                "services": {
                    "chat": {
                        "enabled": True,
                        "api_key": "***",
                        "base_url": "https://api.openai.com/v1",
                    },
                    "embedding": {
                        "enabled": True,
                        "api_key": "***",
                        "base_url": "https://api.openai.com/v1",
                    },
                    "image_generation": {
                        "enabled": True,
                        "api_key": "***",
                        "base_url": "https://api.openai.com/v1",
                    },
                    "tts": {
                        "enabled": True,
                        "api_key": "***",
                        "base_url": "https://api.openai.com/v1",
                    },
                },
            },
        },
    )

    assert response.status_code == 200
    assert captured == {
        "provider_id": "openai",
        "provider_api_key": "sk-backend-owned",
        "service_api_keys": {
            "chat": "sk-backend-owned",
            "embedding": "sk-backend-owned",
            "image_generation": "sk-backend-owned",
            "tts": "sk-backend-owned",
        },
        "model": "gpt-5.6",
    }


def test_llm_provider_test_endpoint_does_not_restore_an_explicitly_cleared_key(
    monkeypatch: pytest.MonkeyPatch,
):
    app = FastAPI()
    app.include_router(_build_public_router(llm_router, _PUBLIC_ROUTE_METHODS["llm"]), prefix="/llm")
    client = TestClient(app)
    captured: dict[str, object] = {}

    async def _fake_probe(provider_id: str, provider, model: str):  # type: ignore[no-untyped-def]
        captured["provider_api_key"] = provider.api_key
        captured["service_api_keys"] = {
            service_name: getattr(provider.services, service_name).api_key
            for service_name in ("chat", "embedding", "image_generation", "tts")
        }
        captured["base_url"] = provider.base_url
        return {"model": model, "latency_ms": 12, "preview": "hello"}

    runtime_provider = _provider_settings(api_key="sk-old-secret")
    runtime_provider.services.tts.api_key = "sk-old-secret"
    runtime_provider.services.tts.base_url = "https://old.example/v1"
    monkeypatch.setattr(
        "magi.api.routers.llm.get_config",
        lambda: SimpleNamespace(
            llm=SimpleNamespace(providers={"custom": runtime_provider}),
        ),
    )
    monkeypatch.setattr(
        "magi.api.routers.llm._test_llm_provider_connection",
        _fake_probe,
        raising=False,
    )

    response = client.post(
        "/llm/providers/test",
        json={
            "provider_id": "custom",
            "model": "local-model",
            "provider": {
                "enabled": True,
                "provider_type": "openai",
                "display_name": "Local service",
                "api_key": "",
                "base_url": "http://127.0.0.1:11434/v1",
                "services": {
                    "chat": {
                        "enabled": True,
                        "api_key": "",
                        "base_url": "http://127.0.0.1:11434/v1",
                    },
                    "embedding": {
                        "enabled": True,
                        "api_key": "",
                        "base_url": "http://127.0.0.1:11434/v1",
                    },
                    "image_generation": {
                        "enabled": True,
                        "api_key": "",
                        "base_url": "http://127.0.0.1:11434/v1",
                    },
                    "tts": {
                        "enabled": True,
                        "api_key": "",
                        "base_url": "http://127.0.0.1:11434/v1",
                    },
                },
            },
        },
    )

    assert response.status_code == 200
    assert captured == {
        "provider_api_key": "",
        "service_api_keys": {
            "chat": "",
            "embedding": "",
            "image_generation": "",
            "tts": "",
        },
        "base_url": "http://127.0.0.1:11434/v1",
    }


@pytest.mark.parametrize(
    "method,path,reason",
    [
        ("PUT", "/config/", "config_updated"),
        ("PUT", "/config/onboarding-draft", "onboarding_draft_updated"),
    ],
)
def test_update_config_reloads_config_and_refreshes_runtime_llm_cache(
    monkeypatch: pytest.MonkeyPatch,
    method,
    path,
    reason,
):
    client = _config_client()

    calls: list[str] = []
    payload = SystemConfigModel()
    payload.llm.providers["glm"] = _provider_config_model(
        provider_type="glm",
        display_name="Z.ai",
        api_key="glm-key",
        base_url="https://open.bigmodel.cn/api/paas/v4",
    )
    payload.llm.selections["auxiliary"] = LLMSelectionConfigModel(
        provider_id="glm",
        model="glm-4.6",
    )

    def _fake_save_config(_: dict) -> bool:
        calls.append("save")
        return True

    def _fake_reload_config():
        calls.append("reload")
        return get_config()

    async def _fake_refresh_runtime_llm_config() -> None:
        calls.append("refresh")

    async def _fake_enqueue_runtime_llm_refresh_command(**kwargs) -> None:
        assert kwargs == {"reason": reason}
        calls.append("enqueue")

    monkeypatch.setattr("magi.api.routers.config.save_config", _fake_save_config)
    monkeypatch.setattr("magi.api.routers.config.reload_config", _fake_reload_config)
    monkeypatch.setattr(
        "magi.bootstrap.initialize_agent_runtime",
        _fake_refresh_runtime_llm_config,
    )
    monkeypatch.setattr(
        "magi.api.routers.config._enqueue_runtime_llm_refresh_command",
        _fake_enqueue_runtime_llm_refresh_command,
    )
    monkeypatch.setattr("magi.core.runtime_bindings.require_agent_runtime", lambda: object())

    monkeypatch.setattr(config_module, "_read_onboarding_completed", lambda: False)
    request_payload = (
        _config_write_payload(payload)
        if path == "/config/"
        else {
            "revision": config_module._build_onboarding_snapshot().revision,
            "language": "zh",
            "llm": payload.llm.model_dump(mode="json"),
        }
    )
    response = client.request(method, path, json=request_payload)

    assert response.status_code == 200
    expected = ["save", "reload", "refresh"]
    if path == "/config/":
        expected.append("enqueue")
    assert calls == expected


def test_embedding_config_change_waits_for_rebuild_cancel_before_save_and_resumes_after_refresh(
    monkeypatch: pytest.MonkeyPatch,
):
    client = _config_client()
    calls: list[str] = []
    current = _remote_embedding_config(model="text-embedding-3-small")
    proposed = _remote_embedding_config(model="text-embedding-3-large")

    class RebuildManager:
        async def pause_starts_and_cancel_all(self) -> int:
            calls.append("pause")
            return 1

        async def resume_starts(self) -> None:
            calls.append("resume")

    async def refresh(*, reason: str) -> None:
        assert reason == "config_updated"
        calls.append("refresh")

    monkeypatch.setattr(config_module, "get_config", lambda: current)
    monkeypatch.setattr(config_module, "_normalize_masked_secrets", lambda config: config)
    monkeypatch.setattr(config_module, "_build_update_paths", lambda _config, **_: {})
    monkeypatch.setattr(config_module, "_build_full_update_paths", lambda _config: {})
    monkeypatch.setattr(
        config_module,
        "_get_embedding_rebuild_manager",
        lambda: RebuildManager(),
    )
    monkeypatch.setattr(
        config_module,
        "save_config",
        lambda _updates: calls.append("save") or True,
    )
    monkeypatch.setattr(
        config_module,
        "reload_config",
        lambda: calls.append("reload") or proposed,
    )
    monkeypatch.setattr(
        config_module,
        "_refresh_or_initialize_runtime_after_config_update",
        refresh,
    )
    monkeypatch.setattr(
        config_module,
        "_enqueue_runtime_channels_refresh_command",
        lambda **_kwargs: asyncio.sleep(0),
    )
    monkeypatch.setattr(
        config_module,
        "_build_system_config",
        lambda mask_secrets=True: proposed,
    )

    response = client.put("/config/", json=_config_write_payload(proposed))

    assert response.status_code == 200
    assert calls == ["pause", "save", "reload", "refresh", "resume"]


def test_unrelated_config_change_does_not_interrupt_embedding_rebuild(
    monkeypatch: pytest.MonkeyPatch,
):
    client = _config_client()
    current = _remote_embedding_config()
    proposed = current.model_copy(deep=True)
    proposed.preferences.allow_interjection = not current.preferences.allow_interjection

    def unexpected_manager():
        raise AssertionError("Unrelated settings must not pause embedding rebuilds")

    async def refresh(*, reason: str) -> None:
        assert reason == "config_updated"

    monkeypatch.setattr(config_module, "get_config", lambda: current)
    monkeypatch.setattr(config_module, "_normalize_masked_secrets", lambda config: config)
    monkeypatch.setattr(config_module, "_build_update_paths", lambda _config, **_: {})
    monkeypatch.setattr(config_module, "_build_full_update_paths", lambda _config: {})
    monkeypatch.setattr(config_module, "_get_embedding_rebuild_manager", unexpected_manager)
    monkeypatch.setattr(config_module, "save_config", lambda _updates: True)
    monkeypatch.setattr(config_module, "reload_config", lambda: proposed)
    monkeypatch.setattr(
        config_module,
        "_refresh_or_initialize_runtime_after_config_update",
        refresh,
    )
    monkeypatch.setattr(
        config_module,
        "_enqueue_runtime_channels_refresh_command",
        lambda **_kwargs: asyncio.sleep(0),
    )
    monkeypatch.setattr(
        config_module,
        "_build_system_config",
        lambda mask_secrets=True: proposed,
    )

    response = client.put("/config/", json=_config_write_payload(proposed))

    assert response.status_code == 200


def test_embedding_config_save_failure_still_resumes_rebuild_starts(
    monkeypatch: pytest.MonkeyPatch,
):
    client = _config_client()
    calls: list[str] = []
    current = _remote_embedding_config(model="text-embedding-3-small")
    proposed = _remote_embedding_config(model="text-embedding-3-large")

    class RebuildManager:
        async def pause_starts_and_cancel_all(self) -> int:
            calls.append("pause")
            return 1

        async def resume_starts(self) -> None:
            calls.append("resume")

    monkeypatch.setattr(config_module, "get_config", lambda: current)
    monkeypatch.setattr(config_module, "_build_system_config", lambda mask_secrets=True: current)
    monkeypatch.setattr(config_module, "_normalize_masked_secrets", lambda config: config)
    monkeypatch.setattr(config_module, "_build_update_paths", lambda _config, **_: {})
    monkeypatch.setattr(config_module, "_build_full_update_paths", lambda _config: {})
    monkeypatch.setattr(
        config_module,
        "_get_embedding_rebuild_manager",
        lambda: RebuildManager(),
    )
    monkeypatch.setattr(
        config_module,
        "save_config",
        lambda _updates: calls.append("save") or False,
    )

    response = client.put("/config/", json=_config_write_payload(proposed))

    assert response.status_code == 500
    assert calls == ["pause", "save", "resume"]


def test_embedding_runtime_refresh_failure_still_resumes_rebuild_starts(
    monkeypatch: pytest.MonkeyPatch,
):
    client = _config_client()
    calls: list[str] = []
    current = _remote_embedding_config(model="text-embedding-3-small")
    proposed = _remote_embedding_config(model="text-embedding-3-large")

    class RebuildManager:
        async def pause_starts_and_cancel_all(self) -> int:
            calls.append("pause")
            return 1

        async def resume_starts(self) -> None:
            calls.append("resume")

    async def failing_refresh(*, reason: str) -> None:
        assert reason == "config_updated"
        calls.append("refresh")
        raise RuntimeError("refresh failed")

    monkeypatch.setattr(config_module, "get_config", lambda: current)
    monkeypatch.setattr(config_module, "_build_system_config", lambda mask_secrets=True: current)
    monkeypatch.setattr(config_module, "_normalize_masked_secrets", lambda config: config)
    monkeypatch.setattr(config_module, "_build_update_paths", lambda _config, **_: {})
    monkeypatch.setattr(config_module, "_build_full_update_paths", lambda _config: {})
    monkeypatch.setattr(
        config_module,
        "_get_embedding_rebuild_manager",
        lambda: RebuildManager(),
    )
    monkeypatch.setattr(
        config_module,
        "save_config",
        lambda _updates: calls.append("save") or True,
    )
    monkeypatch.setattr(
        config_module,
        "reload_config",
        lambda: calls.append("reload") or proposed,
    )
    monkeypatch.setattr(
        config_module,
        "_refresh_or_initialize_runtime_after_config_update",
        failing_refresh,
    )

    response = client.put("/config/", json=_config_write_payload(proposed))

    assert response.status_code == 500
    assert calls == ["pause", "save", "reload", "refresh", "resume"]


@pytest.mark.parametrize("language,status_code", [("en", 200), ("zh", 200), ("ja", 422)])
def test_language_preference_validates_before_persistence_without_runtime_refresh(
    monkeypatch, language, status_code
):
    from unittest.mock import AsyncMock, Mock

    calls = []
    save = Mock(side_effect=lambda updates: calls.append(("save", updates)) or True)
    reload = Mock(side_effect=lambda: calls.append(("reload", None)) or get_config())
    refresh = AsyncMock()
    returned = SystemConfigModel()
    if status_code == 200:
        returned.preferences.language = language
    monkeypatch.setattr(config_module, "save_config", save)
    monkeypatch.setattr(config_module, "reload_config", reload)
    monkeypatch.setattr(
        config_module, "_refresh_or_initialize_runtime_after_config_update", refresh
    )
    monkeypatch.setattr(config_module, "_build_system_config", lambda: returned)
    response = _config_client().put("/config/preferences/language", json={"language": language})
    assert response.status_code == status_code
    refresh.assert_not_awaited()
    if status_code == 200:
        assert calls == [("save", {"preferences.language": language}), ("reload", None)]
        assert response.json()["data"]["preferences"]["language"] == language
    else:
        assert calls == []
        assert response.json()["detail"][0]["loc"] == ["body", "language"]


def test_update_config_initializes_runtime_when_runtime_is_deferred(
    monkeypatch: pytest.MonkeyPatch,
):
    client = _config_client()

    calls: list[str] = []
    payload = SystemConfigModel()

    async def _fake_initialize_agent_runtime() -> None:
        calls.append("initialize")

    async def _fake_enqueue_runtime_llm_refresh_command(*, reason: str) -> None:
        assert reason == "config_updated"
        calls.append("enqueue")

    def _require_agent_runtime():
        raise RuntimeError("Runtime is not initialized")

    monkeypatch.setattr("magi.api.routers.config._build_update_paths", lambda _config, **_: {})
    monkeypatch.setattr("magi.api.routers.config.save_config", lambda _: True)
    monkeypatch.setattr("magi.api.routers.config.reload_config", lambda: get_config())
    monkeypatch.setattr(
        "magi.bootstrap.initialize_agent_runtime",
        _fake_initialize_agent_runtime,
    )
    monkeypatch.setattr("magi.core.runtime_bindings.require_agent_runtime", _require_agent_runtime)
    monkeypatch.setattr(
        "magi.api.routers.config._enqueue_runtime_llm_refresh_command",
        _fake_enqueue_runtime_llm_refresh_command,
    )

    response = client.put("/config/", json=_config_write_payload(payload))

    assert response.status_code == 200
    assert calls == ["initialize", "enqueue"]


def test_update_config_never_persists_device_preferences(
    monkeypatch: pytest.MonkeyPatch,
):
    app = FastAPI()
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    app.include_router(
        _build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"]), prefix="/config"
    )
    client = TestClient(app)

    captured_updates: dict[str, object] = {}

    def _fake_save_config(updates: dict) -> bool:
        captured_updates.update(updates)
        return True

    monkeypatch.setattr("magi.api.routers.config.save_config", _fake_save_config)
    monkeypatch.setattr("magi.api.routers.config.reload_config", lambda: get_config())

    async def _skip_runtime_refresh(*args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        return None

    monkeypatch.setattr(
        "magi.api.routers.config._refresh_or_initialize_runtime_after_config_update",
        _skip_runtime_refresh,
    )

    current = _build_system_config()
    current.preferences.language = "en"
    monkeypatch.setattr(config_module, "_build_system_config", lambda mask_secrets=True: current)
    monkeypatch.setattr(config_module, "get_user_preference", lambda key, default=None: "en")
    payload = SystemConfigModel().model_dump(mode="json")
    payload["preferences"].pop("language")
    payload["preferences"]["default_chat_workspace_path"] = "/center/workspace"
    payload["preferences"]["close_to_tray_enabled"] = False
    payload["preferences"]["desktop_notifications_enabled"] = True
    payload["preferences"]["desktop_notification_previews_enabled"] = False

    response = client.put("/config/", json=_config_write_payload(payload))

    assert response.status_code == 200
    assert "preferences.language" not in captured_updates
    assert response.json()["data"]["preferences"]["language"] == "en"
    for key in (
        "close_to_tray_enabled",
        "desktop_notifications_enabled",
        "desktop_notification_previews_enabled",
    ):
        assert f"preferences.{key}" not in captured_updates
        assert key not in response.json()["data"]["preferences"]

    response_payload = response.json()["data"]
    assert not {"loop", "message_bus", "websocket"}.intersection(response_payload)
    assert "async_embeddings" not in response_payload["memory"]
    assert "backend" not in response_payload["memory"]["embedding"]


def test_revoked_image_permission_survives_reload_and_reaches_chat(monkeypatch):
    import magi.config.loader as loader
    from magi.chat.task_agent.chat_task_agent import _resolve_chat_runtime_preferences

    async def skip_refresh(**kwargs):
        return None

    monkeypatch.setattr(config_module, "_refresh_or_initialize_runtime_after_config_update", skip_refresh)
    monkeypatch.setattr(config_module, "_enqueue_runtime_channels_refresh_command", skip_refresh)
    with _config_client() as client:
        current = client.get("/config/").json()["data"]
        key = "allow_media_grounding_for_conversation"
        assert current["preferences"][key] is True
        assert _resolve_chat_runtime_preferences().allow_media_grounding_for_conversation is True
        for allowed in (False, True):
            current["preferences"][key] = allowed
            receipt = client.put("/config/", json=current)
            assert receipt.status_code == 200
            assert receipt.json()["data"]["preferences"][key] is allowed
            monkeypatch.setattr(loader, "_loader", loader.ConfigLoader())
            current = client.get("/config/").json()["data"]
            assert current["preferences"][key] is allowed
            assert _resolve_chat_runtime_preferences().allow_media_grounding_for_conversation is allowed


@pytest.mark.parametrize("existing_onboarding", [False, True])
def test_update_config_round_trips_changed_settings_through_disk(monkeypatch, existing_onboarding):
    import magi.config.loader as loader

    async def skip_runtime_refresh(**kwargs):
        return None

    monkeypatch.setattr(
        config_module, "_refresh_or_initialize_runtime_after_config_update", skip_runtime_refresh
    )
    monkeypatch.setattr(
        config_module, "_enqueue_runtime_channels_refresh_command", skip_runtime_refresh
    )
    assert loader.save_config({"preferences.onboarding_completed": existing_onboarding}) is True
    client = _config_client()
    before = client.get("/config/").json()["data"]
    assert before["preferences"]["onboarding_completed"] is existing_onboarding
    assert before["preferences"]["first_conversation_completed"] is False
    payload = SystemConfigModel.model_validate(before)
    payload.preferences.first_conversation_completed = True
    payload.memory.l0.enabled = not payload.memory.l0.enabled
    payload.preferences.conversation_rhythm_enabled = (
        not payload.preferences.conversation_rhythm_enabled
    )

    payload.preferences.communication_language = "en"
    payload.preferences.default_chat_workspace_path = "/tmp/nondefault-workspace"
    payload.diagnostics.full_content_logging_enabled = True

    response = client.put("/config/", json=payload.model_dump(mode="json"))
    assert response.status_code == 200
    receipt = response.json()["data"]
    assert receipt["memory"]["l0"]["enabled"] is payload.memory.l0.enabled
    assert (
        receipt["preferences"]["conversation_rhythm_enabled"]
        is payload.preferences.conversation_rhythm_enabled
    )

    # A new loader discards both parsed state and the in-memory YAML document.
    monkeypatch.setattr(loader, "_loader", loader.ConfigLoader())
    reloaded = client.get("/config/").json()["data"]
    assert reloaded["memory"]["l0"]["enabled"] is payload.memory.l0.enabled
    assert (
        reloaded["preferences"]["conversation_rhythm_enabled"]
        is payload.preferences.conversation_rhythm_enabled
    )
    assert reloaded["memory"]["l1"] == before["memory"]["l1"]

    assert receipt["preferences"]["communication_language"] == reloaded["preferences"]["communication_language"] == "en"
    assert receipt["preferences"]["default_chat_workspace_path"] == "/tmp/nondefault-workspace"
    assert reloaded["preferences"]["default_chat_workspace_path"] == "/tmp/nondefault-workspace"
    assert receipt["diagnostics"]["full_content_logging_enabled"] is True
    assert reloaded["diagnostics"]["full_content_logging_enabled"] is True

    assert receipt["preferences"]["first_conversation_completed"] is True
    assert reloaded["preferences"]["first_conversation_completed"] is True
    assert reloaded["preferences"]["onboarding_completed"] is existing_onboarding


def test_onboarding_embedding_change_uses_rebuild_coordination(monkeypatch: pytest.MonkeyPatch):
    client = _config_client()
    calls: list[str] = []
    current = _remote_embedding_config(model="text-embedding-3-small")
    proposed = _remote_embedding_config(model="text-embedding-3-large")

    class RebuildManager:
        async def pause_starts_and_cancel_all(self) -> int:
            calls.append("pause")
            return 1

        async def resume_starts(self) -> None:
            calls.append("resume")

    async def refresh(*, reason: str) -> None:
        calls.append(f"refresh:{reason}")

    monkeypatch.setattr(config_module, "get_config", lambda: current)
    monkeypatch.setattr(config_module, "_normalize_masked_secrets", lambda config: config)
    monkeypatch.setattr(
        config_module,
        "_build_onboarding_update_paths",
        lambda _config: {},
    )
    monkeypatch.setattr(
        config_module,
        "_get_embedding_rebuild_manager",
        lambda: RebuildManager(),
    )
    monkeypatch.setattr(
        config_module,
        "save_config",
        lambda _updates: calls.append("save") or True,
    )
    monkeypatch.setattr(
        config_module,
        "reload_config",
        lambda: calls.append("reload") or proposed,
    )
    monkeypatch.setattr(
        config_module,
        "_refresh_or_initialize_runtime_after_config_update",
        refresh,
    )
    monkeypatch.setattr(
        config_module,
        "_build_system_config",
        lambda mask_secrets=True: current,
    )
    monkeypatch.setattr(config_module, "_read_onboarding_completed", lambda: False)

    response = client.request(
        "PUT",
        "/config/onboarding-draft",
        json={"revision": config_module._build_onboarding_snapshot().revision, "language": "zh", "llm": proposed.llm.model_dump(mode="json")},
    )

    assert response.status_code == 200
    assert calls == ["pause", "save", "reload", "refresh:onboarding_draft_updated", "resume"]


@pytest.mark.asyncio
async def test_onboarding_draft_returns_before_initialization_finishes(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    app = FastAPI()
    app.include_router(
        _build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"]), prefix="/config"
    )
    started = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    tasks = []

    async def initialize():
        tasks.append(asyncio.current_task())
        started.set()
        await release.wait()
        finished.set()

    async def enqueue(*, reason):
        pytest.fail("Draft activation must not schedule a second model refresh")

    monkeypatch.setattr(config_module, "_build_onboarding_update_paths", lambda _: {"llm.providers": {}})
    monkeypatch.setattr(config_module, "save_config", lambda _: True)
    monkeypatch.setattr(config_module, "reload_config", get_config)
    monkeypatch.setattr(config_module, "_enqueue_runtime_llm_refresh_command", enqueue)
    monkeypatch.setattr(config_module, "ONBOARDING_RUNTIME_INIT_RESPONSE_BUDGET_SECONDS", 0.01)
    monkeypatch.setattr(config_module, "_read_onboarding_completed", lambda: False)
    monkeypatch.setattr("magi.bootstrap.initialize_agent_runtime", initialize)
    payload = {
        "revision": config_module._build_onboarding_snapshot().revision,
        "language": "zh",
        "llm": SystemConfigModel().llm.model_dump(mode="json"),
    }
    request_task = None
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            request_task = asyncio.create_task(client.put("/config/onboarding-draft", json=payload))
            # Config snapshots and persistence precede the initialization budget.
            await asyncio.wait_for(started.wait(), timeout=10)
            done, _ = await asyncio.wait({request_task}, timeout=10)
            assert request_task in done, "Configuration response waited for blocked initialization"
            response = await request_task
        assert response.status_code == 200
        assert started.is_set()
        assert not release.is_set()
        assert not finished.is_set()
        assert len(tasks) == 1 and not tasks[0].done()
        assert not tasks[0].cancelled()
        release.set()
        await asyncio.wait_for(finished.wait(), timeout=10)
        await tasks[0]
        assert not tasks[0].cancelled()
    finally:
        release.set()
        await asyncio.wait_for(
            asyncio.gather(*tasks, *([request_task] if request_task else []), return_exceptions=True),
            timeout=10,
        )


def test_public_configuration_writes_reject_a_stale_device_snapshot(monkeypatch):
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    async def skip_refresh(*args, **kwargs):
        return None

    monkeypatch.setattr(config_module, "_refresh_or_initialize_runtime_after_config_update", skip_refresh)
    monkeypatch.setattr(config_module, "_enqueue_runtime_channels_refresh_command", skip_refresh)
    app = FastAPI()
    app.include_router(_build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"]), prefix="/api/config")
    client = TestClient(app)
    snapshot = client.get("/api/config/").json()["data"]
    first = {**snapshot, "agent": {**snapshot["agent"], "name": "First device"}}
    second = {**snapshot, "agent": {**snapshot["agent"], "name": "Stale device"}}
    assert client.put("/api/config/", json={**first, "revision": None}).status_code == 428
    assert client.put("/api/config/", json={**first, "revision": "invalid-版本"}).status_code == 409
    accepted = client.put("/api/config/", json=first)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["data"]["revision"] != snapshot["revision"]
    assert client.put("/api/config/", json=second).status_code == 409
    assert client.get("/api/config/").json()["data"]["agent"]["name"] == "First device"


def test_configuration_revision_is_rechecked_after_async_maintenance_admission(monkeypatch):
    from contextlib import asynccontextmanager
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    @asynccontextmanager
    async def concurrent_write(**_kwargs):
        assert config_module.save_config({"agent.name": "Concurrent writer"})
        yield

    monkeypatch.setattr(config_module, "pause_rebuilds_for_embedding_config_change", concurrent_write)
    app = FastAPI()
    app.include_router(_build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"]), prefix="/api/config")
    client = TestClient(app)
    snapshot = client.get("/api/config/").json()["data"]
    snapshot["agent"]["name"] = "Stale writer"
    response = client.put("/api/config/", json=snapshot)
    assert response.status_code == 409, response.text
    assert client.get("/api/config/").json()["data"]["agent"]["name"] == "Concurrent writer"


@pytest.mark.parametrize("change,expected", [("preference", False), ("network", True), ("provider", True)])
def test_ready_runtime_receives_only_relevant_updates(monkeypatch, change, expected):
    from unittest.mock import AsyncMock

    init, llm, channels = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(config_module, "_runtime_ready", lambda: True)
    monkeypatch.setattr("magi.bootstrap.initialize_agent_runtime", init)
    monkeypatch.setattr(config_module, "_enqueue_runtime_llm_refresh_command", llm)
    monkeypatch.setattr(config_module, "_enqueue_runtime_channels_refresh_command", channels)
    client = _config_client()
    body = client.get("/config/").json()["data"]
    if change == "network":
        body["network"]["port"] += 1
    elif change == "provider":
        body["llm"]["providers"]["sample"] = {"provider_type": "openai", "enabled": False}
    else:
        body["preferences"]["developer_mode"] = not body["preferences"]["developer_mode"]
    response = client.put("/config/", json=body)
    assert response.status_code == 200, response.text
    assert [mock.await_count for mock in (init, llm, channels)] == [int(expected)] * 3


def test_core_reasoning_choices_follow_the_saved_connection_and_are_read_only(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(config_module, "_refresh_or_initialize_runtime_after_config_update", AsyncMock())
    monkeypatch.setattr(config_module, "_enqueue_runtime_channels_refresh_command", AsyncMock())
    client = _config_client()
    body = client.get("/config/").json()["data"]
    body["llm"]["providers"]["chat"] = {
        "provider_type": "gemini", "display_name": "Chat", "api_key": "fixture",
    }
    body["llm"]["selections"]["core"] = {"provider_id": "chat", "model": "gemini-4-neon"}
    body["llm"]["core_reasoning"] = {"model_key": "f" * 64, "efforts": ["off", "on"]}
    response = client.put("/config/", json=body)
    assert response.status_code == 200, response.text
    body = client.get("/config/").json()["data"]
    neon = body["llm"]["core_reasoning"]
    assert neon["efforts"] == ["low", "medium", "high", "xhigh"]
    assert neon["model_key"] != "f" * 64
    body["llm"]["selections"]["core"]["model"] = "gemini-4-carbon"
    response = client.put("/config/", json=body)
    assert response.status_code == 200, response.text
    carbon = client.get("/config/").json()["data"]["llm"]["core_reasoning"]
    assert carbon["efforts"] == ["low", "medium", "high"]
    assert carbon["model_key"] != neon["model_key"]
    assert "core_reasoning" not in get_config().llm.model_dump()


def test_ready_runtime_noop_put_returns_receipt_without_writes(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(config_module, "_runtime_ready", lambda: True)
    save = Mock(side_effect=AssertionError("Unexpected write"))
    monkeypatch.setattr(config_module, "save_config", save)
    client = _config_client()
    body = client.get("/config/").json()["data"]
    response = client.put("/config/", json=body)
    assert response.status_code == 200 and response.json()["data"] == body
    save.assert_not_called()


def test_reflection_scheduler_failure_preserves_config_receipt_and_other_refreshes(monkeypatch):
    from unittest.mock import AsyncMock

    from dependency_injector import providers
    from magi.core.container import get_container
    from magi.scheduler.service import SchedulerDataClearInProgressError

    scheduler = AsyncMock()
    scheduler.schedule_interval.side_effect = SchedulerDataClearInProgressError("Clear in progress")
    init, llm, channels = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(config_module, "_runtime_ready", lambda: True)
    monkeypatch.setattr("magi.bootstrap.initialize_agent_runtime", init)
    monkeypatch.setattr(config_module, "_enqueue_runtime_llm_refresh_command", llm)
    monkeypatch.setattr(config_module, "_enqueue_runtime_channels_refresh_command", channels)

    client = _config_client()
    body = client.get("/config/").json()["data"]
    body["personalitySettings"]["background_reflection_enabled"] = True
    body["personalitySettings"]["state_memory_enabled"] = True
    body["network"]["port"] += 1
    with get_container().scheduler_service.override(providers.Object(scheduler)):
        response = client.put("/config/", json=body)

    scheduler.schedule_interval.assert_awaited_once()
    assert response.status_code == 200, response.text
    receipt = response.json()["data"]
    assert receipt == client.get("/config/").json()["data"]
    assert receipt["personalitySettings"]["background_reflection_enabled"] is True
    assert receipt["network"]["port"] == body["network"]["port"]
    init.assert_awaited_once_with()
    llm.assert_awaited_once_with(reason="config_updated")
    channels.assert_awaited_once_with(reason="config_updated")


@pytest.mark.asyncio
async def test_live_background_config_changes_wake_the_owning_services(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from magi.api.routers import config as routes
    from magi.bootstrap import persona_reflection
    from magi.core import container, runtime_bindings

    wake = Mock()
    service = SimpleNamespace(scheduler=SimpleNamespace(notify_config_changed=wake))
    runtime = SimpleNamespace(get_post_turn_understanding_service=lambda: service)
    scheduler = object()
    refresh = AsyncMock()
    monkeypatch.setattr(routes, "_runtime_ready", lambda: True)
    monkeypatch.setattr(runtime_bindings, "get_optional_agent_runtime", lambda: runtime)
    monkeypatch.setattr(container, "optional_binding", lambda name: scheduler)
    monkeypatch.setattr(persona_reflection, "refresh_persona_reflection_schedule", refresh)
    monkeypatch.setattr("magi.bootstrap.initialize_agent_runtime", AsyncMock())
    token = routes._refresh_paths.set(frozenset({"agent.memory.l0.enabled", "agent.personality.enable_state_memory"}))
    try:
        await routes._refresh_or_initialize_runtime_after_config_update(reason="config_updated")
    finally:
        routes._refresh_paths.reset(token)
    wake.assert_called_once_with()
    refresh.assert_awaited_once_with(scheduler)


@pytest.mark.parametrize("scenario", ["memory_summarizer", "timeline_diary_narrative", "embedding", "image_generation"])
def test_interactive_plan_cannot_be_saved_for_background_or_media(scenario):
    from magi.api.routers.config_update_paths import build_full_update_paths, build_onboarding_update_paths

    config = SystemConfigModel()
    config.llm.providers = {"team": LLMProviderConfigModel(provider_type="glm", provider_plan="codeplan")}
    config.llm.selections = {scenario: LLMSelectionConfigModel(provider_id="team", model="manual")}
    for build in (build_full_update_paths, build_onboarding_update_paths):
        with pytest.raises(ValueError, match=f"does not allow scenario '{scenario}'"):
            build(config)


@pytest.mark.parametrize("registered", [True, False])
def test_embedding_identity_and_dimensions_survive_preflight_save_and_reload(registered):
    from magi.api.routers.config_response_builders import build_llm_config_model
    from magi.api.routers.config_update_paths import apply_llm_registry_defaults
    from magi.config.models import AppConfig

    registry = _default_llm_provider_registry()
    config = _remote_embedding_config(model="my-embed")
    config.llm.selections["core"] = LLMSelectionConfigModel(provider_id="embedding-provider", model="gpt-5.5")
    provider = config.llm.providers["embedding-provider"]
    if registered:
        provider.custom_models = ["my-embed"]
        provider.model_metadata_overrides["my-embed"] = LLMModelMetadataOverrideSettings(
            capabilities=LLMCapabilityOverridesSettings(embedding=True), dimensions=[768, 384]
        )
    selection = config.llm.selections["embedding"]
    selection.embedding_dimension = 384 if registered else 768
    apply_llm_registry_defaults(config, registry)
    expected = config_module._embedding_execution_signature(config)
    assert expected["remote"]["selection"]["model"] == "my-embed"
    assert expected["remote"]["selection"]["embedding_dimension"] == (384 if registered else 768)
    updates = _build_update_paths(config)
    saved = updates["llm.selections"]["embedding"]
    assert (saved["model"], saved["embedding_dimension"]) == ("my-embed", selection.embedding_dimension)
    runtime = AppConfig(llm={"providers": updates["llm.providers"], "selections": updates["llm.selections"]})
    reloaded = build_llm_config_model(runtime_config=runtime, raw_llm={}, registry=registry)
    assert reloaded.selections["embedding"].model == "my-embed"
    assert reloaded.selections["embedding"].embedding_dimension == selection.embedding_dimension
    assert config_module._embedding_execution_signature(config.model_copy(update={"llm": reloaded})) == expected


def test_instance_dimension_override_applies_to_builtin_embedding():
    config = _remote_embedding_config()
    provider = config.llm.providers["embedding-provider"]
    provider.model_metadata_overrides["text-embedding-3-small"] = LLMModelMetadataOverrideSettings(
        dimensions=[333]
    )
    assert _build_update_paths(config)["llm.selections"]["embedding"]["embedding_dimension"] == 333


def test_public_embedding_preflight_resolves_the_same_instance_as_persistence(monkeypatch):
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    config = _remote_embedding_config(model="workspace-vector")
    provider = config.llm.providers["embedding-provider"]
    provider.model_metadata_overrides["workspace-vector"] = LLMModelMetadataOverrideSettings(
        dimensions=[768], capabilities=LLMCapabilityOverridesSettings(embedding=True)
    )

    async def capture(*, current_config, proposed_config):
        return config_module._embedding_execution_signature(proposed_config)["remote"]["selection"]

    monkeypatch.setattr(config_module, "build_embedding_config_preflight", capture)
    app = FastAPI()
    app.include_router(_build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"]), prefix="/api/config")
    response = TestClient(app).post("/api/config/embedding-preflight", json=config.model_dump(mode="json"))
    assert response.status_code == 200
    saved = _build_update_paths(config)["llm.selections"]["embedding"]
    for key, expected in (("model", "workspace-vector"), ("embedding_dimension", 768)):
        assert response.json()["data"][key] == saved[key] == expected


def test_masked_drafts_validate_the_effective_service_without_blocking_fresh_keys():
    stored = _provider_settings("custom", base_url="https://account.invalid/v1", api_key="stored")
    stored.api_format = "openai"
    draft = _provider_settings("custom", base_url="https://account.invalid/v1", api_key="***")
    draft.api_format = "anthropic"
    runtime = SimpleNamespace(llm=LLMSettings(providers={"a": stored}))
    settings = LLMSettings(providers={"a": draft}, selections={
        "core": LLMSelectionSettings(provider_id="a", model="chat"),
    })
    with pytest.raises(ValueError):
        normalize_masked_llm_settings_secrets(settings, runtime)
    draft.services.chat.api_key = "new"
    normalized = normalize_masked_llm_settings_secrets(settings, runtime)
    assert normalized.providers["a"].services.chat.api_key == "new"
    draft.api_format = "openai"
    draft.services.embedding.base_url = "https://vector.invalid/v1"
    settings.selections["embedding"] = LLMSelectionSettings(provider_id="a", model="vector")
    with pytest.raises(ValueError):
        normalize_masked_llm_settings_secrets(settings, runtime)


def test_draft_can_remove_both_overrides_but_not_only_the_dedicated_key():
    stored = _provider_settings("custom", base_url="https://account.invalid/v1", api_key="stored")
    stored.services.chat.api_key = "dedicated"
    stored.services.chat.base_url = "https://dedicated.invalid/v1"
    runtime = SimpleNamespace(llm=LLMSettings(providers={"a": stored}))
    draft = stored.model_copy(deep=True)
    draft.api_key = "***"
    draft.services.chat.api_key = None
    settings = LLMSettings(providers={"a": draft}, selections={
        "core": LLMSelectionSettings(provider_id="a", model="chat"),
    })

    with pytest.raises(ValueError):
        normalize_masked_llm_settings_secrets(settings, runtime)

    draft.services.chat.base_url = None
    normalized = normalize_masked_llm_settings_secrets(settings, runtime)
    assert normalized.providers["a"].api_key == "stored"
    assert normalized.providers["a"].services.chat.api_key is None


def test_self_hosted_speech_protocol_survives_public_save_and_reload(monkeypatch):
    import magi.config.loader as loader

    async def skip_runtime_refresh(**kwargs):
        return None

    monkeypatch.setattr(config_module, "_refresh_or_initialize_runtime_after_config_update", skip_runtime_refresh)
    monkeypatch.setattr(config_module, "_enqueue_runtime_channels_refresh_command", skip_runtime_refresh)
    client = _config_client()
    body = client.get("/config/").json()["data"]
    dedicated = {"enabled": True, "protocol": "openai_compatible", "base_url": "http://127.0.0.1:8880/v1"}
    body["llm"]["providers"]["voice"] = {
        "provider_type": "custom", "base_url": "https://account.example/v1",
        "api_key": "account-only", "services": {"tts": dedicated},
    }
    response = client.put("/config/", json=body)
    assert response.status_code == 200, response.text[:400]
    monkeypatch.setattr(loader, "_loader", loader.ConfigLoader())
    saved = client.get("/config/").json()["data"]
    for data in (response.json()["data"], saved):
        provider = data["llm"]["providers"]["voice"]
        assert provider["api_key"] == "***"
        assert provider["services"]["tts"].items() >= dedicated.items()
    saved["llm"]["providers"]["voice"]["services"]["tts"]["protocol"] = "unsupported"
    assert client.put("/config/", json=saved).status_code == 422
