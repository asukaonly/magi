"""Contract tests for independent plugin connections and wire messages."""

import builtins

import pytest
from magi_plugin_sdk.contracts import (
    ExtensionFieldSpec,
    ExtractionProfileSpec,
    PluginManifest,
)
from magi_plugin_sdk.runtime import (
    SDK_VERSION,
    PluginConnection,
    PluginHandshake,
    SourceChange,
    SourceChangeBatch,
)
from pydantic import ValidationError


def test_connection_wire_round_trip_preserves_independent_identity():
    connection = PluginConnection(connection_id="work", plugin_id="mail", display_name="Work", settings={"folders": ["Inbox"]})
    assert PluginConnection.model_validate_json(connection.model_dump_json()) == connection
    assert connection.connection_id != connection.plugin_id


def test_protocol_mismatch_and_unknown_fields_fail_before_execution():
    payload = {"protocol_version": 2, "sdk_version": SDK_VERSION, "plugin_id": "mail", "connection_id": "work"}
    PluginHandshake.model_validate(payload)
    with pytest.raises(ValidationError):
        PluginHandshake.model_validate({**payload, "protocol_version": 1})
    with pytest.raises(ValidationError):
        PluginHandshake.model_validate({**payload, "authority": "admin"})


@pytest.mark.parametrize("version", ["0.2.0", "0.2.1", "0.2.10", "0.3.0"])
def test_handshake_preserves_canonical_sdk_versions_without_a_patch_literal(version):
    handshake = PluginHandshake(protocol_version=2, sdk_version=version, plugin_id="mail", connection_id="work")
    assert PluginHandshake.model_validate_json(handshake.model_dump_json()) == handshake
    assert handshake.sdk_version == version


@pytest.mark.parametrize("version", ["", "latest", "0.2", "00.2.0", "0.2.0-rc.1", "0.2.0+build", None, 2])
def test_handshake_rejects_malformed_sdk_versions(version):
    with pytest.raises(ValidationError):
        PluginHandshake(protocol_version=2, sdk_version=version, plugin_id="mail", connection_id="work")


@pytest.mark.parametrize("version", ["0.2.0", "0.2.2"])
def test_worker_rejects_different_actual_sdk_versions_before_plugin_loading(monkeypatch, version):
    from magi_plugin_sdk import worker
    from magi_plugin_sdk.transport import ProtocolError

    monkeypatch.setattr(worker, "SDK_VERSION", "0.2.1")
    handshake = PluginHandshake(protocol_version=2, sdk_version=version, plugin_id="mail", connection_id="work")
    with pytest.raises(ProtocolError, match="Plugin protocol agreement failed"):
        worker.WorkerServer(None, None)._initialize({"handshake": handshake})


def test_source_change_preserves_delete_and_opaque_progress():
    batch = SourceChangeBatch(changes=[SourceChange(object_id="message/1", version="2", operation="delete")], next_cursor="opaque-progress")
    assert SourceChangeBatch.model_validate_json(batch.model_dump_json()) == batch


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_non_finite_source_time_is_rejected(value):
    with pytest.raises(ValidationError):
        SourceChange(object_id="1", version="1", occurred_at=value)


def test_unsupported_plugin_declarations_cannot_disappear_silently():
    with pytest.raises(ValidationError):
        ExtractionProfileSpec(profile_id="source.example", assertion_mode="derived")
    with pytest.raises(ValidationError):
        PluginManifest(id="example", name="Example", version="1.0.0", min_sdk_version="anything")
    with pytest.raises(ValidationError):
        ExtensionFieldSpec(key="limit", label="Limit", type="number", min=1)


def test_numeric_field_bounds_survive_schema_serialization():
    field = ExtensionFieldSpec(key="limit", label="Limit", type="number", minimum=1, maximum=10)
    assert field.model_dump()["minimum"] == 1
    with pytest.raises(ValidationError):
        ExtensionFieldSpec(key="limit", label="Limit", type="number", minimum=10, maximum=1)


