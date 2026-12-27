"""SelfMemory facade for persona-scoped session carryover, relationships, norms, and milestones."""
from copy import copy
import logging
from typing import Dict, Optional, List
from dataclasses import asdict

from .loader import PersonalityConfig
from .historical_behavior import clear_historical_behavior_data
from .growth_memory import GrowthMemoryEngine, InteractionType, MilestoneType
from .interaction_analyzer import InteractionAnalysis
from .source_evidence import persona_source_refs
from .session_state import SessionMicroState, SessionStateEngine, SessionStateOutcome
from ..utils.runtime import get_runtime_paths

logger = logging.getLogger(__name__)


# ===== Unified Management Class =====

class SelfMemory:
    """Persona-scoped session carryover, relationships, shared norms, and milestones."""

    def __init__(
        self,
        personality_name: str,
        db_path: str = None,
        enable_evolution: bool = True,
        *,
        persona_id: str = "",
        personality_config: Optional[PersonalityConfig] = None,
    ):
        runtime_paths = get_runtime_paths()

        self.personality_name = personality_name
        self.persona_id = persona_id
        self.db_path = db_path or str(runtime_paths.self_memory_db_path)
        self.enable_evolution = enable_evolution

        self._historical_behavior_db_path = str(runtime_paths.behavior_db_path)
        self._session_state_engine: Optional[SessionStateEngine] = None
        self._growth_engine: Optional[GrowthMemoryEngine] = None

        # cache - store parsed personality config
        self._personality_config: Optional[PersonalityConfig] = personality_config

    def prompt_snapshot(self) -> "SelfMemory":
        """Pin config and engine references for the lifetime of one read-only prompt build.

        Persona switches replace these objects. The engines themselves still read
        live governed data, so the snapshot never caches conversation evidence.
        """
        return copy(self)

    async def init(self):
        """Initialize personality config and learned persona stores."""
        await self._load_personality()

        if self.enable_evolution:
            runtime_paths = get_runtime_paths()
            emotion_db = str(runtime_paths.emotional_db_path)
            growth_db = str(runtime_paths.growth_db_path)

            self._session_state_engine = SessionStateEngine(emotion_db, persona_id=self.persona_id)
            self._growth_engine = GrowthMemoryEngine(growth_db, persona_id=self.persona_id)

            await self._session_state_engine.init()
            await self._growth_engine.init()

            # Record first-use milestone only if no milestones exist yet
            existing = await self._growth_engine.get_milestones(limit=1)
            if not existing:
                await self._growth_engine.record_milestone(
                    milestone_type=MilestoneType.FIRST_USE,
                    title=f"initialized as {self._personality_config.name}",
                    description=f"Personality {self.personality_name} loaded and initialized"
                )

        logger.info(f"SelfMemory initialized with personality: {self.personality_name}")

    async def _load_personality(self):
        """Load personality configuration from pre-loaded config, cache, or registry."""
        if self._personality_config is not None:
            logger.info(f"Using pre-loaded personality config: {self._personality_config.name}")
            return

        # Try the in-memory config cache or registry.
        from .active_persona import resolve_persona_config
        resolved = await resolve_persona_config(self.personality_name)
        if resolved is not None:
            self._personality_config = resolved
            logger.info(f"Loaded personality from registry/cache: {resolved.name}")
            return

        raise RuntimeError(
            f"Personality '{self.personality_name}' not found in registry. "
            "Ensure the persona was seeded and the registry is reachable."
        )

    async def reload_personality(
        self,
        new_personality_name: str = None,
        personality_config: Optional[PersonalityConfig] = None,
        *,
        persona_id: Optional[str] = None,
        record_switch_milestone: bool = True,
    ):
        """Switch or refresh the active persona identity and optionally swap in a preloaded config."""
        old_personality_name = self.personality_name
        old_personality_config = self._personality_config
        old_persona_id = self.persona_id

        try:
            if new_personality_name:
                self.personality_name = new_personality_name

            if persona_id is not None:
                self.persona_id = str(persona_id)

            # Use the explicitly passed config, or clear so _load_personality
            # re-resolves from cache / registry.
            self._personality_config = personality_config

            await self._load_personality()
        except Exception:
            self.personality_name = old_personality_name
            self._personality_config = old_personality_config
            self.persona_id = old_persona_id
            raise

        if persona_id is not None and self.persona_id != old_persona_id:
            if self._session_state_engine is not None:
                if isinstance(self._session_state_engine, SessionStateEngine):
                    self._session_state_engine = SessionStateEngine(
                        self._session_state_engine.db_path,
                        persona_id=self.persona_id,
                    )
                else:
                    self._session_state_engine.persona_id = self.persona_id
            if self._growth_engine is not None:
                if isinstance(self._growth_engine, GrowthMemoryEngine):
                    self._growth_engine = GrowthMemoryEngine(
                        self._growth_engine.db_path,
                        persona_id=self.persona_id,
                    )
                else:
                    self._growth_engine.persona_id = self.persona_id
                    relationship_cache = getattr(self._growth_engine, "_relationship_cache", None)
                    if isinstance(relationship_cache, dict):
                        relationship_cache.clear()

        is_persona_switch = (
            (persona_id is not None and self.persona_id != old_persona_id)
            or (persona_id is None and self.personality_name != old_personality_name)
        )
        if (
            record_switch_milestone
            and is_persona_switch
            and self.enable_evolution
            and self._growth_engine
            and self._personality_config
        ):
            from .growth_memory import MilestoneType
            try:
                await self._growth_engine.record_milestone(
                    milestone_type=MilestoneType.FIRST_USE,
                    title=f"Personality switched to {self._personality_config.name}",
                    description=f"Reloaded personality configuration: {self.personality_name}"
                )
            except Exception as exc:
                logger.warning("Failed to record personality switch milestone: %s", exc)

        name = self._personality_config.name if self._personality_config else "Unknown"
        logger.info(
            f"Personality reloaded: {old_personality_name} -> {self.personality_name} ({name}, persona_id={self.persona_id})"
        )


    async def get_core_personality(self) -> PersonalityConfig:
        """getcorePersonality configuration"""
        return self._personality_config or PersonalityConfig()

    async def clear_learned_state(self) -> int:
        """Clear historical behavior, session state, and growth while preserving persona config."""
        if not self.enable_evolution:
            return 0

        deleted = await clear_historical_behavior_data(self._historical_behavior_db_path)
        for engine in (
            self._session_state_engine,
            self._growth_engine,
        ):
            if engine is not None:
                deleted += int(await engine.clear_all())
        return deleted

    async def get_session_state(self, session_id: str) -> Optional[SessionMicroState]:
        """Return active short-lived conversational carryover state for ``session_id``."""
        if not self.enable_evolution or self._session_state_engine is None:
            return None
        return await self._session_state_engine.get_session_state(session_id)

    async def clear_session_state(self, session_id: str) -> None:
        """Immediately clear any active session micro-state for ``session_id``."""
        if not self.enable_evolution or self._session_state_engine is None:
            return
        await self._session_state_engine.clear_session_state(session_id)

    async def list_relationship_norms(
        self, user_id: str, limit: int | None = None, *, persona_id: str | None = None,
        session_id: str | None = None, now: float | None = None,
    ) -> List[Dict]:
        """Resolve norms for the pinned recipient, including temporary restrictions in this session."""
        if not self.enable_evolution or self._growth_engine is None:
            return []
        growth, _ = self._outcome_engines(persona_id)
        assert growth is not None
        norms = await growth.list_norms(user_id, limit=limit, session_id=session_id, now=now)
        return [asdict(item) for item in norms]

    async def delete_relationship_norm(self, user_id: str, norm_id: str) -> bool:
        """Delete one user-visible relationship norm."""
        if not self.enable_evolution or self._growth_engine is None:
            return False
        return await self._growth_engine.delete_norm(user_id, norm_id)

    async def record_interaction(
        self,
        user_id: str,
        interaction_type: InteractionType,
        outcome: str = "neutral",
        sentiment: float = 0.0,
        notes: str = ""
    ):
        """Record interaction with user"""
        if self.enable_evolution and self._growth_engine:
            await self._growth_engine.record_interaction(
                user_id=user_id,
                interaction_type=interaction_type,
                outcome=outcome,
                sentiment=sentiment,
                notes=notes,
            )

    async def get_relationship(self, user_id: str) -> Optional[Dict]:
        """Get relationship with user"""
        if not self.enable_evolution or self._growth_engine is None:
            return None

        profile = await self._growth_engine.get_relationship(user_id)
        if profile:
            return asdict(profile)
        return None

    async def get_milestones(
        self, milestone_type: MilestoneType | None = None, limit: int = 100, *, user_id: str | None = None,
    ) -> List[Dict]:
        """Get milestones, optionally filtered by type."""
        if not self.enable_evolution or self._growth_engine is None:
            return []

        milestones = await self._growth_engine.get_milestones(milestone_type, limit, user_id=user_id)
        return [asdict(m) for m in milestones]

    async def record_persona_milestone(self, key: str, description: str) -> None:
        """Record a persona-layer milestone, skipping if already recorded."""
        if not self.enable_evolution or self._growth_engine is None:
            return
        existing = await self._growth_engine.get_milestones(MilestoneType.SPECIAL, limit=500)
        if any(m.title == key for m in existing):
            return
        await self._growth_engine.record_milestone(
            milestone_type=MilestoneType.SPECIAL,
            title=key,
            description=f"Persona milestone: {description}",
        )
        logger.info("Persona milestone recorded: %s", key)

    async def record_observer_relationship_signal(
        self,
        *,
        user_id: str,
        persona_id: str | None = None,
        signal_type: str,
        milestone_key: str = "",
        trust_delta: float = 0.0,
        category: str = "",
        norm_text: str = "",
        evidence_text: str = "",
        confidence: float = 0.0,
        turn_id: str = "",
        session_id: str = "",
        source_event_ids: tuple[str, ...] | list[str] = (),
        outcome_id: str,
        effect_id: str,
        accepted_at: float | None = None,
        private_only: bool = False,
    ) -> bool:
        """Apply a validated persona-scoped relationship signal."""
        if not self.enable_evolution or self._growth_engine is None:
            return False
        from .feature_flags import get_personality_feature_flags

        if not get_personality_feature_flags().state_memory_enabled:
            return False
        if confidence < 0.65:
            return False

        owner = self.persona_id if persona_id is None else str(persona_id)
        growth, _ = self._outcome_engines(owner)
        assert growth is not None
        signal = str(signal_type or "").strip().casefold()
        applied = False
        if signal == "trust_delta" and trust_delta:
            applied = await growth.apply_relationship_signal(
                outcome_id=outcome_id, effect_kind=effect_id,
                user_id=user_id, trust_delta=float(trust_delta),
            )
        elif signal == "shared_norm":
            norm_category = str(category or "").strip().lower() or "style"
            content = str(norm_text or evidence_text or "").strip()
            if not content:
                return False
            saved = await growth.upsert_norm(
                user_id=user_id,
                category=norm_category,
                content=content,
                evidence_text=evidence_text,
                confidence=confidence,
                outcome_id=outcome_id,
                effect_kind=f"observer:{effect_id}",
                source_turn_id=turn_id,
                source_session_id=session_id,
                source_event_ids=source_event_ids, now=accepted_at, private_only=private_only,
            )
            applied = saved is not None
        elif signal == "turning_point":
            applied = await growth.apply_relationship_signal(
                outcome_id=outcome_id,
                effect_kind=effect_id,
                user_id=user_id,
                milestone_key="closeness_turning_point",
                description="Relational turning point reached",
                source_refs=persona_source_refs(user_id, session_id, turn_id or outcome_id, source_event_ids),
            )
        elif signal == "milestone" and milestone_key:
            config = self._personality_config
            if persona_id is not None and persona_id != self.persona_id:
                from .persona_repository import PersonaRepository

                try:
                    config = (await PersonaRepository().get(persona_id)).config
                except KeyError:
                    return False
            closeness_growth = getattr(config, "closeness_growth", None)
            turning_point = str(getattr(closeness_growth, "turning_point", "") or "").strip()
            if milestone_key == "closeness_turning_point" and turning_point:
                applied = await growth.apply_relationship_signal(
                    outcome_id=outcome_id, effect_kind=effect_id, user_id=user_id,
                    milestone_key=milestone_key, description=turning_point,
                    source_refs=persona_source_refs(user_id, session_id, turn_id or outcome_id, source_event_ids),
                )

        if applied:
            self._invalidate_active_growth_caches(owner=owner, user_id=user_id)
        return applied

    def _invalidate_active_growth_caches(self, *, owner: str, user_id: str) -> None:
        if self._growth_engine is None or owner != self.persona_id:
            return
        relationship_cache = getattr(self._growth_engine, "_relationship_cache", None)
        if isinstance(relationship_cache, dict):
            relationship_cache.pop(user_id, None)

    def _outcome_engines(
        self, persona_id: str | None,
    ) -> tuple[GrowthMemoryEngine | None, SessionStateEngine | None]:
        """Return persona-pinned engines so concurrent persona switches never hijack writes."""
        owner = self.persona_id if persona_id is None else str(persona_id)
        if self._growth_engine is None:
            growth = None
        elif isinstance(self._growth_engine, GrowthMemoryEngine):
            growth = GrowthMemoryEngine(self._growth_engine.db_path, persona_id=owner)
        else:
            growth = self._growth_engine
        if self._session_state_engine is None:
            session_state = None
        elif isinstance(self._session_state_engine, SessionStateEngine):
            session_state = SessionStateEngine(self._session_state_engine.db_path, persona_id=owner)
        else:
            session_state = self._session_state_engine
        return growth, session_state

    async def process_turn_outcome(
        self,
        user_id: str,
        user_message: str,
        analysis: InteractionAnalysis,
        milestone_conditions: dict[str, str] | None = None,
        *,
        outcome_id: str,
        persona_id: str | None = None,
        session_id: str = "",
        accepted_at: float | None = None,
        source_turn_id: str = "",
        source_event_ids: tuple[str, ...] = (),
        session_batch: tuple[SessionStateOutcome, ...] | None = None,
    ) -> bool:
        """Consolidate all per-turn personality updates behind the facade.

        Records relationship, session micro-state, and milestone updates.
        Returns True if any update succeeded.
        """
        if not self.enable_evolution:
            return False
        from .feature_flags import get_personality_feature_flags

        features = get_personality_feature_flags()
        if not features.state_memory_enabled and not features.state_transition_enabled:
            return False
        owner = self.persona_id if persona_id is None else str(persona_id)
        growth, session_state = self._outcome_engines(owner)
        updated = False
        if growth is not None and features.state_memory_enabled:
            milestones_to_record = {
                key: (milestone_conditions or {}).get(key, key)
                for key in analysis.milestone_keys
            }
            growth_updated = await growth.apply_turn_outcome(
                outcome_id=outcome_id, user_id=user_id,
                outcome=analysis.outcome_str, sentiment=analysis.sentiment,
                notes="",
                milestones=milestones_to_record,
                source_refs=persona_source_refs(user_id, session_id, source_turn_id or outcome_id, source_event_ids),
                now=accepted_at,
            )
            if growth_updated:
                self._invalidate_active_growth_caches(owner=owner, user_id=user_id)
            updated = growth_updated
        if session_state is not None and session_id and features.state_transition_enabled:
            if session_batch is not None:
                return await session_state.apply_batch(session_batch) or updated
            updated = await session_state.apply_turn_outcome(
                outcome_id=outcome_id,
                user_id=user_id,
                session_id=session_id,
                shift=getattr(analysis, "session_state_shift", None),
                now=accepted_at, source_turn_id=source_turn_id, source_event_ids=source_event_ids,
            ) or updated
        return updated
