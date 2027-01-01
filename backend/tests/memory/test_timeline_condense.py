"""Tests for deterministic timeline condensation."""

from __future__ import annotations

from magi.memory.hybrid_retrieval.timeline_condense import build_timeline_summary


def test_condenses_bundles_into_time_sorted_event_lines():
    bundles = [
        {
            "session_id": "session-b",
            "events": [
                {
                    "event_id": "evt-b1",
                    "session_id": "session-b",
                    "turn_id": "session-b:turn-3",
                    "timestamp": 20.0,
                    "author_type": "user",
                    "content": "I attended the 'Effective Time Management' workshop last Saturday.",
                }
            ],
        },
        {
            "session_id": "session-a",
            "events": [
                {
                    "event_id": "evt-a1",
                    "session_id": "session-a",
                    "turn_id": "session-a:turn-2",
                    "timestamp": 10.0,
                    "author_type": "user",
                    "content": "I participated in the 'Data Analysis using Python' webinar two months ago.",
                }
            ],
        },
    ]

    summary = build_timeline_summary(
        question="Which event did I attend first, the 'Effective Time Management' workshop or the 'Data Analysis using Python' webinar?",
        evidence_bundles=bundles,
    )

    assert [item["supporting_event_ids"] for item in summary] == [["evt-a1"], ["evt-b1"]]
    assert [item["timestamp"] for item in summary] == [10.0, 20.0]


def test_skips_generic_guidance_when_fact_event_exists_in_same_bundle():
    bundles = [
        {
            "session_id": "session-1",
            "events": [
                {
                    "event_id": "evt-1",
                    "session_id": "session-1",
                    "turn_id": "session-1:turn-2",
                    "timestamp": 11.0,
                    "author_type": "assistant",
                    "content": "Here are some tips for comparing your workshop and webinar notes to figure out which came first.",
                },
                {
                    "event_id": "evt-2",
                    "session_id": "session-1",
                    "turn_id": "session-1:turn-3",
                    "timestamp": 12.0,
                    "author_type": "user",
                    "content": "I participated in the 'Data Analysis using Python' webinar two months ago.",
                },
            ],
        }
    ]

    summary = build_timeline_summary(
        question="Which event did I attend first, the 'Data Analysis using Python' webinar?",
        evidence_bundles=bundles,
    )

    assert [item["supporting_event_ids"] for item in summary] == [["evt-2"]]


def test_keeps_quoted_title_and_relative_time_in_long_event_summary():
    bundles = [
        {
            "session_id": "session-1",
            "events": [
                {
                    "event_id": "evt-workshop",
                    "session_id": "session-1",
                    "turn_id": "session-1:turn-11",
                    "timestamp": 21.0,
                    "author_type": "user",
                    "content": (
                        "I've been thinking about my goals and priorities lately, and I realized that I want to focus "
                        "more on learning new skills and expanding my knowledge in different areas. I've been attending "
                        "various workshops and lectures, like the workshop on \"Effective Time Management\" at the local "
                        "community center last Saturday, and I'm finding them really helpful. Do you have any suggestions "
                        "for online resources or courses that could help me learn new skills or expand my knowledge?"
                    ),
                }
            ],
        }
    ]

    summary = build_timeline_summary(
        question="Which event did I attend first, the 'Effective Time Management' workshop or the 'Data Analysis using Python' webinar?",
        evidence_bundles=bundles,
    )

    assert len(summary) == 1
    assert '"Effective Time Management"' in summary[0]["summary"]
    assert "last Saturday" in summary[0]["summary"]


def test_prefers_first_service_anchor_over_generic_new_car_activity():
    bundles = [
        {
            "session_id": "session-service",
            "events": [
                {
                    "event_id": "evt-service",
                    "session_id": "session-service",
                    "turn_id": "session-service:turn-1",
                    "timestamp": 1.0,
                    "author_type": "user",
                    "content": (
                        "I'm thinking of getting my car detailed soon. Do you know any good detailers in the area or have any "
                        "recommendations? By the way, I just got my car serviced for the first time on March 15th, and it was a great experience."
                    ),
                },
                {
                    "event_id": "evt-accessories",
                    "session_id": "session-service",
                    "turn_id": "session-service:turn-9",
                    "timestamp": 9.0,
                    "author_type": "user",
                    "content": (
                        "I've also been redeeming points from my credit card to get rewards. "
                        "I recently redeemed 50,000 points to get a $500 gift card to a car accessories store. "
                        "I used it to purchase a new car cover, floor mats, and a steering wheel cover, which I'm really happy with."
                    ),
                },
                {
                    "event_id": "evt-detailer",
                    "session_id": "session-service",
                    "turn_id": "session-service:turn-11",
                    "timestamp": 11.0,
                    "author_type": "user",
                    "content": (
                        "I'm really happy with my new car accessories, and they've added a nice touch to my car. "
                        "I've been thinking about getting a car wax and detailing done soon, and I was wondering if you could help me find a good detailer in my area."
                    ),
                },
            ],
        },
        {
            "session_id": "session-issue",
            "events": [
                {
                    "event_id": "evt-issue",
                    "session_id": "session-issue",
                    "turn_id": "session-issue:turn-3",
                    "timestamp": 15.0,
                    "author_type": "user",
                    "content": "After the first service, the GPS system stopped working correctly on 3/22.",
                }
            ],
        },
    ]

    summary = build_timeline_summary(
        question="What was the first issue I had with my new car after its first service?",
        evidence_bundles=bundles,
    )

    assert [item["supporting_event_ids"] for item in summary] == [["evt-service"], ["evt-issue"]]

    assert "March 15th" in summary[0]["summary"]
    assert "serviced for the first time" in summary[0]["summary"]
    assert "GPS" in summary[1]["summary"]
    assert "3/22" in summary[1]["summary"]


