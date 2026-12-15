"""Object identity and civil-date boundaries are independent of delivery order."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from magi_plugin_sdk.sources import SourceRecall
from magi.awareness.source_clues import recall_metadata
from magi.api.routers.timeline_curation import Start
from magi.memory.l2.experiences.organization import OrganizationStore
from magi.timeline.experiences.suggestions import MAX_SELECTION, _card, object_ref, partition


def _days(*days):
    return [
        {
            "event_id": str(day),
            "timestamp": (datetime(2026, 1, 1, 12) + timedelta(days=day)).timestamp(),
        }
        for day in days
    ]


def test_late_arrival_and_inclusive_day_windows():
    assert len(partition(_days(1, 2, 20, 21))) == 2
    assert len(partition(_days(21, 20, 1, 2, 11))) == 1
    assert [len(group) for group in partition(_days(0, 14, 29, 29))] == [2, 1]
    assert [len(group) for group in partition(_days(0, 14, 28, 42, 56, 70, 84, 90, 91))] == [8, 1]


def test_only_projected_identities_create_scoped_objects():
    def ref(source="new_source", connection="A", *, namespace="item", number=1,
            profile="main", corrected=False, declared=True):
        data = {"repository": "owner/magi", "number": number, "profile": profile}
        hint = SourceRecall(
            object_fields=("repository", "number"), namespace=namespace, scope_field="profile",
        )
        return object_ref({
            "source": source,
            "correction_status": "corrected" if corrected else "uncorrected",
            "metadata_json": {
                "source_connection_id": connection,
                "activity_snapshot": {"provenance": data},
                "projection": {"recall": recall_metadata(hint, data, title=None) if declared else {}},
            },
        })

    assert ref()[0] == "object"
    assert ref() == ref(number="1")
    assert ref() != ref(source="another")
    assert ref() != ref(connection="B")
    assert ref() != ref(profile="personal")
    assert ref() != ref(namespace="issue")
    assert ref() != ref(number=2)
    assert ref(connection="") is None
    assert ref(profile="") is None
    assert ref(number=None) is None
    assert ref(corrected=True) is None
    assert ref(source="github_activity", declared=False) is None


@pytest.mark.asyncio
async def test_anchors_page_only_cross_day_objects_before_window_filter(l2_store_with_schema):
    store = OrganizationStore(l2_store_with_schema.db_path, "owner")
    early, late = (event["timestamp"] for event in _days(0, 1))
    pending = [("before", "revisited", early), ("now", "revisited", late)]
    for i in range(520):
        pending.append((f"new-{i}", f"object-{i}", late + 1))
        if i % 2:
            pending.append((f"same-day-{i}", f"object-{i}", late + 2))
    anchors = await store.anchors(late, late + 3, 0, 64, reset=True, pending=pending)
    assert list(anchors) == ["revisited"]
    assert [row["event_id"] for row in anchors["revisited"]] == ["before", "now"]
    assert not await store.anchors(late + 1, late + 3, 0, 64, reset=True, pending=pending)


@pytest.mark.asyncio
async def test_large_offer_fits_command_and_retains_every_day():
    early, middle, late = (event["timestamp"] for event in _days(0, 1, 2))
    group = [
        {
            "event_id": str(index),
            "timestamp": timestamp,
            "source": "chrome_history",
            "correction_status": "uncorrected",
            "metadata_json": {},
            "content": "Article",
        }
        for index, timestamp in enumerate([early, middle, *[late] * MAX_SELECTION])
    ]
    card = await _card(SimpleNamespace(user_id="owner"), group, [], middle, late)
    assert card is not None
    assert card["event_ids"] == ["1"]
    assert card["outside_count"] == MAX_SELECTION - 1
    card = await _card(SimpleNamespace(user_id="owner"), group, [], None, None)
    assert card is not None
    command = Start(idempotency_key="use-card", event_ids=card["event_ids"])
    assert len(command.event_ids) == MAX_SELECTION
    assert command.event_ids == [item["event_id"] for item in card["evidence"]]
    assert command.event_ids[:2] == ["0", "1"]
    assert command.event_ids[-1] == group[-1]["event_id"]
