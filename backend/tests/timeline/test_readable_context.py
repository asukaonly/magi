from unittest.mock import patch

import pytest

from magi.timeline.cluster_builder import TimelineClusterBuilder
from _shared.timeline import add_timeline_event, build_timeline_service
from magi.timeline.presentation_text import authored_excerpt, readable_label


@pytest.mark.parametrize("label", ["entity:52b5f111f", "site:x.com, user", "codex agent history"])
def test_internal_labels_are_not_display_titles(label):
    assert not readable_label(label)


def test_authored_examples_are_preserved():
    assert authored_excerpt("Explain <environment_context> please") == "Explain <environment_context> please"
    text = "```xml\n<environment_context>\nexample\n</environment_context>\n```"
    assert authored_excerpt(text) == text


async def test_complete_membership_and_visible_pinned_prompts(context_memory):
    await add_timeline_event(
        context_memory, "a", source="codex_agent_history", content="Codex conversed <environment_context>",
        pinned_payload="## User turn 1\n\n<environment_context>\nsetup\n</environment_context>\n\n## User turn 2\n\nFix the parser.",
    )
    await add_timeline_event(context_memory, "hidden", owner="other", source="codex_agent_history")
    await add_timeline_event(
        context_memory, "b", source="chrome_history", content="Chrome Browsing Page",
        title="Chrome Browsing · Page", provenance={"merged_visit_count": 2},
        content_blocks=[{"kind": "text", "value": "https://example.com/page"}],
        domain_payload={
            "source_connection_id": "main",
            "projection": {"recall": {"relation": "reading", "kind": "url", "key": "same", "scope": "work"}},
        },
    )
    l1 = context_memory.l1
    service = build_timeline_service(context_memory)
    with patch.object(l1, "get_pinned_payloads", wraps=l1.get_pinned_payloads) as pinned:
        bundle = await service.get_event_context_bundle(["a", "b", "hidden", "a"])
    pinned.assert_awaited_once_with(["a"])
    detail = await service.get_context_bundle("a")
    assert detail["anchor"]["summary"] == "Fix the parser."
    assert [item["event_id"] for item in bundle["l1_events"]] == ["a", "b"]
    assert bundle["l1_events"][0]["summary"] == "Fix the parser."
    assert bundle["l1_events"][0]["user_prompts"] == ["Fix the parser."]
    assert bundle["l1_events"][1]["title"] == "Page"
    assert bundle["l1_events"][1]["url"] == "https://example.com/page"
    assert bundle["l1_events"][1]["visit_count"] == 2
    assert bundle["l1_events"][1]["page_key"]


def test_transient_cluster_keeps_all_members_beyond_previews():
    events = [{"event_id": str(i), "timestamp": i, "source": "chrome_history",
               "metadata": {"activity_snapshot": {"tags": ["reading"]}}} for i in range(12)]
    cluster = TimelineClusterBuilder().build(events, scale="day")[0]
    assert len(cluster["representative_event_ids"]) == 3
    assert cluster["source_event_ids"] == [str(i) for i in range(12)]
