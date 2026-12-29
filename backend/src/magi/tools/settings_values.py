"""Typed values for settings published to an interactive tool invocation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, TypeAdapter
from pydantic.fields import FieldInfo
from magi_plugin_sdk.tools import ToolConfigSpec

from magi.config import list_app_config_specs
from magi.config.models import AppConfig
from magi.utils.log_redaction import is_sensitive_log_field
from .builtin.system_settings_paths import SettingsPath
from .tool_settings import provider_value


def _read_only(path: str) -> bool:
    relative = path.removeprefix("app.")
    return relative.startswith((
        "plugins.", "structured_storage.", "agent.memory.vector_storage.",
        "agent.memory.owner_channel_refs", "agent.memory.external_memory_use", "agent.memory.privacy_filter.",
    )) or relative in {"config_path", "version"}


def app_specs() -> list[dict[str, Any]]:
    return [
        {**item.model_dump(), "read_only": _read_only(item.path),
         "sensitive": is_sensitive_log_field(item.path.split(".")[-1])}
        for item in list_app_config_specs() if SettingsPath.belongs_to_app(item.path) and item.type != "object"
    ]


def _public(value: Any) -> Any:
    if isinstance(value, str) and "://" in value:
        try:
            url = urlsplit(value)
        except ValueError:
            return "***MASKED***"
        if url.username is not None or url.password is not None or url.query or url.fragment:
            return "***MASKED***"
    if isinstance(value, list):
        return [_public(item) for item in value]
    if isinstance(value, dict):
        return {key: "***MASKED***" if is_sensitive_log_field(str(key)) else _public(item)
                for key, item in value.items()}
    return value


@dataclass(frozen=True, slots=True)
class Setting:
    address: SettingsPath
    key: str
    field: FieldInfo
    provider: ToolConfigSpec | None = None

    @classmethod
    def resolve(cls, config: AppConfig, address: SettingsPath, provider: ToolConfigSpec | None) -> Setting:
        """Traverse declared model fields and existing mapping keys only."""
        parts = address.target_path.split(".")
        if address.scope == "tool":
            if provider is None or not address.tool_name:
                raise KeyError(address.path)
            parts = ["tools", address.tool_name.replace("-", "_"), *parts]
        template: list[str] = []
        node: Any = config
        for part in parts[:-1]:
            if isinstance(node, BaseModel) and part in type(node).model_fields:
                node = getattr(node, part)
                template.append(part)
            elif isinstance(node, dict) and part in node:
                node = node[part]
                template.append("{key}")
            else:
                raise KeyError(address.path)
        name = parts[-1]
        if not isinstance(node, BaseModel) or name not in type(node).model_fields:
            raise KeyError(address.path)
        if provider is None and ".".join(["app", *template, name]) not in {item["path"] for item in app_specs()}:
            raise KeyError(address.path)
        return cls(address, ".".join(parts), type(node).model_fields[name], provider)

    @property
    def read_only(self) -> bool:
        return _read_only(self.key) or bool(self.provider and self.provider.read_only)

    @property
    def sensitive(self) -> bool:
        return is_sensitive_log_field(self.key.split(".")[-1]) or bool(self.provider and self.provider.sensitive)

    def value(self, config: AppConfig) -> Any:
        node: Any = config
        for part in self.key.split("."):
            node = node[part] if isinstance(node, dict) else getattr(node, part)
        return node

    def propose(self, config: AppConfig, raw: str) -> AppConfig:
        """Use the field type, including constraints on an initially absent optional value."""
        if self.provider:
            raw = provider_value(self.provider, self.address.target_path, raw)
        adapter: TypeAdapter[Any] = TypeAdapter(self.field.rebuild_annotation())
        current = self.value(config)
        value = adapter.validate_json(raw) if isinstance(current, list) else adapter.validate_python(raw)
        values = config.model_dump(round_trip=True)
        parts = self.key.split(".")
        branch = values
        for part in parts[:-1]:
            branch = branch[part]
        branch[parts[-1]] = value
        return AppConfig.model_validate(values)

    def persisted_value(self, config: AppConfig) -> Any:
        """Persist enums and nested records in their declared wire format."""
        adapter: TypeAdapter[Any] = TypeAdapter(self.field.rebuild_annotation())
        return adapter.dump_python(self.value(config), mode="json")

    def projection(self, config: AppConfig) -> dict[str, Any]:
        value = self.value(config)
        if self.sensitive:
            present = bool(value and str(value).strip())
            return {"value": "***MASKED***" if present else None, "configured": present, "sensitive": True}
        return {"value": _public(self.persisted_value(config)), "type": type(value).__name__}

    def verification(self, matched: bool) -> dict[str, Any]:
        target = f"settings://{self.address.path}"
        return {
            "validation_targets": [{"path": target, "expected_state": "saved"}],
            "results": [{
                "path": target, "verifier": "settings.readback", "check_kind": "settings",
                "status": "pass" if matched else "fail", "matched": matched,
            }],
        }
