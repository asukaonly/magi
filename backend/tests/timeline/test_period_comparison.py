"""Comparison selection uses current readable neighborhoods, not just recency."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from magi.timeline import period_moments


async def test_skip_empty_private_and_unreadable_pairs_before_selecting_a_useful_pair(monkeypatch):
    omitted = AsyncMock(return_value={"private-first", "blocked"})
    monkeypatch.setattr(period_moments, "governance_revision", AsyncMock(return_value=1))
    monkeypatch.setattr(
        period_moments, "OrganizationStore", lambda *_: SimpleNamespace(omitted_previews=omitted)
    )

    def record(key, title, timestamp):
        return dict(
            event_id=key,
            timestamp=timestamp,
            source_type="chrome_history",
            title=title,
            correction_status="uncorrected",
        )

    pages = {}
    items = []
    for name, title in (
        ("none", "Missing"),
        ("portal", "主页 / Site"),
        ("private", "Work"),
        ("bare", "Tickets"),
        ("trip", "Kyoto route"),
    ):
        evidence = []
        for suffix, stamp in (("first", 100), ("last", 86500)):
            key = name + "-" + suffix
            evidence.append(dict(event_id=key, timestamp=stamp))
            pages[key] = (
                None
                if name == "none"
                else dict(
                    anchor=record(key, title, stamp),
                    before=[
                        record("blocked", "Private", stamp - 60),
                        record("reload", title, stamp - 1),
                    ],
                    after=[record(key + "-next", "Kyoto station", stamp + 60)]
                    if name == "trip"
                    else [],
                )
            )
        items.append(dict(reason="url", evidence=evidence))

    history = SimpleNamespace(
        user_id="owner",
        memory=SimpleNamespace(l2=SimpleNamespace(db_path="")),
        around=AsyncMock(side_effect=lambda key, limit, accept: pages[key]),
    )
    await period_moments.add_comparison(history, items, start=0, end=172800, zone=ZoneInfo("UTC"))
    assert all("comparison" not in item for item in items[:-1])
    assert [[row["title"] for row in window["records"]] for window in items[-1]["comparison"]] == [
        ["Kyoto route", "Kyoto station"],
        ["Kyoto route", "Kyoto station"],
    ]