def test_exact_subjects_and_user_sources_outrank_generic_neighbors():
    bundles = [
        {
            "session_id": "session-train",
            "events": [
                {
                    "event_id": "evt-train-action",
                    "session_id": "session-train",
                    "turn_id": "session-train:turn-1",
                    "timestamp": 30.0,
                    "author_type": "user",
                    "content": "I took a train ride to visit my family in the countryside today.",
                },
                {
                    "event_id": "evt-transport-discussion",
                    "session_id": "session-train",
                    "turn_id": "session-train:turn-5",
                    "timestamp": 50.0,
                    "author_type": "user",
                    "content": (
                        "I have been tracking my travel expenses and modes of transport, "
                        "and I've noticed that I've reduced my carbon emissions by around 20%."
                    ),
                },
            ],
        },
        {
            "session_id": "session-bus",
            "events": [
                {
                    "event_id": "evt-bus-action",
                    "session_id": "session-bus",
                    "turn_id": "session-bus:turn-1",
                    "timestamp": 20.0,
                    "author_type": "user",
                    "content": "I just got back from a bus ride to attend a friend's wedding today!",
                },
                {
                    "event_id": "evt-train-topic",
                    "session_id": "session-bus",
                    "turn_id": "session-bus:turn-6",
                    "timestamp": 27.0,
                    "author_type": "assistant",
                    "content": (
                        "Japan is known for its extensive rail network, and trains are a popular "
                        "mode of transportation for both locals and tourists."
                    ),
                },
            ],
        },
    ]

    summary = build_timeline_summary(
        question="Which mode of transport did I use most recently, a bus or a train?",
        evidence_bundles=bundles,
    )

    selected_ids = [item["supporting_event_ids"][0] for item in summary]
    assert "evt-bus-action" in selected_ids
    assert "evt-train-action" in selected_ids
    assert "evt-transport-discussion" not in selected_ids
    assert "evt-train-topic" not in selected_ids


def test_short_correction_keeps_the_whole_source_and_no_inferred_event_date():
    text = "March 1 was just the invitation. I didn't attend. My rank was 3/12."
    row, = build_timeline_summary(question="When did I attend?", evidence_bundles=[{"events": [
        {"event_id": "one", "content": text, "timestamp": 31, "author_type": "user"},
    ]}])
    assert row["summary"] == text
    assert row["timestamp"] == 31
    assert "event_date" not in row and "temporal_anchor" not in row["reason_codes"]


def test_literal_anchor_uses_original_offsets_and_does_not_conflate_identifiers():
    rows = build_timeline_summary(question='Find "C++" and "E-31"', evidence_bundles=[{"session_id": "s", "events": [
        {"event_id": "first", "content": "I worked in C and E 31 today.", "timestamp": 1, "author_type": "user"},
        {"event_id": "second", "content": "to be or not to be. " * 50 + "Learn C++ here.", "timestamp": 2},
        {"event_id": "third", "content": "E-31\nwas cancelled.", "timestamp": 3},
    ]}])
    assert [row["supporting_event_ids"] for row in rows] == [["second"], ["third"]]
    assert "Learn C++ here." in rows[0]["summary"]
    assert rows[1]["summary"] == "E-31\nwas cancelled."


def test_multi_quote_selection_spends_one_slot_per_original_and_respects_the_cap():
    rows = build_timeline_summary(
        question='Compare "Dew", "Mist" and "Sun".', max_items=2,
        evidence_bundles=[{"events": [
            {"event_id": "a", "content": "Dew and Mist", "timestamp": 3},
            {"event_id": "b", "content": "Mist", "timestamp": 2},
            {"event_id": "c", "content": "Sun", "timestamp": 1},
        ]}],
    )
    assert [row["supporting_event_ids"] for row in rows] == [["c"], ["a"]]


def test_independent_bundles_without_session_ids_do_not_collapse():
    rows = build_timeline_summary(question="tickets", evidence_bundles=[
        {"events": [{"event_id": key, "content": "tickets", "timestamp": ts}]}
        for ts, key in enumerate(("a", "b"), 1)
    ])
    assert [row["supporting_event_ids"] for row in rows] == [["a"], ["b"]]
    assert all(row["session_id"] == "" for row in rows)
