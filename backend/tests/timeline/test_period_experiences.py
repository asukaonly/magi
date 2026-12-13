"""Confirmed experience progress must not depend on generic preview ranking."""

from dataclasses import replace

from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.l1.overview_contracts import EventOverview, EventOverviewPreview
from magi.memory.l2.experiences.curation_drafts import DraftStore
from magi.memory.personal_history import PersonalHistory
from magi.timeline.period_moments import pick_moments
from memory.test_durable_forgetting import _build_memory, _event


async def test_pinned_progress_uses_exact_member_dates_without_a_sampled_preview(tmp_path):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        owner = CANONICAL_LOCAL_USER
        store = DraftStore(memory.l2.db_path, owner)
        for key, stamp in (
            ("outside", 1),
            ("Kyoto station", 11),
            ("River", 14),
            ("Tea", 19),
            ("Later", 21),
        ):
            await memory.l1.store(
                replace(
                    _event(key, content=key, timestamp=stamp),
                    user_id=owner,
                    source="chrome_history",
                    metadata_json={
                        "local_only": key == "outside",
                        "activity_snapshot": {"title": key},
                    },
                )
            )

        async def save(name, times):
            draft = await store.create_draft(name, {}, times)
            return await store.confirm(
                draft, (await store.read_draft(draft))["revision"], name + "-save", times
            )

        pinned = await save("trip", {"outside": 1, "Kyoto station": 11})
        await store.annotate(
            pinned, (await store.read(pinned))["annotation_revision"], {"user_pinned": True}
        )
        other = await save("walk", {"River": 14, "Tea": 19})
        await save("overlaps-without-activity", {"outside": 1, "Later": 21})
        owner_history = PersonalHistory(memory, user_id=owner, client_id="local-owner")
        paired_history = PersonalHistory(memory, user_id=owner, client_id="paired")
        empty = EventOverview()
        _, week = await pick_moments(owner_history, empty, start=10, cutoff=20, monthly=False)
        assert [story.experience_id for story in week.stories] == [pinned]
        assert week.stories[0].title == "Kyoto station"
        assert [row.event_id for row in week.stories[0].moments] == ["Kyoto station"]
        _, month = await pick_moments(owner_history, empty, start=10, cutoff=20, monthly=True)
        assert [story.experience_id for story in month.stories] == [pinned, other]
        assert [row.title for row in month.stories[1].moments] == ["River", "Tea"]
        _, paired = await pick_moments(paired_history, empty, start=10, cutoff=20, monthly=True)
        assert [story.experience_id for story in paired.stories] == [other]
        assert "outside" not in str(paired)
    finally:
        await memory.shutdown()


async def test_note_beats_repetitive_browsing_and_two_notes_are_distinct(tmp_path):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        previews = []
        for stamp, body, source in (
            (1, "River walk", "manual_entry"),
            (2, "Evening song", "manual_entry"),
            (3, "News", "chrome_history"),
            (4, "News", "chrome_history"),
            (5, "Tickets", "chrome_history"),
        ):
            title = "Your note" if source == "manual_entry" else body
            previews.append(EventOverviewPreview(0, str(stamp), stamp, source, title, body))
            await memory.l1.store(
                replace(
                    _event(str(stamp), content=body, timestamp=stamp),
                    user_id=CANONICAL_LOCAL_USER,
                    source=source,
                    metadata_json={"activity_snapshot": {"title": title, "summary": body}},
                )
            )
        history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
        _, actual = await pick_moments(
            history, EventOverview(previews=previews), start=0, cutoff=10, monthly=False
        )
        assert actual.detail.title == "Evening song"
    finally:
        await memory.shutdown()


async def test_passive_reading_excludes_mail_subjects_and_assistant_replies(tmp_path):
    from zoneinfo import ZoneInfo
    from magi.timeline.period_moments import add_comparison

    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        start = 1704103200
        samples = []
        for key, delta, text, source, author in (
            ("first", 0, "River walk", "chrome_history", "user"),
            ("last", 86400, "River walk", "chrome_history", "user"),
            ("mail", 86401, "Sensitive subject - owner@example.org", "chrome_history", "user"),
            ("reply", 86402, "Call me Seven", "chat", "assistant"),
            ("song", 86403, "Late song", "netease_music", "user"),
            ("chat", 86404, "What did I listen to?", "chat", "user"),
        ):
            stamp = start + delta
            await memory.l1.store(
                replace(
                    _event(key, timestamp=stamp, author_type=author, content=text),
                    user_id=CANONICAL_LOCAL_USER,
                    source=source,
                    metadata_json={"activity_snapshot": {"title": text}},
                )
            )
            samples.append(EventOverviewPreview(0, key, stamp, source, text, text))
        history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
        verified, reading = await pick_moments(
            history,
            EventOverview(previews=samples),
            start=start,
            cutoff=start + 172800,
            monthly=True,
        )
        assert "reply" not in {row.event_id for row in verified.previews}
        assert reading.detail.event_id == "song"
        offer = {
            "reason": "url",
            "evidence": [
                {"event_id": "first", "timestamp": start},
                {"event_id": "last", "timestamp": start + 86400},
            ],
        }
        await add_comparison(
            history, [offer], start=start, end=start + 172800, zone=ZoneInfo("UTC")
        )
        assert [row["event_id"] for row in offer["comparison"][1]["records"]] == ["last"]
        # Active inspection still returns the original conversation and corresponding mailbox page.
        page = await history.around("last", limit=2)
        assert [row["event_id"] for row in page["after"]] == ["mail", "reply"]
    finally:
        await memory.shutdown()