def test_setup_catalog_is_declarative_before_plugin_execution():
    manifest = PluginManifest(
        id="mail", name="Mail", version="1.0.0",
        settings_fields=[{"key": "token", "label": "Token", "type": "secret"}],
        settings_actions=[{"action_id": "login", "label": "Login", "requires_enabled": False}],
        settings_resources=[{"resource_name": "accounts", "requires_enabled": False}],
    )
    copy = PluginManifest.model_validate_json(manifest.model_dump_json())
    assert copy.settings_actions[0].requires_enabled is False
    assert copy.settings_resources[0].requires_enabled is False
    assert copy.settings_fields[0].type == "secret"


def test_manifest_capability_validation_never_imports_runtime_code(monkeypatch):
    payload = {
        "id": "mail", "name": "Mail", "version": "1.0.0",
        "permissions": {"capabilities": [
            {"capability": "network", "scope": ["mail.example.test"]},
            {"capability": "memory_search", "scope": ["current_user"]},
            {"capability": "interaction_ask", "scope": ["current_session"]},
        ]},
    }

    def reject_import(*args, **kwargs):
        raise AssertionError("Manifest validation must not import runtime modules")

    with monkeypatch.context() as guard:
        guard.setattr(builtins, "__import__", reject_import)
        manifest = PluginManifest.model_validate(payload)
    assert [item.capability for item in manifest.capabilities] == [
        "network", "memory_search", "interaction_ask",
    ]


def test_nested_declarations_reject_typos_and_non_finite_bounds():
    with pytest.raises(ValidationError):
        PluginManifest(id="mail", name="Mail", version="1.0.0",
                       settings_actions=[{"action_id": "login", "label": "Login", "requires_enable": False}])
    with pytest.raises(ValidationError):
        ExtensionFieldSpec(key="limit", label="Limit", type="number", maximum=float("inf"))


def test_scoped_clear_cannot_impersonate_a_global_generation(tmp_path):
    from magi_plugin_sdk.sources import ScopedSourceRuntimePaths
    from magi_plugin_sdk.user_content import (
        UserContentClearContext,
        UserContentClearRequest,
    )

    request = UserContentClearRequest(connection_id="mail-work", reason="user_clear_connection_content")
    assert request.clear_generation is None
    paths = ScopedSourceRuntimePaths("mail-work", "mail", tmp_path)
    with pytest.raises(ValueError):
        UserContentClearContext(request=request, runtime_paths=paths, plugin_id="mail", connection_id="mail-personal")
    with pytest.raises(ValueError):
        UserContentClearRequest(connection_id="mail-work", clear_generation=1)


def test_native_collector_declaration_separates_service_platforms():
    import pytest
    from magi_plugin_sdk import DeviceCollectorSpec, PluginRegistryEntry
    from pydantic import ValidationError

    collector = {"source_type": "apple_health", "capability_id": "apple_health.observe",
                     "protocol": "source.change.v1", "schema_id": "apple_health.record",
                     "schema_version": 1, "platforms": ["ios"]}
    manifest = PluginManifest(id="apple-health", name="Apple Health", version="0.1.0",
                              platforms=["macos", "linux", "windows"], device_collectors=[collector])
    assert manifest.device_collectors[0].platforms == ["ios"]
    assert "ios" not in manifest.platforms
    entry = PluginRegistryEntry(plugin_id="apple-health", name="Apple Health", version="0.1.0",
                                package_sha256="a" * 64, device_collectors=[collector])
    assert entry.device_collectors == manifest.device_collectors
    for invalid in ({"schema_version": True}, {"platforms": ["ios", "ios"]},
                    {"protocol": "python.execute"}, {"source_type": "../health"}):
        with pytest.raises(ValidationError):
            DeviceCollectorSpec.model_validate({**collector, **invalid})


def test_native_collector_manifest_round_trips_worker_transport():
    from magi_plugin_sdk.contracts import DeviceCollectorSpec, PluginManifest
    from magi_plugin_sdk.transport import decode, encode, pack

    manifest = PluginManifest(id="health", name="Health", version="1.0.0",
        device_collectors=[DeviceCollectorSpec(source_type="apple_health", capability_id="apple_health.observe",
            protocol="source.change.v1", schema_id="apple_health.record", schema_version=1, platforms=["ios"])])
    assert pack({"manifest": manifest})
    assert decode(encode(manifest)) == manifest


def test_tool_worker_exports_only_runtime_methods():
    from magi_plugin_sdk.worker_catalog import TOOL_METHODS

    assert TOOL_METHODS == {"validate_parameters", "execute", "after_execution", "clear_user_content"}
