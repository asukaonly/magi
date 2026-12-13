"""Object identity and civil-date boundaries are independent of delivery order."""

from datetime import datetime, timedelta

from magi.timeline.experiences.suggestions import object_ref, partition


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


def test_weak_evidence_never_produces_an_object():
    def ref(source, connection="A", **data):
        return object_ref(
            {
                "source": source,
                "correction_status": "uncorrected",
                "metadata_json": {
                    "source_connection_id": connection,
                    "activity_snapshot": {"provenance": data},
                },
            }
        )

    assert ref("git", repository="magi") is None
    assert ref("github_activity", repository="magi", event_kind="commit", number=1) is None
    pr = dict(repository="owner/magi", number=1, event_kind="pull_request")
    assert ref("github_activity", **pr) != ref("github_activity", "B", **pr)
    assert ref("github_activity", **pr) != ref("github_activity", **{**pr, "number": 2})
    assert ref("github_activity", **pr) != ref("github_activity", **{**pr, "event_kind": "issue"})
    assert ref("github_activity", **pr) == ref(
        "github_activity", **{**pr, "event_kind": "pull_request_review"}
    )
    assert ref("netease_music", track_id="1") is None
    assert ref("netease_music", track_id="1", evidence_type="latest_track_update")[0] == "track"
    assert (
        ref("chrome_history", canonical_url="https://example.org/", profile="me", visit_id=1)
        is None
    )
    assert ref("chrome_history", canonical_url="https://example.org/research", visit_id=1) is None
