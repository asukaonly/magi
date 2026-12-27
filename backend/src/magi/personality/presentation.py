"""Project localized names and card copy without changing the authored personality."""

from __future__ import annotations

from dataclasses import dataclass, replace

from pydantic import BaseModel, Field

from .loader import PersonalityConfig


def with_name(config: PersonalityConfig, name: str, *, builtin: bool) -> PersonalityConfig:
    """Bind a leading subject in presets or paired self-introductions.

    Never substitute a name in examples, quotes, preferences or free-form stories.
    The returned config describes a single authored locale.
    """
    old = config.name
    core = config.identity_core
    statement = core.identity_statement
    bootstrap = config.bootstrap
    if old and old != name and core.prompt_mode != "freeform":
        paired = False
        if bootstrap:
            text = bootstrap.opening_line
            for prefix in ("我是", "我叫", "I'm ", "I am "):
                start = prefix + old
                if text.startswith(start) and (text == start or text[len(start)] in "。，！？、,.!? "):
                    bootstrap = replace(bootstrap, opening_line=prefix + name + text[len(start):])
                    paired = True
                    break
        if (builtin or paired) and statement.startswith(old):
            tail = statement[len(old):]
            if not (old[-1].isascii() and tail and tail[0].isascii() and tail[0].isalnum()):
                core = replace(core, identity_statement=name + tail)
    return replace(config, name=name, identity_core=core, bootstrap=bootstrap)


class PresentationOverrides(BaseModel):
    """Only differences from the installed resource survive a bundle update."""

    names: dict[str, str] = Field(default_factory=dict)
    descriptions: dict[str, str] = Field(default_factory=dict)
    avatar: str | None = None

    def project(self, config: PersonalityConfig, locale: str, *, builtin: bool) -> PersonalityConfig:
        view = with_name(config, self.names.get(locale, config.name), builtin=builtin)
        view.description = self.descriptions.get(locale, config.description)
        if self.avatar is not None:
            view.avatar = self.avatar
        return view

    def update(self, locale: str, source: PersonalityConfig, edited: PersonalityConfig) -> str:
        for overrides, value, original in (
            (self.names, edited.name, source.name),
            (self.descriptions, edited.description, source.description),
        ):
            if value == original:
                overrides.pop(locale, None)
            else:
                overrides[locale] = value
        self.avatar = edited.avatar if edited.avatar != source.avatar else None
        return self.model_dump_json(exclude_defaults=True)


@dataclass(frozen=True)
class PersonaEdit:
    """Classify the effective change once for persistence and trial chat."""

    config: PersonalityConfig
    presentation_only: bool
    core_changed: bool


def resolve_edit(before: PersonalityConfig, draft: PersonalityConfig, *, builtin: bool) -> PersonaEdit:
    """Ignore mechanically rebound names when comparing personality revisions."""
    expected = with_name(before, draft.name, builtin=builtin)
    expected.description = draft.description
    expected.avatar = draft.avatar
    updated = replace(draft)
    if (draft.identity_core.prompt_mode != "freeform"
            and draft.identity_core.identity_statement == before.identity_core.identity_statement):
        updated.identity_core = replace(draft.identity_core, identity_statement=expected.identity_core.identity_statement)
    if (draft.bootstrap and before.bootstrap and expected.bootstrap
            and draft.bootstrap.opening_line == before.bootstrap.opening_line):
        updated.bootstrap = replace(draft.bootstrap, opening_line=expected.bootstrap.opening_line)
    return PersonaEdit(updated, expected == updated, expected.identity_core != updated.identity_core)
