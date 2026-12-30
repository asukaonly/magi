"""L8 Personality Layer lifecycle module."""

from __future__ import annotations

from ..bootstrap.lifecycle import LifecycleModule
from ..bootstrap.context import RuntimeBootstrapContext, require_initialized
from ..core.logger import get_logger
from ..i18n import get_preferred_language
from . import active_persona
from .persona_repository import PersonaRepository
from .persona_seed import SEED_LOCALES, resolve_locale, sync_builtin_personas
from .self_memory import SelfMemory

logger = get_logger(__name__)


async def _ensure_active_persona(
    repo: PersonaRepository,
    preferred_name: str,
) -> str | None:
    """Ensure registry has an active persona and return its ID."""
    active_id = await repo.get_active_id()
    if active_id:
        return active_id

    summaries = await repo.list_all()
    if not summaries:
        return None

    preferred = (preferred_name or "").strip()
    if preferred:
        for summary in summaries:
            candidates = {summary.name, summary.slug}
            if summary.seed_slug:
                candidates.add(summary.seed_slug)
            if preferred in candidates:
                await repo.set_active(summary.persona_id)
                return summary.persona_id

    fallback = summaries[0]
    await repo.set_active(fallback.persona_id)
    return fallback.persona_id


class PersonalityModule(LifecycleModule):
    """Initialize self-memory personality store (L8)."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_personality",
            dependencies=(
                "runtime_memory",
                "runtime_configuration",
                "runtime_initialization_state",
            ),
        )
        self._context = context

    async def init(self) -> None:
        runtime_paths = require_initialized(self._context.core.runtime_paths, "runtime paths")
        initialization_state = require_initialized(
            self._context.core.initialization_state,
            "initialization state",
        )

        repo = PersonaRepository(str(runtime_paths.persona_registry_db_path))
        await repo.init()

        # Synchronize installed bundles while respecting registry-owned edits and deletions.
        existing = await repo.list_all()
        locale = resolve_locale(get_preferred_language())
        has_builtin_persona = any(item.is_builtin for item in existing)
        if not has_builtin_persona:
            logger.info(
                "No builtin persona found; seeding locale '%s'",
                locale,
            )
        # Installed bundles must update even when the interface uses another
        # language. Do not install additional bundles for custom personas.
        locales_to_sync = {locale} | {
            item.locale
            for item in existing
            if item.is_builtin and item.locale in SEED_LOCALES
        }
        synchronized_any = False
        for seed_locale in sorted(locales_to_sync):
            synchronized, _created_ids = await sync_builtin_personas(
                repo,
                seed_locale,
                initialization_state,
                force=not has_builtin_persona,
            )
            synchronized_any = synchronized_any or synchronized
        if not synchronized_any:
            logger.info("Builtin persona seeds unchanged; synchronization skipped")

        async with active_persona.ACTIVE_PERSONA_LOCK:
            active_id = await _ensure_active_persona(repo, self._context.core.current_personality)
            if not active_id:
                raise RuntimeError(
                    "PersonalityModule failed to resolve an active persona. "
                    "Check the bundled presets and persona synchronization."
                )
            record = await repo.get(active_id)
            memory = SelfMemory(
                personality_name=record.slug,
                persona_id=record.persona_id,
                personality_config=record.config,
            )
            await memory.init()
            self._context.core.current_personality = record.slug
            active_persona.set_current_personality(record.slug, config=record.config)
            self._context.personality.self_memory = memory
            logger.info("Resolved active persona from registry: %s (%s)", record.persona_id, record.slug)

    async def shutdown(self) -> None:
        async with active_persona.ACTIVE_PERSONA_LOCK:
            self._context.personality.self_memory = None
