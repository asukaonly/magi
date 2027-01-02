"""Tests for P1-B2: Ambient Recent Life Brief, empty-section omission, cues, and semantic reflection matching."""

from __future__ import annotations

from _shared.memory_embeddings import LocalTestEmbeddings

from contextlib import asynccontextmanager
import json
from statistics import median
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_events import correct_original
from _shared.memory_model_transport import summary_transport
from _shared.memory_stores import build_memory_store
from magi.config.models import PersonalitySettings
from magi.context.assembler import PromptContextAssembler
from magi.context.recent_life_brief import (
    RECENT_LIFE_BRIEF_MAX_TOKENS,
    RecentLifeBriefService,
    estimate_brief_tokens,
)
from magi.context.renderer import PromptContextRenderer
from magi.context.service import ContextAssemblyService
from magi.core.read_session import read_session
from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.event_contracts import (
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)
from magi.memory.l3.models import L3Candidate
from magi.personality.loader import IdentityCore, PersonalityConfig
from magi.personality.persona_journal_service import PersonaJournalService
from magi.personality.reflection_store import ReflectionStore


def _make_external_event(
    *,
    event_id: str,
    user_id: str,
    source: str,
    event_type: str,
    content: str,
    timestamp: float,
    metadata: dict | None = None,
) -> MemoryEvent:
    return MemoryEvent(
        event_id=event_id,
        correlation_id=f"corr-{event_id}",
        timestamp=timestamp,
        created_at=timestamp,
        event_type=event_type,
        source=source,
        source_item_id=f"item-{event_id}",
        memory_domain=MemoryDomain.EXTERNAL_ACTIVITY,
        ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=True,
        tom_depth=TomDepth.NONE,
        retention_class=RetentionClass.COMPRESSIBLE,
        session_id=None,
        turn_id=None,
        user_id=user_id,
        task_id=None,
        content=content,
        author_type="user",
        content_type="text",
        importance_score=0.6,
        level=1,
        metadata_json=metadata,
    )


def _extract_recent_activity_section(working_context: str) -> str:
    marker = "# Recent Authorized Activity (Background Only)"
    assert marker in working_context
    tail = working_context[working_context.index(marker) :]
    lines = tail.splitlines()
    section_lines: list[str] = []
    for index, line in enumerate(lines):
        if index > 0 and line.startswith("# "):
            break
        section_lines.append(line)
    return "\n".join(section_lines).strip()


def _build_context_service(unified_memory) -> ContextAssemblyService:
    assembler = PromptContextAssembler(
        recent_life_brief_service=RecentLifeBriefService(unified_memory),
    )
    renderer = PromptContextRenderer()
    return ContextAssemblyService(
        agent_id="chat-test",
        agent_type="chat",
        prompt_context_assembler=assembler,
        prompt_context_renderer=renderer,
        retrieval_memory_provider=AsyncMock(return_value={}),
        retrieval_memory_availability_provider=lambda: True,
    )


