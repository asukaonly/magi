"""Short-lived, owner-only read ports for a saved persona's editor trial."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date
from functools import partial
import hmac
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from magi.config import get_config
from magi.context.assembler import PromptContextAssembler
from magi.context.recent_life_brief import RecentLifeBriefService
from magi.context.user_profile_service import UserProfileService
from magi.core.sqlite import sqlite_read_only_scope
from magi.identity.defaults import CANONICAL_LOCAL_USER
from magi.memory.chat_association import ChatAssociation, related_user_quotes
from magi.memory.history_governance import governance_revision
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
from magi.personality.communication import ConversationLanguage
from magi.personality.growth_memory import GrowthMemoryEngine
from magi.personality.loader import PersonalityConfig
from magi.personality.presentation import resolve_edit
from magi.personality.reflection_policy import PersonaChatState

from .comparison import model_key, trial_key

if TYPE_CHECKING:
    from magi.chat.ports import ChatRepository
    from magi.context.contracts import PromptPackage
    from magi.personality.persona_journal_service import PersonaJournalService


class TrialExpired(RuntimeError):
    """The trial must start over without sending the previous transcript."""


class TrialUnavailable(RuntimeError):
    """The optional relationship reader cannot establish a safe snapshot."""


@dataclass(frozen=True, slots=True)
class TrialRuntime:
    journal: PersonaJournalService
    store: ChatRepository
    available: Callable[[], bool]


@dataclass(frozen=True, slots=True)
class TrialSource:
    persona_id: str
    updated_at: float
    locale: str


class TrialRelationship:
    """One request only. No session, active SelfMemory, postprocessing or persistence."""

    user_id = CANONICAL_LOCAL_USER

    def __init__(
        self, runtime: TrialRuntime, source: TrialSource, draft: PersonalityConfig,
        language: ConversationLanguage, category: str,
    ) -> None:
        from magi.chat.task_agent.previous_exchange import original_participation

        self.runtime = runtime
        self.source = source
        self.persona_id = source.persona_id
        self.personality_name = draft.name
        self.language = language
        self.category = category
        self.memory = runtime.journal.evidence.memory
        self.use = UseContext.capture(
            owner_id=self.user_id, sender_ref=self.user_id, persona_id=self.persona_id,
            purpose="chat", visibility_scope=OWNER_PRIVATE,
            chat_receipt=partial(original_participation, runtime.store),
        )
        self.config = draft
        self.revision = ""
        self._include_perspectives = False
        self._relationship: dict[str, Any] = {}
        self._milestones: list[dict[str, Any]] = []
        self._checked_journal = False
        self._retrieved = False
        self._profiles = UserProfileService(unified_memory=self.memory)
        self._prior: list[ChatAssociation | None] = []
        self._association: ChatAssociation | None = None

    @contextmanager
    def reading(self) -> Iterator[None]:
        """Restrict every dependency and recheck, including pooled database readers."""
        try:
            with sqlite_read_only_scope(), bind_use(self.use):
                self._require_access()
                yield
                self._require_access()
        except (TrialExpired, TrialUnavailable):
            raise
        except (KeyError, PermissionError) as exc:
            raise TrialExpired from exc
        except Exception as exc:
            raise TrialUnavailable from exc

    def _require_access(self) -> None:
        if (not self.runtime.available() or not self.use.state_enabled
                or not self.use.permits_private(self.user_id, self.persona_id)
                or self.memory.memory_clear_in_progress()
                or ConversationLanguage.configured() != self.language):
            raise TrialExpired

    async def _read_revision(self, *, initial: bool = False) -> str:
        journal = self.runtime.journal
        profiles = self._profiles if initial else UserProfileService(unified_memory=self.memory)
        profile_key = trial_key(
            await profiles.get_display_name(self.user_id),
            await profiles.get_preference_summary(self.user_id),
            await profiles.get_portrait_prompt_summary(self.user_id),
        )
        async with self.memory.memory_operation_guard():
            record = (await journal.personas.get(self.persona_id)).for_locale(self.language.locale)
            if record.updated_at != self.source.updated_at or record.locale != self.source.locale:
                raise TrialExpired
            growth = GrowthMemoryEngine(journal.store.db_path, persona_id=self.persona_id)
            profile = await growth.get_relationship(self.user_id)
            milestones = await growth.get_milestones(limit=200, user_id=self.user_id)
            if initial:
                edit = resolve_edit(record.config, self.config, builtin=record.is_builtin)
                self.config = edit.config
                self._include_perspectives = not edit.core_changed
                self._relationship = asdict(profile) if profile else {}
                self._milestones = [asdict(m) for m in milestones]
            config = get_config()
            return trial_key(
                "relationship", self.use.cache_partition, id(config.agent), id(self.memory),
                self.persona_id, record.updated_at, record.identity_revision, self.source.locale,
                profile_key, model_key(config.llm), self.language.preference, self.language.fallback, self.category,
                date.today().isoformat(), await governance_revision(self.memory),
                getattr(self.memory.l1, "mutation_version", None),
                getattr(getattr(self.memory, "l3", None), "mutation_version", None),
                asdict(profile) if profile else None, [dict(asdict(m), type=m.type.value) for m in milestones],
                await journal.preview_revision(self.user_id, self.persona_id),
            )

    async def prepare(self, history: list[tuple[str, str]], history_key: str | None) -> None:
        """Authorize the exact prefix before showing any of it to a provider."""
        with self.reading():
            self.revision = await self._read_revision(initial=True)
            # A chat message may already be hidden while its L1 projection still exists.
            # Re-establish those original-recipient checks without storing any prior prompt.
            questions = [text for role, text in history if role == "user"]
            if len(questions) > 10:
                raise TrialExpired
            self._prior = [await self._associate(text) for text in questions]
            if history and not hmac.compare_digest(self._sign(history, self._prior), history_key or ""):
                raise TrialExpired

    def _sign(self, history: list[tuple[str, str]], associations: list[ChatAssociation | None]) -> str:
        facts = [
            (item.quotes, asdict(item.exchange) if item.exchange else None,
             asdict(item.record) if item.record else None) if item else None
            for item in associations
        ]
        return trial_key("transcript", self.revision, history, facts)

    def next_key(self, history: list[tuple[str, str]], question: str, answer: str) -> str:
        """Sign at most ten complete rounds, preserving reactions and silent turns."""
        items = [*history, ("user", question)]
        if answer:
            items.append(("assistant", answer))
        starts = [index for index, (role, _) in enumerate(items) if role == "user"]
        return self._sign(items[starts[-10]:] if len(starts) > 10 else items, [*self._prior, self._association][-10:])

    def assembler(self) -> PromptContextAssembler:
        """Isolate even read-through caches from the running conversation."""
        return PromptContextAssembler(
            persona_journal_service_factory=lambda: self,
            user_profile_service=self._profiles,
            recent_life_brief_service=RecentLifeBriefService(self.memory),
        )

    async def get_core_personality(self) -> PersonalityConfig:
        return self.config

    async def get_relationship(self, user_id: str) -> dict[str, Any]:
        return self._relationship if user_id == self.user_id else {}

    async def get_milestones(self, *, limit: int, user_id: str) -> list[dict[str, Any]]:
        return self._milestones[:limit] if user_id == self.user_id else []

    async def chat_state(self, **turn: Any) -> PersonaChatState:
        if turn["user_id"] != self.user_id or turn["persona_id"] != self.persona_id or turn["session_id"]:
            raise TrialExpired
        state = await self.runtime.journal.chat_state(
            **turn, preview=True, include_perspectives=self._include_perspectives,
        )
        self._checked_journal = state.before_dispatch is not None
        return state

    async def retrieve(self, *, user_id: str, context_text: str, **_: Any) -> dict[str, Any]:
        """Allow verified associations, never the live workbench or unfinished session."""
        if user_id != self.user_id:
            raise TrialExpired
        self._association = await self._associate(context_text)
        self._retrieved = True
        return {"chat_association": self._association}

    async def _associate(self, question: str) -> ChatAssociation | None:
        from magi.chat.task_agent.previous_exchange import owns_exchange, verified_original

        if self.category != "chat":
            return None
        return await related_user_quotes(
            self.memory, user_id=self.user_id, excluded_turn_ids=frozenset({f"trial:{uuid4()}"}),
            query=question, persona_id=self.persona_id,
            verify_exchange=partial(owns_exchange, self.runtime.store),
            verify_original=partial(verified_original, self.runtime.store),
        )

    async def verify(self, package: PromptPackage) -> None:
        """Fail closed on swallowed assembly errors, changes during queueing or late revocation."""
        try:
            with self.reading():
                check = package.prompt_context.self_memory.before_dispatch
                if not (self.revision and self._checked_journal and self._retrieved and check):
                    raise TrialUnavailable
                for association in self._prior:
                    if association:
                        await association.before_dispatch()
                await check()
                if self.revision != await self._read_revision():
                    raise TrialExpired
        except TrialUnavailable as exc:
            if self._checked_journal and self._retrieved:
                raise TrialExpired from exc
            raise
