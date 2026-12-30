"""Canonical tool registrations, model names and skill ownership."""

from __future__ import annotations

import hashlib
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from magi_plugin_sdk.tools import Tool

from .availability import tool_enabled
from .registry_stats import ToolExecutionStats

if TYPE_CHECKING:
    from magi.plugins.providers import PluginProviderRegistry
    from ..skills.schema import SkillMetadata


@dataclass(frozen=True, eq=False, slots=True)
class ToolRegistration:
    """Identity is unique per registration, even if an instance is reused."""

    name: str
    tool: Tool
    owner: object | None
    package_id: str | None
    providers: PluginProviderRegistry | None
    stats: ToolExecutionStats = field(default_factory=ToolExecutionStats)


@dataclass(frozen=True, slots=True)
class _ModelName:
    canonical: str
    owner: ToolRegistration | SkillMetadata


SKILL_TOOL_PREFIX = "skill_"


def skill_tool_name(name: str) -> str:
    """Use a distinct runtime name for a skill even when a tool has the same slug."""
    return f"{SKILL_TOOL_PREFIX}{name}"


_SAFE_NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}\Z")


@dataclass(frozen=True, eq=False, slots=True)
class _OwnedSkill:
    metadata: SkillMetadata


class RegistryIndex:
    """Single owner for installed tools, skills and provider-safe function names."""

    def __init__(self) -> None:
        self._registration_lock = threading.RLock()
        self._registrations: dict[str, ToolRegistration] = {}
        self._model_names: dict[str, _ModelName] = {}
        self._skills: dict[str, SkillMetadata] = {}
        self._owned_skills: dict[str, _OwnedSkill] = {}

    def _is_tool_enabled(self, name: str) -> bool:
        return tool_enabled(name)

    def registered_names(self) -> tuple[str, ...]:
        """Return installed names, including disabled and host-only tools."""
        with self._registration_lock:
            return tuple(self._registrations)

    def lookup_registration(self, name: str) -> ToolRegistration | None:
        with self._registration_lock:
            return self._registrations.get(self.resolve_tool_name(name))

    def get_tool(self, tool_name: str) -> Tool | None:
        registration = self.lookup_registration(tool_name)
        return registration.tool if registration else None

    def registration_guard(self, tool: Tool) -> Callable[[], bool]:
        """Pin this registration even when the same object is later registered again."""
        name = tool.get_schema().name
        entry = self._registrations.get(name)
        return lambda: entry is not None and entry.tool is tool and self._registrations.get(name) is entry

    def providers_for(self, tool: Tool) -> PluginProviderRegistry | None:
        """Return the catalog bound to exactly this active registration."""
        entry = self._registrations.get(tool.get_schema().name)
        return entry.providers if entry is not None and entry.tool is tool else None

    def owned_tool_instances(self, owner_id: object) -> tuple[Tool, ...]:
        """Retain exact instances for cleanup after their owner is unregistered."""
        with self._registration_lock:
            return tuple(entry.tool for entry in self._registrations.values() if entry.owner == owner_id)

    def resolve_tool_name(self, tool_name: str) -> str:
        """Accept only registered names and live provider exports."""
        name = tool_name.strip()
        with self._registration_lock:
            record = self._model_names.get(name)
            if record is None:
                return name
            owner = self._model_owner(record.canonical)
            if owner is record.owner:
                return record.canonical
            del self._model_names[name]
            return name

    def _model_owner(self, canonical: str) -> ToolRegistration | SkillMetadata | None:
        if canonical.startswith(SKILL_TOOL_PREFIX):
            return self._skills.get(canonical.removeprefix(SKILL_TOOL_PREFIX))
        return self._registrations.get(canonical)

    def exported_tool_name(self, name: str) -> str:
        """Bind a deterministic provider-safe name to its current owner."""
        with self._registration_lock:
            canonical = self.resolve_tool_name(name)
            owner = self._model_owner(canonical)
            if owner is None or (isinstance(owner, ToolRegistration) and not self._is_tool_enabled(canonical)):
                raise KeyError(name)
            if _SAFE_NAME.fullmatch(canonical):
                return canonical
            for alias, record in self._model_names.items():
                if record.owner is owner and record.canonical == canonical:
                    return alias
            for index in range(1000):
                material = canonical if index == 0 else f"{canonical}\0{index}"
                alias = "magi_" + hashlib.sha256(material.encode()).hexdigest()[:59]
                if alias not in self._registrations and alias not in self._model_names:
                    self._model_names[alias] = _ModelName(canonical, owner)
                    return alias
            raise ValueError("No unoccupied model function name is available")

    def _remove_exports(self, owner: ToolRegistration | SkillMetadata) -> None:
        for alias, record in tuple(self._model_names.items()):
            if record.owner is owner:
                del self._model_names[alias]

    def register_skill_index(self, skills: dict[str, SkillMetadata]) -> None:
        """Replace enabled local skills, retaining active plugin contributions."""
        with self._registration_lock:
            owned = {name: entry.metadata for name, entry in self._owned_skills.items()}
            visible = {
                name: metadata for name, metadata in {**skills, **owned}.items()
                if not metadata.disable_model_invocation
            }
            for name, metadata in self._skills.items():
                if visible.get(name) is not metadata:
                    self._remove_exports(metadata)
            self._skills = visible

    def register_skill(self, metadata: SkillMetadata) -> Callable[[], None]:
        """Retain one plugin contribution until it is disposed."""
        name = metadata.name
        with self._registration_lock:
            if name in self._skills or name in self._owned_skills:
                raise ValueError(f"Skill is already registered: {name}")
            entry = _OwnedSkill(metadata)
            self._owned_skills[name] = entry
            if not metadata.disable_model_invocation:
                self._skills[name] = metadata

        def dispose() -> None:
            with self._registration_lock:
                if self._owned_skills.get(name) is entry:
                    del self._owned_skills[name]
                    if self._skills.get(name) is metadata:
                        del self._skills[name]
                    self._remove_exports(metadata)

        return dispose

    def get_skill_names(self) -> list[str]:
        """Return the model-visible candidate names."""
        return list(self._skills)

    def get_skill_metadata(self, name: str) -> SkillMetadata | None:
        return self._skills.get(name)

    def is_skill(self, name: str) -> bool:
        return name in self._skills