@pytest.mark.asyncio
async def test_recent_life_brief_prompt_injection_token_cap_forget_and_latency(tmp_path, monkeypatch) -> None:
    from magi.config import get_config
    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "chat_association")

    store = build_memory_store(
        persist_dir=str(tmp_path / "memory"),
        enable_l0=False,
        enable_l1=True,
        enable_l2=True,
        enable_l3=True,
        enable_l4=False,
    )
    await store.initialize()
    try:
        now = time.time()
        user_id = "user-b2"

        # 1. Cold-start empty user should get zero recent activity section and zero empty placeholders.
        service = _build_context_service(store)
        empty_pkg = await service.build_prompt_package(
            user_id=user_id,
            user_message="今天好累啊",
            task_category="chat",
        )
        assert "# Recent Authorized Activity" not in empty_pkg.working_context
        assert "# Memory Library" not in empty_pkg.working_context
        assert "* (empty)" not in empty_pkg.working_context
        assert "* (no preferences recorded)" not in empty_pkg.working_context

        # 2. Populate recent 72h Chrome, NetEase Music, Git, manual note, excluded note, and L3 day summary.
        events = [
            _make_external_event(
                event_id="ev-music-1",
                user_id=user_id,
                source="netease_music",
                event_type="MUSIC_PLAYED",
                content="Listened to Nujabes - Luv(sic) Part 3",
                timestamp=now - 3600 * 6,
                metadata={"track_title": "Luv(sic) Part 3", "artist": "Nujabes"},
            ),
            _make_external_event(
                event_id="ev-chrome-1",
                user_id=user_id,
                source="chrome_history",
                event_type="WEB_VISIT",
                content="Visited SQLite WAL documentation",
                timestamp=now - 3600 * 10,
                metadata={"title": "SQLite WAL Mode", "domain": "sqlite.org"},
            ),
            _make_external_event(
                event_id="ev-git-1",
                user_id=user_id,
                source="git_activity",
                event_type="GIT_COMMIT",
                content="Committed retrieval ranking fixes in magi",
                timestamp=now - 3600 * 12,
                metadata={"repo": "magi", "commit_message": "fix timeline hybrid search"},
            ),
            _make_external_event(
                event_id="ev-note-1",
                user_id=user_id,
                source="manual",
                event_type="manual_entry",
                content="今天项目收尾好累，压力大有点失眠",
                timestamp=now - 3600 * 3,
                metadata={"mood": "tired"},
            ),
            _make_external_event(
                event_id="ev-private-1",
                user_id=user_id,
                source="manual",
                event_type="manual_entry",
                content="SECRET_SHOULD_NOT_APPEAR",
                timestamp=now - 3600 * 2,
                metadata={"exclude_from_llm": True},
            ),
        ]
        for event in events:
            await store.l1.store(event)

        await store.l3.upsert_candidate(
            candidate=L3Candidate(
                summary_type="temporal",
                summary_category="day",
                content="Wrapped up timeline search debugging and unwound with Nujabes at night.",
                source_event_ids=["ev-git-1", "ev-music-1"],
                insight_key="day-brief-test",
            ),
            summary_overrides={"period_start": now - 3600 * 14, "period_end": now - 3600 * 2},
        )

        private_summary = "Private rehearsal location"
        await store.l3.upsert_candidate(
            candidate=L3Candidate(
                summary_type="temporal",
                summary_category="day",
                content=private_summary,
                source_event_ids=["ev-music-1", "ev-private-1"],
                insight_key="mixed-visibility-day",
            ),
            summary_overrides={"period_start": now - 3600 * 24, "period_end": now - 3600},
        )

        # 3. Cold miss assembly must succeed fast (<50ms is expected in normal env) with 0 LLM calls.
        t0 = time.perf_counter()
        pkg = await service.build_prompt_package(
            user_id=user_id,
            user_message="今天好累啊",
            task_category="chat",
        )
        cold_ms = (time.perf_counter() - t0) * 1000.0
        assert cold_ms < 500.0  # generous CI ceiling; hot cache is strictly checked below

        section = _extract_recent_activity_section(pkg.working_context)
        assert estimate_brief_tokens(section) <= RECENT_LIFE_BRIEF_MAX_TOKENS
        assert "Music: Luv(sic) Part 3 - Nujabes" in section
        assert "Browsing: SQLite WAL Mode (sqlite.org)" in section
        assert "Git: magi: fix timeline hybrid search" in section
        assert "Note: 今天项目收尾好累" in section
        assert "Wrapped up timeline search debugging" in section
        assert all(event.event_id not in section for event in events)
        assert "[l3 |" not in section and "summary_" not in section
        assert "SECRET_SHOULD_NOT_APPEAR" not in pkg.working_context
        assert private_summary not in pkg.working_context
        local_brief = await service._prompt_context_assembler.recent_life_brief_service.build_brief(
            user_id=user_id, is_local_provider=True,
        )
        assert private_summary in "\n".join(local_brief.entries)
        assert "* (empty)" not in pkg.working_context
        assert "# Memory Library" not in pkg.working_context
        # Restrained 24h cue from low-mood manual note is attached to turn steer.
        assert "## Recent User Context Cue" in pkg.working_context
        assert "without lecturing" in pkg.working_context

        # 4. Check reuse separately from latency. Each hit still reads the live visibility revision.
        brief_service = service._prompt_context_assembler.recent_life_brief_service
        assert brief_service is not None
        async with read_session():
            cached_brief = await brief_service.build_brief(user_id=user_id)
            assert cached_brief.entries
            hit_ms = []
            for _ in range(9):
                t_hit = time.perf_counter()
                hit = await brief_service.build_brief(user_id=user_id)
                hit_ms.append((time.perf_counter() - t_hit) * 1000.0)
                assert hit.entries is cached_brief.entries
            assert median(hit_ms) < 5.0, hit_ms
            await cached_brief.before_dispatch()

            # 5. Even a reused reader must see the withdrawal before dispatch.
            forgotten = await store.forget_source_event("ev-chrome-1")
            assert forgotten is True
            with pytest.raises(RuntimeError, match="Recent activity evidence"):
                await cached_brief.before_dispatch()

        pkg_after_forget = await service.build_prompt_package(
            user_id=user_id,
            user_message="今天好累啊",
            task_category="chat",
        )
        section_after = _extract_recent_activity_section(pkg_after_forget.working_context)
        assert "ev-chrome-1" not in section_after
        assert "SQLite WAL Mode" not in section_after
        assert "Music: Luv(sic) Part 3 - Nujabes" in section_after
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_recent_life_brief_strictly_enforces_350_token_cap_under_heavy_load(tmp_path, monkeypatch) -> None:
    from magi.config import get_config
    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "chat_association")

    store = build_memory_store(
        persist_dir=str(tmp_path / "memory"),
        enable_l0=False,
        enable_l1=True,
        enable_l2=False,
        enable_l3=False,
        enable_l4=False,
    )
    await store.initialize()
    try:
        now = time.time()
        sources = [
            "manual",
            "netease_music",
            "git_activity",
            "calendar",
            "chrome_history",
            "photo_library",
            "screen_time",
            "terminal_history",
        ]
        for idx, source in enumerate(sources):
            for j in range(3):
                await store.l1.store(
                    _make_external_event(
                        event_id=f"ev-{source}-{j}",
                        user_id="user-heavy",
                        source=source,
                        event_type="ACTIVITY",
                        content=(
                            f"这是一条很长的活动记录描述用于验证近况摘要严格不超过三百五十个token预算 "
                            f"source={source} item={j} detail={'详细内容' * 15}"
                        ),
                        timestamp=now - (idx * 600 + j * 60),
                    )
                )

        brief_service = RecentLifeBriefService(store)
        brief = await brief_service.build_brief(user_id="user-heavy", now=now)
        rendered = "\n".join(PromptContextRenderer()._render_recent_life_brief(list(brief.entries)))
        assert brief.entries
        assert estimate_brief_tokens(rendered) <= RECENT_LIFE_BRIEF_MAX_TOKENS
        assert brief.estimated_tokens <= RECENT_LIFE_BRIEF_MAX_TOKENS
    finally:
        await store.shutdown()


