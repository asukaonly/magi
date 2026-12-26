"""Model-callable skill catalog. User commands have their own explicit index."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..skills.schema import SkillMetadata


class ToolRegistrySkillMixin:
    """Expose enabled model skills and revoke provider names with their owner."""

    _skills: dict[str, "SkillMetadata"]
    _owned_skills: dict[str, "SkillMetadata"]

    def register_skill_index(self, skills: dict[str, SkillMetadata]) -> None:
        """Replace the enabled local catalog while retaining live plugin owners."""
        visible = {
            name: metadata for name, metadata in {**skills, **self._owned_skills}.items()
            if not metadata.disable_model_invocation
        }
        for name, metadata in self._skills.items():
            if visible.get(name) is not metadata:
                self.remove_model_names(f"skill_{name}")
        self._skills = visible

    def register_skill(self, metadata: SkillMetadata, *, owner_id: object) -> Callable[[], None]:
        """Retain one plugin contribution until its exact owner releases it."""
        name = metadata.name
        if name in self._skills or name in self._owned_skills:
            raise ValueError(f"Skill is already registered: {name}")
        self._owned_skills[name] = metadata
        if not metadata.disable_model_invocation:
            self._skills[name] = metadata

        def dispose() -> None:
            if self._owned_skills.get(name) is metadata:
                del self._owned_skills[name]
                if self._skills.get(name) is metadata:
                    del self._skills[name]
                self.remove_model_names(f"skill_{name}")

        return dispose

    def get_skill_names(self) -> list[str]:
        """Return the model-visible candidate names."""
        return list(self._skills)

    def get_skill_metadata(self, name: str) -> SkillMetadata | None:
        return self._skills.get(name)

    def is_skill(self, name: str) -> bool:
        return name in self._skills


__all__ = ["ToolRegistrySkillMixin"]
