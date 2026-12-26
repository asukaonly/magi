"""Self-memory and profile-memory prompt context assembly."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..memory.chat_association import ChatAssociation
from ..memory.use_context import OWNER_PRIVATE, current_use
from ..memory.l0.contracts import AttentionExchange
from ..personality.communication import ConversationLanguage
from ..personality.feature_flags import get_personality_feature_flags
from ..personality.loader import PersonalityConfig
from ..personality.reflection_policy import PersonaChatState
from ..personality.reflection_situation import ReflectionHints
from ..personality.turn_planner import (
    PersonaTurnPlan,
    PersonaTurnPlanner,
)
from .recent_life_brief import RecentLifeBriefService
from .scenarios import Scenario
from .schema import (
    ProfileMemoryContext,
    RetrievalMemoryContext,
    SelfMemoryContext,
)
from .user_profile_service import UserProfileService


class PromptSelfMemoryMixin:
    """Build self-memory and user profile prompt context blocks."""

    persona_turn_planner: PersonaTurnPlanner | None = None
    persona_journal_service_factory: Any
    user_profile_service: UserProfileService | None
    recent_life_brief_service: RecentLifeBriefService | None = None

    async def _build_self_memory_context(
        self,
        *,
        self_memory,
        user_id: str,
        session_id: str | None = None,
        user_message: str,
        task_category: str,
        scenario: str,
        selected_tools: List[str],
        retrieved_memory_payload: Optional[Dict[str, Any]],
        persona_turn_plan: "Optional[PersonaTurnPlan]" = None,
        persona_name: str,
        allow_implicit_memory: bool = True,
        conversation_language: ConversationLanguage | None = None,
        recent_exchanges: tuple[AttentionExchange, ...] = (),
    ) -> SelfMemoryContext:
        payload = (retrieved_memory_payload or {}) if allow_implicit_memory else {}
        preference_memory = payload.get("preference_memory", {})
        if not isinstance(preference_memory, dict):
            preference_memory = {}
        preference_memory = dict(preference_memory)
        preference_memory.pop("user_preferences", None)

        association = payload.get("chat_association")
        if not isinstance(association, ChatAssociation):
            association = None
        retrieval_memory = RetrievalMemoryContext(
            l0_workbench=list(payload.get("l0_workbench", [])),
            l2_entity_cards=list(payload.get("l2_entity_cards", [])),
            person_references=list(payload.get("person_references", [])),
            related_user_quotes=list(association.quotes) if association else [],
            previous_exchange=association.exchange if association else None,
            owner_record=association.record if association else None,
            l3_reflection_memory=list(payload.get("l3_reflection_memory", [])),
            l4_procedural_memory=list(payload.get("l4_procedural_memory", [])),
            preference_memory=preference_memory,
        )

        recent_life_brief_entries: List[str] = []
        recent_user_context_cue: str | None = None
        recent_life_brief_excluded_count = 0
        recent_life_brief_redacted = False
        brief_service = getattr(self, "recent_life_brief_service", None)
        use = current_use()
        verify_brief = None
        if allow_implicit_memory and brief_service is not None and user_id and (not use or use.allows_external):
            try:
                brief = await brief_service.build_brief(user_id=user_id)
                verify_brief = getattr(brief, "before_dispatch", None)
                recent_life_brief_entries = list(brief.entries)
                if record := retrieval_memory.owner_record:
                    recent_life_brief_entries = [
                        line for line in recent_life_brief_entries
                        if f"[{record.source} | {record.memory_ref}]" not in line
                    ]
                recent_user_context_cue = brief.recent_user_context_cue
                recent_life_brief_excluded_count = int(
                    getattr(brief, "excluded_local_only_count", 0) or 0
                )
                recent_life_brief_redacted = bool(getattr(brief, "redacted", False))
            except Exception:
                recent_life_brief_entries = []
                recent_user_context_cue = None
                recent_life_brief_excluded_count = 0
                recent_life_brief_redacted = False

        state = PersonaChatState()
        persona_id = getattr(self_memory, "persona_id", None)
        if (allow_implicit_memory and self.persona_journal_service_factory and persona_id
                and get_personality_feature_flags().state_memory_enabled):
            service = self.persona_journal_service_factory()
            if service is not None:
                try:
                    hints = ReflectionHints()
                    if scenario == Scenario.CHAT and session_id:
                        associated = association.quotes if association else ()
                        if association and association.exchange:
                            associated = (*associated, *association.exchange.user_statements)
                        hints = ReflectionHints.from_turn(
                            user_id=user_id, session_id=session_id, exchanges=recent_exchanges,
                            workbench=retrieval_memory.l0_workbench, associated=associated,
                        )
                    state = await service.chat_state(
                        user_id=user_id, persona_id=persona_id, session_id=session_id or "", query=user_message,
                        hints=hints,
                    )
                except Exception:
                    # A failed authorization must not fall back to raw relationship rows.
                    state = PersonaChatState()

        checks = [check for check in (association.before_dispatch if association else None,
                                      state.before_dispatch, verify_brief) if check is not None]

        if use and use.visibility_scope == OWNER_PRIVATE:
            checks.append(use.recheck)

        async def before_dispatch() -> None:
            for check in checks:
                await check()

        if persona_turn_plan is None:
            persona_turn_plan = await self._build_persona_turn_plan(
                self_memory=self_memory,
                user_id=user_id,
                session_id=session_id,
                user_message=user_message,
                task_category=task_category,
                scenario=scenario,
                selected_tools=selected_tools,
                recent_user_context_cue=recent_user_context_cue,
                shared_norms=state.norms,
                conversation_language=conversation_language,
                allow_implicit_memory=allow_implicit_memory,
            )

        return SelfMemoryContext(
            retrieval_memory=retrieval_memory,
            before_dispatch=before_dispatch if checks else None,
            persona_turn_plan=persona_turn_plan,
            persona_journal_entries=state.entries,
            recent_life_brief=recent_life_brief_entries,
            recent_life_brief_excluded_count=recent_life_brief_excluded_count,
            recent_life_brief_redacted=recent_life_brief_redacted,
        )

    async def _build_persona_turn_plan(
        self,
        *,
        self_memory,
        user_id: str,
        session_id: str | None = None,
        user_message: str,
        task_category: str,
        scenario: str,
        selected_tools: List[str],
        recent_user_context_cue: str | None = None,
        shared_norms: list[dict[str, Any]] | None = None,
        allow_implicit_memory: bool = True,
        conversation_language: ConversationLanguage | None = None,
    ) -> PersonaTurnPlan:
        config = PersonalityConfig()
        session_state = None
        relationship: Dict[str, Any] = {}
        milestones: List[Dict[str, Any]] = []
        features = get_personality_feature_flags()

        if self_memory is not None and hasattr(self_memory, "get_core_personality"):
            config = await self_memory.get_core_personality() or config
        if allow_implicit_memory and self_memory is not None:
            if (
                features.state_transition_enabled
                and session_id
                and hasattr(self_memory, "get_session_state")
            ):
                session_state = await self_memory.get_session_state(session_id)
            if features.state_memory_enabled and user_id and hasattr(self_memory, "get_relationship"):
                relationship = await self_memory.get_relationship(user_id) or {}
            if features.state_memory_enabled and hasattr(self_memory, "get_milestones"):
                milestones = await self_memory.get_milestones(limit=200, user_id=user_id) or []

        plan = (self.persona_turn_planner or PersonaTurnPlanner()).build_plan(
            config=config,
            user_message=user_message,
            scenario=scenario,
            task_category=task_category,
            tools=selected_tools,
            relationship=relationship,
            session_state=session_state,
            milestones=milestones,
            shared_norms=shared_norms,
            conversation_language=conversation_language,
            recent_user_context_cue=recent_user_context_cue,
        )

        return plan

    async def _build_profile_memory_context(self, *, self_memory, user_id: str) -> ProfileMemoryContext:
        user_name = ""
        preferences: Dict[str, Any] = {}
        features = get_personality_feature_flags()

        if self.user_profile_service is not None and user_id:
            fetched_name = await self.user_profile_service.get_display_name(user_id)
            if fetched_name and fetched_name != "unknown":
                user_name = fetched_name
            preferences = await self.user_profile_service.get_preference_summary(user_id)
            prompt_summary = await self.user_profile_service.get_portrait_prompt_summary(user_id)
        else:
            prompt_summary = []

        relation: Dict[str, Any] = {}
        if self_memory is not None and user_id and features.state_memory_enabled:
            relation = await self_memory.get_relationship(user_id) or {}

        recent_emotion: Dict[str, Any] = {}
        if relation:
            sentiment = float(relation.get("sentiment_score", 0.0))
            trust = float(relation.get("trust_level", 0.5))

            if sentiment >= 0.3:
                emotion_label = "positive"
            elif sentiment <= -0.3:
                emotion_label = "negative"
            else:
                emotion_label = "neutral"

            if trust >= 0.7:
                trust_label = "high"
            elif trust >= 0.4:
                trust_label = "medium"
            else:
                trust_label = "low"

            recent_emotion = {
                "sentiment_score": sentiment,
                "emotion_label": emotion_label,
                "trust_level": trust,
                "trust_label": trust_label,
            }

        return ProfileMemoryContext(
            user_id=user_id,
            user_name=user_name,
            user_preferences=preferences,
            prompt_summary=prompt_summary,
            recent_emotion=recent_emotion,
        )


__all__ = ["PromptSelfMemoryMixin"]