@pytest.fixture
async def activity_store(tmp_path, monkeypatch):
    from magi.config import get_config

    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "chat_association")
    store = build_memory_store(
        persist_dir=str(tmp_path / "memory"), enable_l0=False, enable_l1=True,
        enable_l2=False, enable_l3=True, enable_l4=False,
    )
    await store.initialize()
    try:
        now = time.time()
        for index, content in enumerate(("Private rehearsal", "Public concert")):
            await store.l1.store(_make_external_event(
                event_id=f"activity-{index}", user_id="u", source="calendar",
                event_type="calendar.event", content=content, timestamp=now - 200 - index,
            ))
        await store.l3.upsert_candidate(
            candidate=L3Candidate(
                summary_type="temporal", summary_category="day", content="Rehearsal review.",
                source_event_ids=["activity-0", "activity-1"], insight_key="day-review",
            ),
            summary_overrides={"period_start": now - 600, "period_end": now - 100},
        )
        yield store
    finally:
        await store.shutdown()


@pytest.mark.parametrize("change", ["seal", "correct", "withdraw", "swap"])
async def test_activity_rechecks_originals_and_summary_lineage_with_a_warm_cache(activity_store, change):
    import aiosqlite

    from magi.memory.personal_history import PersonalHistory
    from magi.memory.seal_store import SealStore
    from magi.memory.source_event_governance import tombstone_source_event_ids

    if change == "swap":
        await correct_original(activity_store.memory_db_path, "unrelated")
    service = RecentLifeBriefService(activity_store)
    first = await service.build_brief(user_id="u")
    assert "Private rehearsal" in str(first.entries)
    assert "Rehearsal review." in str(first.entries)

    if change == "seal":
        await SealStore(PersonalHistory(activity_store, user_id="u", client_id="local-owner")).seal("activity-0")
    elif change == "swap":
        async with aiosqlite.connect(activity_store.memory_db_path) as db:
            await db.execute(
                "UPDATE memory_correction_evidence_events SET event_id='activity-0' WHERE event_id='unrelated'"
            )
            await db.commit()
    elif change == "correct":
        await correct_original(activity_store.memory_db_path, "activity-0")
    else:
        async with aiosqlite.connect(activity_store.memory_db_path) as db:
            await tombstone_source_event_ids(db, event_ids=["activity-0"], reason="test", created_at=30)
            await db.commit()
    with pytest.raises(RuntimeError, match="Recent activity evidence"):
        await first.before_dispatch()
    second = await service.build_brief(user_id="u")
    assert "rehearsal" not in str(second.entries).casefold()
    assert "Public concert" in str(second.entries)


