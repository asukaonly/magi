"""Verify calendar projections against the edition's original local dates."""

from collections import Counter
from datetime import date, datetime
from itertools import groupby
from pathlib import Path

from magi.demo.content import load_edition
from magi.demo.experiences import DemoExperiences
from magi.demo.history import open_history
from magi.demo.timeline import viewport


async def test_local_days_and_explicit_experience_links(tmp_path: Path) -> None:
    edition = load_edition()
    async with open_history(tmp_path, edition.records) as history:
        albums = DemoExperiences(history, edition.experiences)
        await albums.seed()
        links = set()
        previous_end = None
        for day in edition.days:
            result = await viewport(history, edition, day, "day", experience_id=albums.edition_id)
            window = result["viewport"]
            assert result["coverage"] == "complete"
            if previous_end is not None:
                assert window["start"] == previous_end
            previous_end = window["end"]
            if day in ("2025-11-22", "2025-11-26"):
                assert window["end"] - window["start"] == (23 if day.endswith("22") else 25) * 3600
            if day == "2025-11-24":
                assert window["timezone"] == "Asia/Tokyo"
            expected = {
                r["id"]
                for r in edition.records
                if r["at"][:10] == day and r.get("role") != "assistant"
            }
            assert result["summary"]["event_count"] == len(expected)
            assert {key for c in result["clusters"] for key in c["source_event_ids"]} == expected
            if not expected:
                assert result["clusters"] == []
                assert (
                    result["latest_record_at"]
                    == datetime.fromisoformat("2025-12-19T18:38+08:00").timestamp()
                )
            for cluster in result["clusters"]:
                for link in cluster.get("experiences", []):
                    links.add((link["event_id"], link["experience_id"]))
        assert previous_end == datetime.fromisoformat(edition.manifest["as_of"]).timestamp()
        assert {("1124-1652", "atlas"), ("1124-1652", "journey")} <= links
        assert not any(key == "tower" for _, key in links)

        await albums.accept("tower")
        result = await viewport(
            history, edition, "2025-11-24", "day", experience_id=albums.edition_id
        )
        assert {
            link["experience_id"]
            for c in result["clusters"]
            for link in c.get("experiences", [])
            if link["event_id"] == "1124-1035"
        } == {"journey", "tower"}


async def test_period_projections_are_bounded_and_include_real_moments(tmp_path: Path) -> None:
    edition = load_edition()
    counts = Counter(r["at"][:10] for r in edition.records if r.get("role") != "assistant")
    async with open_history(tmp_path, edition.records) as history:
        albums = DemoExperiences(history, edition.experiences)
        await albums.seed()
        for scale, group in (
            ("week", lambda d: date.fromisoformat(d).isocalendar()[:2]),
            ("month", lambda d: d[:7]),
        ):
            for _, days in groupby(edition.days, group):
                selected = list(days)
                start = selected[0]
                result = await viewport(
                    history, edition, start, scale, experience_id=albums.edition_id
                )
                assert result["coverage"] == "complete"
                assert result["summary"]["event_count"] == sum(counts[d] for d in selected)
                review = result["period_review"]
                assert review["active_days"] == sum(counts[d] > 0 for d in selected)
                assert review["summary_status"] == "pending"
                if scale == "week":
                    assert [p["event_count"] for p in review["periods"]] == [
                        counts[d] for d in selected
                    ]
                if scale == "month" and start == "2025-12-01":
                    assert (
                        result["viewport"]["end"]
                        == datetime.fromisoformat(edition.manifest["as_of"]).timestamp()
                    )
                    stories = {
                        s["experience_id"]: s["moments"] for s in review["reading"]["stories"]
                    }
                    assert stories["atlas"][-1]["event_id"] == "1216-2224"
