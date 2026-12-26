"""Seed the persona registry from bundled personality presets.

Synchronizes a shared catalog of builtin identities and localized resources
from ``backend/personalities/{locale}/*.json``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.logger import get_logger
from ..i18n import is_zh_language
from ..utils.packaged_paths import get_backend_root
from .loader import PersonalityConfig
from .persona_repository import PersonaRepository

if TYPE_CHECKING:
    from ..core.initialization_state import InitializationStateStore

logger = get_logger(__name__)

SEED_LOCALES = ("zh", "en")
BUILTIN_PERSONA_SEED_REVISION = "6"


def resolve_locale(language: str) -> str:
    """Map a user-facing language code to a seed locale folder name."""
    return "zh" if is_zh_language(language, default="en") else "en"


def _seed_dir(locale: str) -> Path:
    if locale not in SEED_LOCALES:
        raise ValueError(f"Unsupported preset locale: {locale}")
    return get_backend_root() / "personalities" / locale


def seed_bundle_fingerprint(locale: str) -> str:
    """Include sibling translations so an edit in either language is synchronized."""
    digest = hashlib.sha256(locale.encode("utf-8"))
    for lang in SEED_LOCALES:
        digest.update(lang.encode("utf-8"))
        for preset_file in sorted(_seed_dir(lang).glob("*.json")):
            digest.update(b"\0")
            digest.update(preset_file.name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(preset_file.read_bytes())
    return digest.hexdigest()


async def sync_builtin_personas(
    repo: PersonaRepository,
    locale: str,
    initialization_state: InitializationStateStore,
    *,
    force: bool = False,
) -> tuple[bool, list[str]]:
    """Synchronize bundled personas only when their source bundle changed."""
    fingerprint = seed_bundle_fingerprint(locale)

    async def _seed() -> list[str]:
        return await seed_builtin_personas(repo, locale)

    ran, result = await initialization_state.run_step(
        step_id=f"builtin_personas:{locale}",
        revision=BUILTIN_PERSONA_SEED_REVISION,
        fingerprint=fingerprint,
        operation=_seed,
        force=force,
    )
    return ran, result or []


def _read_bundle(seed_slug: str, locale: str) -> tuple[str, dict[str, str]]:
    if not seed_slug.isidentifier() or locale not in SEED_LOCALES:
        raise ValueError("Invalid preset key or locale")
    filename = f"{seed_slug}.json"
    raw = (_seed_dir(locale) / filename).read_text(encoding="utf-8")
    translations: dict[str, str] = {}
    for lang in SEED_LOCALES:
        sibling = _seed_dir(lang) / filename
        if lang != locale and sibling.is_file():
            translations[lang] = sibling.read_text(encoding="utf-8")
    if not all(isinstance(json.loads(value), dict) for value in (raw, *translations.values())):
        raise ValueError("Invalid persona object")
    return raw, translations


def load_preset(seed_slug: str, locale: str) -> PersonalityConfig:
    """Resolve both names and the same authored voice as a registered preset."""
    try:
        raw, translations = _read_bundle(seed_slug, locale)
    except (OSError, ValueError) as exc:
        raise ValueError(f"unknown seed: {seed_slug}") from exc
    config = PersonalityConfig.from_dict(json.loads(raw))
    config.translations = {
        lang: PersonalityConfig.from_dict(json.loads(value)) for lang, value in translations.items()
    }
    return config


async def seed_builtin_personas(
    repo: PersonaRepository,
    locale: str,
) -> list[str]:
    """Register the matching keys and their available translations atomically per key.

    Returns list of newly created persona_ids.
    """
    seed_root = _seed_dir(locale)
    if not seed_root.is_dir():
        logger.warning("Seed directory not found: %s", seed_root)
        return []

    created_ids: list[str] = []
    for preset_file in sorted(seed_root.glob("*.json")):
        seed_slug = preset_file.stem

        try:
            raw, translations = _read_bundle(seed_slug, locale)
        except (OSError, ValueError):
            logger.warning("Invalid seed preset, skipping: %s", preset_file)
            continue

        persona_id, created = await repo.upsert_builtin(
            config_json=raw,
            locale=locale,
            seed_slug=seed_slug,
            translations=translations,
        )
        if created:
            created_ids.append(persona_id)

    logger.info(
        "Seeded %d new builtin personas for locale '%s'",
        len(created_ids),
        locale,
    )
    return created_ids


async def list_seed_previews(locale: str) -> list[dict]:
    """Return lightweight previews of available seed personas for a locale.

    Used by the onboarding UI to show persona options before they are
    inserted into the registry.
    """
    seed_root = _seed_dir(locale)
    if not seed_root.is_dir():
        return []

    previews: list[dict] = []
    for preset_file in sorted(seed_root.glob("*.json")):
        try:
            data = json.loads(preset_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        meta = data.get("meta", {})
        previews.append(
            {
                "seed_slug": preset_file.stem,
                "name": data.get("name", preset_file.stem),
                "description": data.get("description", ""),
                "avatar": data.get("avatar", ""),
                "group": meta.get("group", "general"),
                "order": meta.get("order", 0),
                "is_default": bool(meta.get("default") or meta.get("is_default")),
                "is_recommended": bool(meta.get("recommended") or meta.get("is_recommended")),
            }
        )

    previews.sort(key=lambda p: (p["order"], p["name"]))
    return previews