async def test_activity_never_bypasses_unavailable_governance(activity_store, monkeypatch, tmp_path):
    service = _build_context_service(activity_store)
    monkeypatch.setattr(activity_store, "l3", None)
    monkeypatch.setattr(activity_store, "memory_db_path", str(tmp_path / "missing.db"))
    pkg = await service.build_prompt_package(user_id="u", user_message="hi", task_category="chat")
    assert "Private rehearsal" not in pkg.working_context
    assert "# Recent Authorized Activity" not in pkg.working_context


async def test_activity_and_cache_obey_retained_source_scope(activity_store):
    from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope

    service = RecentLifeBriefService(activity_store)
    first = await service.build_brief(user_id="u")
    assert "Private rehearsal" in str(first.entries)
    scope = RetainedSourceScope(("concert",), lambda row: row["event_id"] == "activity-1")
    with bind_retained_scope(scope):
        scoped = await service.build_brief(user_id="u")
        assert "rehearsal" not in str(scoped.entries).casefold()
        assert "Public concert" in str(scoped.entries)
        with pytest.raises(RuntimeError, match="Recent activity evidence"):
            await first.before_dispatch()
    await scoped.before_dispatch()
    assert (await service.build_brief(user_id="u")).entries == first.entries


async def test_activity_removes_only_the_matched_owner_original_before_grouping(activity_store):
    from magi.memory.chat_association import ChatAssociation, OwnerRecord

    service = RecentLifeBriefService(activity_store)
    assembler = PromptContextAssembler(recent_life_brief_service=service)
    now = time.time()
    texts = ["Piano lesson", "Dress rehearsal"]
    for index, text in enumerate(texts):
        await activity_store.l1.store(_make_external_event(
            event_id=f"note-{index}", user_id="u", source="manual_entry",
            event_type="manual_entry.note", content=text, timestamp=now - index - 1,
        ))
    await activity_store.l1.store(_make_external_event(
        event_id="unrelated", user_id="u", source="music",
        event_type="music.played", content="Recording [manual_entry | note-0]", timestamp=now - 10,
    ))
    full = await service.build_brief(user_id="u")
    assert any("Piano lesson; Dress rehearsal" in item for item in full.entries)
    for index in (0, 1, 0):
        accepted = AsyncMock()
        record = OwnerRecord("2026-01-01", "manual_entry", f"note-{index}", texts[index])
        context = await assembler.assemble(
            agent_id="agent", agent_type="chat", scenario="chat", task_category="general",
            user_id="u", session_id="session", self_memory=None, persona_name="default",
            user_message="What did I schedule?",
            retrieved_memory_payload={"chat_association": ChatAssociation((), accepted, record=record)},
        )
        brief = context.self_memory.recent_life_brief
        assert [line for line in brief if line.startswith("- Note")] == [f"- Note: {texts[1 - index]}"]
        assert any("Recording [manual_entry | note-0]" in line for line in brief)
        assert context.self_memory.retrieval_memory.owner_record == record
        await context.self_memory.before_dispatch()
        accepted.assert_awaited_once()
    assert (await service.build_brief(user_id="u")).entries == full.entries


