"""Regression checks for independent selection and source authorization."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from magi.demo.content import load_edition
from magi.demo.experiences import DemoExperiences
from magi.demo.history import open_history
from magi.memory.l2.experiences.organization import OrganizationStore
from magi.memory.period_originals import ReviewPeriod
from magi.memory.personal_history import HistoryChanged, PersonalHistory
from magi.memory.seal_store import SealStore
from magi.timeline.album import candidates
from magi.timeline.album.candidates import build_pool
from magi.timeline.album.coverage import check_coverage
from magi.timeline.album.reading import Scope
from magi.timeline.album.selection import candidate, for_model, ranked

ZONE = ZoneInfo("Asia/Shanghai")


def _pick(body, *, saved=False, **fields):
    row = dict(
        source="chat",
        event_id="abc",
        timestamp=100,
        content=body,
        author_type="user",
        user_id="u",
        memory_domain="user_authored",
        event_type="UserMessage",
        content_type="text",
        metadata_json={},
        correction_status="uncorrected",
    )
    return candidate(
        {**row, **fields},
        owner="u",
        include_chat=True,
        zone=ZONE,
        saved=saved,
        experience_id=None,
    )


@pytest.mark.parametrize(
    "text",
    ["git status", "帮我修复这段代码", "const data = 1;\nimport test", "真受够了", "助手：收到"],
)
def test_do_not_promote_commands_code_or_private_venting(text):
    assert _pick(text) is None


@pytest.mark.parametrize("question", ["我最近在听什么歌？", "What did I listen to recently?"])
def test_lookup_is_not_a_memory_unless_deliberately_kept(question):
    assert _pick(question) is None
    assert _pick(question, saved=True).lane == "saved"
    assert _pick("我最近在听什么歌？想起了那次去海边的路。")


def test_private_snapshot_is_not_a_candidate_even_when_saved():
    assert (
        _pick(
            "a trip",
            saved=True,
            metadata_json={
                "activity_snapshot": {"provenance": {"privacy_level": "private"}},
            },
        )
        is None
    )
    assert _pick("a trip", source="browser") is None
    assert (
        _pick(
            "a trip",
            source="custom",
            metadata_json={"source_facets": [{"name": "browser.title", "text": "a trip"}]},
        )
        is None
    )


def test_authorship_is_independent_from_permission_and_marks():
    for changes in (
        {"author_type": "assistant"},
        {"source": "history_import"},
        {"correction_status": "later_corrected"},
        {"author_type": "external"},
        {"metadata_json": {"privacy_labels": ["sensitive"]}},
        {"metadata_json": {"source_connection_id": "another"}},
        {"metadata_json": {"confidential_hint": True}},
        {"user_id": "other"},
    ):
        assert _pick("原来的咖啡杯", saved=True, **changes) is None
    note = _pick("早上的咖啡", source="manual_entry", metadata_json={"exclude_from_llm": True})
    assert note and not note.model_allowed and not for_model([note])
    imported = _pick(
        "早上的咖啡",
        source="history_import",
        metadata_json={
            "history_import": {
                "historical": True,
                "speaker_role": "user",
                "source_role": "user",
                "timestamp_confidence": "exact",
            }
        },
    )
    assert imported and imported.lane == "words"


async def test_missing_originals_are_recovered_without_changing_calendar_limits(tmp_path: Path):
    edition = load_edition()
    async with open_history(tmp_path, edition.records) as history:
        for number, ref in [(9, "0925-2129"), (12, "1203-1320")]:
            month = ReviewPeriod.month(date(2025, number, 1), ZONE)
            result = await build_pool(history, month, now=month.end, include_chat=True)
            assert not result.partial
            assert result.coverage({ref})["sampled_matches"] == 0
            assert result.coverage({ref})["candidate_matches"] == 1
            counts = await check_coverage(history, Scope(month, True, None, ()), {ref})
            assert counts["preview"] == 0 and counts["candidates"] == 1
            assert counts["permitted"] == counts["shortlisted"] == 0
            assert counts["missed"] == counts["unavailable"] == counts["excluded"] == 0
            assert not for_model(result.items)  # The sample edition is strictly local.
            assert len(set(p.event_id for p in result.items)) == len(result.items)
            assert all(month.start <= p.timestamp < month.end for p in result.items)
            default = await build_pool(history, month, now=month.end)
            assert default.items and not any(p.source == "chat" for p in default.items)
            assert len(ranked(default.items, limit=4)) <= 4
        await DemoExperiences(history, edition.experiences).seed()
        result = await build_pool(history, month, now=month.end, include_chat=True)
        assert any(p.event_id == "1212-2213" and p.experience_id for p in result.items)
        store = OrganizationStore(history.memory.l2.db_path, history.user_id)
        await store.respond("less", [ref], None)
        counts = await check_coverage(history, Scope(month, True, None, ()), {ref})
        assert counts["excluded"] == 1 and counts["missed"] == counts["candidates"] == 0
        marked = await build_pool(history, month, now=month.end, saved=frozenset([ref]))
        assert not any(p.event_id == ref for p in marked.items)
        paired = PersonalHistory(history.memory, user_id=history.user_id, client_id="paired")
        assert not (await build_pool(paired, month, now=month.end, include_chat=True)).items


async def test_source_budget_does_not_sacrifice_first_utterance_or_leak_partial(
    tmp_path, monkeypatch
):
    month = ReviewPeriod.month(date(2025, 12, 1), ZONE)
    records = [
        dict(
            id=f"row-{i}",
            source="chat",
            thread="a",
            role="user",
            text=f"散步散到河边 {i}",
            at=f"2025-12-01T10:{i // 60:02}:{i % 60:02}+08:00",
        )
        for i in range(250)
    ]
    async with open_history(tmp_path, records) as history:
        pool = await build_pool(history, month, now=month.end, include_chat=True)
        assert len(pool.items) == 250 and not pool.partial and len(pool.sampled) <= 3
        assert len(for_model(pool.items)) == 0
        seals = SealStore(history)
        handle = await seals.seal("row-0")
        hidden = await build_pool(
            history, month, now=month.end, include_chat=True, saved=frozenset({"row-0"})
        )
        assert len(hidden.items) == 249 and all(p.event_id != "row-0" for p in hidden.items)
        await seals.release(handle)
        monkeypatch.setattr(candidates, "_SOURCE_PAGES", 1)
        limited = await build_pool(
            history, month, now=month.end, include_chat=True, saved=frozenset(["row-0"])
        )
        assert limited.partial and len(limited.items) == 101
        assert ranked(limited.items, limit=1)[0].event_id == "row-0"
        assert not (await build_pool(history, month, now=month.start)).items
        assert not any(item.source == "history_import" for item in limited.items)
        revisions = iter([(1,), (2,)])

        async def changing(_):
            return next(revisions)

        monkeypatch.setattr(candidates, "governance_revision", changing)
        with pytest.raises(HistoryChanged):
            await build_pool(history, month, now=month.end)


def test_shortlist_is_diverse_even_when_logs_outnumber_originals():
    words = [_pick(f"wrote something {i}", event_id=f"w{i}") for i in range(70)]
    logs = [_pick(f"news {i}", source="calendar", event_id=f"n{i}") for i in range(150)]
    chosen = for_model(words + logs)
    assert len(chosen) == 80 and sum(row.source == "chat" for row in chosen) >= 60
    assert ranked([words[0], words[0]], limit=4) == [words[0]]