async def test_activity_omits_already_selected_mood_from_cues_and_preserves_unrelated_dispatch(activity_store):
    from magi.memory.chat_association import OwnerRecord

    timestamp = time.time() - 30
    await activity_store.l1.store(_make_external_event(
        event_id="tired", user_id="u", source="manual_entry",
        event_type="manual_entry.note", content="Today I felt exhausted.", timestamp=timestamp,
    ))
    service = RecentLifeBriefService(activity_store)
    record = OwnerRecord("2026-01-01", "manual_entry", "tired", "Today I felt exhausted.")
    full = await service.build_brief(user_id="u")
    assert "low mood" in full.recent_user_context_cue
    selected = await service.build_brief(user_id="u", owner_record=record)
    assert "exhausted" not in str(selected.entries)
    assert "low mood" not in (selected.recent_user_context_cue or "")
    await activity_store.l1.store(_make_external_event(
        event_id="other", user_id="another", source="calendar",
        event_type="calendar.event", content="Unrelated", timestamp=timestamp,
    ))
    await full.before_dispatch()
    await selected.before_dispatch()


@pytest.mark.parametrize("replacement", ["second", "summary", "lineage"])
async def test_same_activity_text_does_not_authorize_a_substituted_original(activity_store, monkeypatch, replacement):
    service = RecentLifeBriefService(activity_store)
    first = await service.build_brief(user_id="u")
    assert first.entries
    if replacement == "second":
        read = activity_store.l1.query_events

        async def moved(**kwargs):
            rows = await read(**kwargs)
            return [dict(row, event_id="replacement") if row["event_id"] == "activity-1" else row for row in rows]

        monkeypatch.setattr(activity_store.l1, "query_events", moved)
    else:
        summaries = activity_store.l3.list_summaries

        async def revised(**kwargs):
            days = await summaries(**kwargs)
            change = {"summary_id": "replacement"} if replacement == "summary" else {"source_event_ids": ["activity-1"]}
            return [dict(day, **change) for day in days]

        monkeypatch.setattr(activity_store.l3, "list_summaries", revised)
    await activity_store.l1.store(_make_external_event(
        event_id="unrelated-change", user_id="another", source="calendar",
        event_type="calendar.event", content="Unrelated", timestamp=time.time() - 20,
    ))
    second = await service.build_brief(user_id="u")
    assert second.entries == first.entries
    with pytest.raises(RuntimeError, match="Recent activity evidence"):
        await first.before_dispatch()
    await second.before_dispatch()


@pytest.mark.parametrize("budget", [0, 48, 80, 94, 122, 350])
async def test_activity_header_and_newlines_are_inside_the_brief_budget(activity_store, budget):
    brief = await RecentLifeBriefService(activity_store, max_tokens=budget).build_brief(user_id="u")
    rendered = "\n".join(PromptContextRenderer()._render_recent_life_brief(list(brief.entries)))
    assert estimate_brief_tokens(rendered) <= brief.estimated_tokens <= budget
    if budget >= 122:
        assert "Rehearsal review." in rendered
    assert "summary_" not in rendered and "activity-" not in rendered


@pytest.mark.asyncio
async def test_persona_journal_relevant_supports_semantic_and_chinese_lexical_matching(
    tmp_path,
    ensure_db_schema,
    monkeypatch,
) -> None:
    @asynccontextmanager
    async def guard():
        yield

    path = tmp_path / "growth.db"
    ensure_db_schema("growth_memory", path)
    settings = PersonalitySettings(enable_background_reflection=True)
    monkeypatch.setattr(
        "magi.personality.persona_journal_service.get_config",
        lambda: SimpleNamespace(agent=SimpleNamespace(personality=settings)),
    )
    persona = SimpleNamespace(
        persona_id="p1",
        updated_at=2,
        identity_revision=1,
        name="Magi",
        config=PersonalityConfig(
            name="Magi", description="Thoughtful",
            identity_core=IdentityCore(identity_statement="Stay grounded"),
        ),
    )
    events = [
        {
            "event_id": "e1",
            "session_id": "private",
            "turn_id": "e1-turn",
            "user_id": "u1",
            "source": "chat",
            "author_type": "user",
            "content": "最近总喜欢深夜循环听爵士乐放松。",
            "timestamp": time.time() - 1800,
        },
        {
            "event_id": "e2",
            "session_id": "private",
            "turn_id": "e2-turn",
            "user_id": "u1",
            "source": "chat",
            "author_type": "user",
            "content": "我想把数据库迁移放到周末处理。",
            "timestamp": time.time() - 1700,
        },
    ]

    class _FakeEmbeddingService(LocalTestEmbeddings):
        model_name = "bge-small"
        embedding_dimension = 3

        async def get_active_profile(self, *, text_builder_version: str):
            profile = await super().get_active_profile(text_builder_version=text_builder_version)
            profile.profile_id = f"local:{text_builder_version}"
            return profile

        async def embed_text(self, text: str) -> EmbeddingResult:
            if any(k in text for k in ("爵士", "旋律", "音乐", "night")):
                vec = [1.0, 0.0, 0.0]
            elif any(k in text for k in ("数据库", "迁移", "schema")):
                vec = [0.0, 1.0, 0.0]
            else:
                vec = [0.0, 0.0, 1.0]
            return EmbeddingResult(model_name="bge-small", dimension=3, vector=vec)

        async def _embed_texts_local(self, texts: list[str]) -> list[EmbeddingResult]:
            return [await self.embed_text(text) for text in texts]

    evidence = SimpleNamespace(
        memory=SimpleNamespace(
            memory_operation_guard=guard,
            memory_operation_epoch=lambda: 1,
        ),
        governance_revision=AsyncMock(return_value="r1"),
        recent=AsyncMock(return_value=events),
        last_chat_at=AsyncMock(return_value=0),
        current=AsyncMock(side_effect=lambda _user, ids: [e for e in events if e["event_id"] in ids]),
    )
    drafts = [
        {
            "kind": "perspective",
            "topic": "深夜爵士放松",
            "content": "用户夜间经常借爵士乐舒缓压力。",
            "applicability": "聊到深夜听歌或放松方式时",
            "citations": [{"event_id": "u1", "quote": "深夜循环听爵士乐"}],
        },
        {
            "kind": "open_question",
            "topic": "周末数据库迁移",
            "content": "数据库迁移的窗口安排是否需要提前备份验证。",
            "applicability": "讨论数据库变更计划时",
            "citations": [{"event_id": "u2", "quote": "数据库迁移放到周末"}],
        },
    ]
    service = PersonaJournalService(
        store=ReflectionStore(str(path)),
        evidence=evidence, embedding_service=_FakeEmbeddingService(),
        personas=SimpleNamespace(
            get=AsyncMock(return_value=persona),
            get_by_slug=AsyncMock(return_value=persona),
            get_active_id=AsyncMock(return_value="p1"),
        ),
        allow_events=AsyncMock(side_effect=lambda rows, persona: {r["event_id"] for r in rows}),
    )
    replies = [
        json.dumps({"thoughts": drafts}, ensure_ascii=False),
        json.dumps({"reviews": [{"covered": True, "attributed": True}] * 2}),
    ]
    async with summary_transport(replies=replies) as (pool, calls):
        monkeypatch.setattr("magi.personality.reflection_inference.get_scenario_llm_pool", lambda: pool)
        assert await service.reflect("u1", "p1") == "completed"
        assert len(calls) == 2

    # Cross-wording semantic match ("旋律" does not literally appear in thought text).
    semantic_hits = await service.relevant(
        user_id="u1",
        persona_id="p1",
        query="今晚想放点轻缓旋律",
    )
    assert len(semantic_hits) == 1
    assert "爵士乐" in semantic_hits[0]["content"]

    # Unrelated query yields empty list even with semantic scoring enabled.
    unrelated = await service.relevant(
        user_id="u1",
        persona_id="p1",
        query="tomorrow flight ticket",
    )
    assert unrelated == []

    # Disable embeddings -> jieba/bigram lexical fallback still catches offset Chinese words ("听爵士").
    service._embeddings = None
    lexical_hits = await service.relevant(
        user_id="u1",
        persona_id="p1",
        query="又在听爵士了",
    )
    assert len(lexical_hits) == 1
    assert "爵士乐" in lexical_hits[0]["content"]
