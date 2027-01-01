"""Exercise the unified path with real source registration and acceptance storage."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk import PluginConnection, SourceCoverage, SourceCoverageScope
from magi_plugin_sdk.deadline import Deadline, current_deadline
from magi_plugin_sdk.source_query import SourceQueryResult, SourceEvidence
from magi.awareness.retrieval.policy import assess_coverage
from magi.memory.fact_guidance import bind_details
from magi.memory.hybrid_retrieval.observations import bind_observations
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
from _shared.personal_retrieval import local_event, local_payload, make_source, setup_service


def review_observations(payload, *values):
    review = {
        "series": [{"subject": "unit", "property": "reading", "readings": [
            {"idx": i, "value": v} for i, v in enumerate(values, 1) if v
        ]}],
        "excluded": [i for i, v in enumerate(values, 1) if v is None],
    }
    reviewed = bind_observations(review, payload.l1_events, content_cap=1000)
    assert reviewed is not None
    payload.l1_events = reviewed.events
    payload.trace["ordered_l1_evidence"] = True
    if reviewed.latest:
        payload.trace["latest_observation"] = reviewed.latest


def source_result(request, *, items=True, snapshot=True):
    now = time.time()
    return SourceQueryResult(items=[SourceEvidence(object_id="m1", version="2", text="Updated travel plan",
        occurred_at=100, thread_id="t1", fields=request.fields)] if items else [],
        coverage=SourceCoverage(scope=request.scope, fields=request.fields, checked_at=now,
            snapshot_as_of=now if snapshot else None, consistency="snapshot" if snapshot else "best_effort",
            completeness="complete"))


@pytest.mark.asyncio
async def test_bounded_pages_recheck_memory_and_never_claim_exhaustive(tmp_path):
    payload = RetrievalPayload(l1_events=[
        {"evidence_class": "external_observation", "event_id": f"event-{index}", "content": f"Historical item {index}", "score": 1 - index / 100}
        for index in range(45)
    ])
    service, _, _ = setup_service(tmp_path, payload)
    refs = []
    for offset in (0, 20, 40):
        recall = (await service.retrieve(RetrievalQuery(query="List historical items", limit=20, page_offset=offset), retrieval_policy="memory_only"))["recall"]
        refs.extend(finding["memory_ref"] for finding in recall["findings"])
        assert recall["pagination"]["next_offset"] == (offset + 20 if offset < 40 else None)
        assert recall["coverage"]["can_claim_total"] is False
        assert service.memory.query.call_args.args[0].limit == 100
    assert len(refs) == len(set(refs)) == 45
    assert service.governance.all_visible.await_count == 3
    assert all(len(call.args[1]) == 45 for call in service.governance.all_visible.await_args_list)
    service.governance.visible.assert_not_awaited()
    service.governance.unchanged.return_value = False
    recall = (await service.retrieve(RetrievalQuery(query="List historical items", page_offset=20)))["recall"]
    assert recall["findings"] == []


@pytest.mark.asyncio
async def test_pending_forget_blocks_local_event_and_neighbor_before_delivery(tmp_path):
    primary = {"evidence_class": "user_self_report", "event_id": "primary", "content": "Original plan", "author_type": "user"}
    neighbor = {"evidence_class": "user_self_report", "event_id": "forgotten", "content": "Private neighbor", "author_type": "user"}
    payload = RetrievalPayload(l1_events=[primary], l1_evidence_bundles=[{
        "hit_event_ids": ["primary"], "answer_events": [neighbor],
    }], resolved_mode="episode_recall")
    service, _, _ = setup_service(tmp_path, payload)
    async def all_visible(boundary, reads):
        return all("forgotten" not in read.event_ids for read in reads)
    service.governance.all_visible.side_effect = all_visible
    recall = (await service.retrieve(RetrievalQuery(query="Read the plan")))["recall"]
    assert recall["findings"] == []
    assert "Private neighbor" not in str(recall)


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{"page_offset": -1}, {"page_offset": 100}, {"limit": 101}, {"read_offset": 1}, {"read_event_id": "a", "page_offset": 1}])
async def test_invalid_continuations_are_rejected_before_query(tmp_path, params):
    service, _, _ = setup_service(tmp_path, RetrievalPayload())
    with pytest.raises(ValueError):
        await service.retrieve(RetrievalQuery(query="test", **params))
    service.memory.query.assert_not_called()


@pytest.mark.asyncio
async def test_stable_historical_mail_uses_memory_without_network(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload([local_event()]))
    source = make_source(registry, connections)
    result = await service.retrieve(RetrievalQuery(query="Find my travel plan", limit=10))
    assert result["recall"]["answerability"] == "unreviewed"
    assert result["recall"]["findings"][0]["statement"] == "A travel plan"
    source.query_source.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("second_time", "grounding", "page_offset"), [
    (100, {"applied": True, "kept_relationships": 0}, 0),
    (None, {"applied": True, "kept_relationships": 0}, 0),
    (200, {"applied": False, "skipped_reason": "bad_response_shape"}, 0),
    (200, {"applied": True, "kept_relationships": 1}, 0),
    (200, {"applied": True, "kept_relationships": 0}, 1),
])
async def test_latest_requires_a_unique_grounded_occurrence_on_this_page(
    tmp_path, second_time, grounding, page_offset,
):
    payload = local_payload([
        {"evidence_class": "external_observation", "event_id": "a", "content": "The studio reading was 18.", "timestamp": 100},
        {"evidence_class": "external_observation", "event_id": "b", "content": "The studio reading was 20.", "timestamp": second_time},
    ], domain_hint="unknown", operation="latest_observation")
    payload.trace["grounding_filter"] = grounding
    service, _, _ = setup_service(tmp_path, payload)
    recall = (await service.retrieve(RetrievalQuery(query="Last studio reading?", page_offset=page_offset)))["recall"]
    assert recall["findings"]
    assert recall["answering_hints"]["latest_observation_scope"] == "unresolved"
    assert recall["answerability"] == "partial"
    assert recall["insufficient_evidence"]


@pytest.mark.asyncio
async def test_latest_rechecks_visibility_before_returning_an_observation(tmp_path):
    payload = local_payload([
        {"evidence_class": "external_observation", "event_id": "forgotten", "content": "The latest private reading was 20.", "timestamp": 300},
    ], domain_hint="unknown", operation="latest_observation")
    payload.trace["grounding_filter"] = {"applied": True, "kept_relationships": 0}
    service, _, _ = setup_service(tmp_path, payload)
    service.governance.all_visible.return_value = False
    recall = (await service.retrieve(RetrievalQuery(query="Last private reading?")))["recall"]
    assert recall["findings"] == []
    assert recall["insufficient_evidence"]
    assert "private reading was" not in str(recall)


@pytest.mark.asyncio
async def test_verified_source_response_alone_cannot_resolve_the_latest_retained_observation(tmp_path):
    payload = local_payload([local_event()], operation="latest_observation")
    payload.trace["grounding_filter"] = {"applied": True, "kept_relationships": 0}
    service, registry, connections = setup_service(tmp_path, payload)
    make_source(registry, connections, query=AsyncMock(side_effect=source_result))
    recall = (await service.retrieve(RetrievalQuery(query="Latest recorded value?"), retrieval_policy="verify_source"))["recall"]
    assert recall["source_checks"][0]["satisfied"]
    assert recall["answering_hints"]["latest_observation_scope"] == "unresolved"
    assert recall["insufficient_evidence"]


@pytest.mark.asyncio
async def test_current_reply_targets_thread_and_deduplicates_stored_message(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload([local_event()], freshness="current", required_fields=["thread"]))
    source = make_source(registry, connections, query=AsyncMock(side_effect=source_result))
    result = await service.retrieve(RetrievalQuery(query="Any reply now?", limit=10))
    request = source.query_source.call_args.args[0]
    assert request.operation == "thread" and request.scope.object_ids == ["t1"]
    assert result["recall"]["freshness"]["satisfied"]
    assert len(result["recall"]["findings"]) == 1
    assert result["recall"]["findings"][0]["origin"] == "source"


@pytest.mark.asyncio
async def test_verified_source_stays_on_first_page_ahead_of_retained_evidence(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload(
        [local_event("private", text="Old private plan"), local_event()], freshness="current",
    ))
    make_source(registry, connections, query=AsyncMock(side_effect=source_result))
    recall = (await service.retrieve(RetrievalQuery(query="Current plan", limit=1)))["recall"]
    assert recall["findings"][0]["origin"] == "source"
    assert recall["pagination"]["next_offset"] == 1


@pytest.mark.asyncio
async def test_explicit_provider_cannot_return_other_account_or_unproven_derived_fact(tmp_path):
    payload = local_payload([local_event("work"), local_event("private", text="Private QQ secret")])
    payload.l2_assertions = [{"statement": "Secret derived fact", "natural_summary": "Secret derived fact"}]
    service, registry, connections = setup_service(tmp_path, payload)
    gmail = make_source(registry, connections)
    qq = make_source(registry, connections, name="private", provider="qq")
    result = await service.retrieve(RetrievalQuery(query="travel", limit=10), source_scope={"provider": "gmail"})
    assert "Private QQ" not in str(result["recall"])
    assert "Secret derived" not in str(result["recall"])
    qq.query_source.assert_not_called()
    gmail.query_source.assert_not_called()


@pytest.mark.asyncio
async def test_unavailable_source_cannot_prove_current_absence(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload(freshness="current", operation="existence"))
    make_source(registry, connections, query=AsyncMock(side_effect=TimeoutError()))
    recall = (await service.retrieve(RetrievalQuery(query="Any new replies?")))["recall"]
    assert recall["insufficient_evidence"]
    assert recall["answering_hints"]["must_not_claim_absence"]
    assert recall["source_checks"][0]["reason"] == "source_timeout"


@pytest.mark.asyncio
async def test_memory_only_and_unspecified_domain_do_not_fan_out(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload(freshness="current"))
    source = make_source(registry, connections)
    await service.retrieve(RetrievalQuery(query="Any updates?"), retrieval_policy="memory_only")
    source.query_source.assert_not_called()
    service.memory.query.return_value = RetrievalPayload()
    await service.retrieve(RetrievalQuery(query="What was that?"))
    source.query_source.assert_not_called()


@pytest.mark.asyncio
async def test_forgetting_and_revocation_during_read_suppress_results(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload())
    source = make_source(registry, connections)
    async def revoke(request):
        connections["work"] = connections["work"].model_copy(update={"enabled": False})
        return source_result(request)
    source.query_source.side_effect = revoke
    recall = (await service.retrieve(RetrievalQuery(query="travel")))["recall"]
    assert recall["findings"] == [] and recall["insufficient_evidence"]
    connections["work"] = source.connection
    source.query_source.side_effect = source_result
    service.governance.visible.return_value = False
    recall = (await service.retrieve(RetrievalQuery(query="travel")))["recall"]
    assert recall["findings"] == [] and recall["insufficient_evidence"]
    service.governance.unchanged.return_value = False
    recall = (await service.retrieve(RetrievalQuery(query="travel")))["recall"]
    assert recall["findings"] == []


def test_freshness_is_distinct_from_occurrence_age_and_scope():
    scope = SourceCoverageScope(start=100, end=200)
    coverage = SourceCoverage(scope=scope, checked_at=250, completeness="complete")
    assert assess_coverage(coverage, scope, ["content"], now=10000, current=False)["satisfied"]
    assert not assess_coverage(coverage, scope, ["content"], now=10000, current=True)["satisfied"]
    assert not assess_coverage(coverage, SourceCoverageScope(), ["content"], now=300, current=False)["satisfied"]


@pytest.mark.asyncio
@pytest.mark.parametrize("snapshot", [False, True])
async def test_count_requires_complete_snapshot_and_counts_objects_only(tmp_path, snapshot):
    service, registry, connections = setup_service(tmp_path, local_payload([local_event()], operation="count"))
    make_source(registry, connections, query=AsyncMock(side_effect=lambda r: source_result(r, snapshot=snapshot)))
    recall = (await service.retrieve(RetrievalQuery(query="How many travel emails?", limit=10)))["recall"]
    assert recall["coverage"]["can_claim_total"] is snapshot
    assert recall["insufficient_evidence"] is (not snapshot)
    assert recall["coverage"]["total_count"] == (1 if snapshot else None)


@pytest.mark.asyncio
async def test_partial_pages_never_prove_count_or_absence(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload(operation="count"))
    async def page(request):
        result = source_result(request)
        return result.model_copy(update={"coverage": result.coverage.model_copy(update={"completeness": "partial"}),
            "next_page_token": str(int(request.page_token or "0") + 1)})
    source = make_source(registry, connections, query=AsyncMock(side_effect=page))
    recall = (await service.retrieve(RetrievalQuery(query="Count mail")))["recall"]
    assert source.query_source.call_count == 3
    assert not recall["coverage"]["can_claim_total"]
    assert recall["answering_hints"]["must_not_claim_absence"]


@pytest.mark.asyncio
async def test_unloaded_connection_can_use_retained_historical_scope(tmp_path):
    event = local_event()
    event["metadata"].update(source_domain="mail", source_provider="gmail")
    service, registry, connections = setup_service(tmp_path, local_payload([event]))
    connections["work"] = PluginConnection(connection_id="work", plugin_id="gmail", display_name="work", enabled=False)
    recall = (await service.retrieve(RetrievalQuery(query="Old travel plan"), source_scope={"provider": "gmail"}))["recall"]
    assert recall["answerability"] == "unreviewed"
    assert len(recall["findings"]) == 1


def test_recall_shape_round_trip_preserves_required_fields():
    from magi.memory.hybrid_retrieval.recall_shape import RecallShape, parse_recall_shape
    shape = RecallShape(domain_hint="mail", required_fields=("thread", "labels"))
    assert parse_recall_shape(shape.to_dict()).required_fields == ("thread", "labels")


@pytest.mark.asyncio
async def test_current_reply_discovers_then_reads_thread_within_source_budget(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload(freshness="current", required_fields=["thread"]))
    source = make_source(registry, connections, query=AsyncMock(side_effect=source_result))
    recall = (await service.retrieve(RetrievalQuery(query="Reply to travel plan?", limit=10)))["recall"]
    requests = [call.args[0] for call in source.query_source.call_args_list]
    assert [r.operation for r in requests] == ["search", "thread"]
    assert "thread" not in requests[0].fields and "thread" in requests[1].fields
    assert recall["answerability"] == "sufficient"
    assert not recall["coverage"]["can_claim_total"]
    assert recall["source_checks"][0]["discovery_complete"]


@pytest.mark.asyncio
async def test_existing_structured_local_count_needs_no_live_source(tmp_path):
    payload = RetrievalPayload(structured_results=[{"domain": "photo", "status": "found", "summary": {"metric_label": "photos", "metric_total": 0},
        "coverage": {"kind": "exhaustive", "can_claim_total": True, "total_count": 0}}],
        trace={"recall_shape": {"domain_hint": "photo", "operation": "count"}})
    service, registry, connections = setup_service(tmp_path, payload)
    source = make_source(registry, connections)
    recall = (await service.retrieve(RetrievalQuery(query="How many photos yesterday?")))["recall"]
    assert recall["status"] == "found" and recall["answerability"] == "sufficient"
    assert recall["coverage"]["total_count"] == 0 and recall["coverage"]["can_claim_total"]
    assert recall["source_checks"] == []
    source.query_source.assert_not_called()


@pytest.mark.asyncio
async def test_source_range_preserves_memory_inclusive_endpoint(tmp_path):
    payload = local_payload(freshness="current")
    payload.trace["resolved_time_range"] = {"start": 100, "end": 100}
    service, registry, connections = setup_service(tmp_path, payload)
    source = make_source(registry, connections, query=AsyncMock(side_effect=source_result))
    recall = (await service.retrieve(RetrievalQuery(query="Mail at this instant")))["recall"]
    scope = source.query_source.call_args.args[0].scope
    assert scope.start == 100 and scope.end > 100
    assert recall["answerability"] == "sufficient" and len(recall["findings"]) == 1


@pytest.mark.parametrize(("fields", "expected"), [
    (["content"], "sufficient"), (["labels"], "partial"), ({"content": True}, "partial"),
])
async def test_each_reviewed_detail_requires_its_own_source_fields(tmp_path, fields, expected):
    events = [local_event("a", "The entrance is South."), local_event("b", "The exit is North.")]
    events[1]["metadata"]["source_content_fields"] = fields
    payload = local_payload(events)
    payload.trace["fact_verification"] = bind_details({
        "complete": True, "usable": False,
        "support": [
            {"idx": i, "slot": i, "value": v, "format": "text", "relation": "direct"}
            for i, v in enumerate(("South", "North"), 1)
        ],
    }, events, content_cap=4000)
    service, _, _ = setup_service(tmp_path, payload)
    request = RetrievalQuery(query="Which entrance and exit were confirmed in the mail?")
    recall = (await service.retrieve(request, retrieval_policy="memory_only"))["recall"]
    assert recall["answerability"] == expected
    assert recall["answering_hints"]["fact_guidance"]["strategy"] == (
        "answer" if expected == "sufficient" else "qualify"
    )


@pytest.mark.asyncio
async def test_only_subject_support_on_the_visible_page_can_answer_a_named_fact(tmp_path):
    rows = [local_event("a", "Nora's coat was blue."), local_event("b", "Mina's coat was red.")]
    payload = local_payload(rows, domain_hint="unknown")
    payload.trace["named_fact_subject_event_ids"] = ["event-a"]
    payload.trace["fact_verification"] = bind_details({
        "complete": True, "usable": False,
        "support": [{"idx": 1, "slot": 1, "value": "blue", "format": "text", "relation": "direct"}],
    }, rows, content_cap=4000)
    service, _, _ = setup_service(tmp_path, payload)
    for offset in (0, 1):
        recall = (await service.retrieve(RetrievalQuery(query="Nora's coat color?", limit=1, page_offset=offset)))["recall"]
        is_nora = recall["findings"][0]["memory_ref"] == "event-a"
        assert recall["insufficient_evidence"] is not is_nora
        assert recall["answerability"] == ("sufficient" if is_nora else "partial")
        if not is_nora:
            assert not recall["answering_hints"]["prefer_direct_findings"]
            assert "red" not in recall["summary"]


@pytest.mark.asyncio
async def test_subject_support_in_another_account_cannot_answer_a_scoped_fact(tmp_path):
    payload = local_payload([
        local_event("work", "Nora's coat was blue."),
        local_event("personal", "Mina's coat was red."),
    ])
    payload.trace["named_fact_subject_event_ids"] = ["event-work"]
    service, registry, connections = setup_service(tmp_path, payload)
    for name in ("work", "personal"):
        make_source(registry, connections, name=name)
    result = await service.retrieve(
        RetrievalQuery(query="Nora's coat color?"),
        source_scope={"account": "personal"},
        retrieval_policy="memory_only",
    )
    recall = result["recall"]
    assert [finding["memory_ref"] for finding in recall["findings"]] == ["event-personal"]
    assert recall["answerability"] == "partial"
    assert recall["answering_hints"]["subject_evidence_unconfirmed"]
    assert "red" not in recall["summary"]


@pytest.mark.asyncio
async def test_governed_fact_can_answer_alongside_a_context_only_original(tmp_path):
    payload = local_payload([local_event("b", "Mina's coat was red.")], domain_hint="unknown")
    payload.trace["named_fact_subject_event_ids"] = []
    payload.l2_assertions = [{
        "assertion_id": "nora-coat", "entity_id": "person:nora", "entity_type": "person",
        "canonical_name": "Nora", "trait_family": "profile", "trait_name": "coat",
        "trait_value": "blue", "natural_summary": "Nora's coat was blue.", "confidence_score": 1.0,
    }]
    service, _, _ = setup_service(tmp_path, payload)
    service.resolve_names = AsyncMock(return_value={"person:nora": "Nora"})
    recall = (await service.retrieve(RetrievalQuery(query="Nora's coat color?")))["recall"]
    assert any(item["kind"] == "assertion" for item in recall["findings"])
    assert recall["answerability"] == "sufficient"
    assert not recall["answering_hints"].get("subject_evidence_unconfirmed")


@pytest.mark.asyncio
async def test_latest_reading_cannot_borrow_subject_support_from_an_older_page_item(tmp_path):
    payload = local_payload([
        {"evidence_class": "external_observation", "event_id": "nora", "content": "Nora's count was 8.", "timestamp": 100},
        {"evidence_class": "external_observation", "event_id": "mina", "content": "Mina's count was 20.", "timestamp": 200},
    ], domain_hint="unknown", operation="latest_observation")
    review_observations(payload, "8", "20")
    payload.trace["named_fact_subject_event_ids"] = ["nora"]
    service, _, _ = setup_service(tmp_path, payload)
    recall = (await service.retrieve(RetrievalQuery(query="Nora's latest count?")))["recall"]
    assert [f["memory_ref"] for f in recall["findings"]] == ["mina", "nora"]
    assert recall["answerability"] == "partial" and recall["insufficient_evidence"]
    assert recall["answering_hints"]["latest_observation_scope"] == "unresolved"
    assert not recall["answering_hints"]["prefer_direct_findings"]
    assert not recall["coverage"]["can_claim_total"]
    assert "20" not in recall["summary"]

    second_page = await service.retrieve(RetrievalQuery(query="Nora's latest count?", limit=1, page_offset=1))
    assert [item["memory_ref"] for item in second_page["recall"]["findings"]] == ["nora"]
    assert second_page["recall"]["answering_hints"]["latest_observation_scope"] == "unresolved"


@pytest.mark.asyncio
async def test_facade_preserves_anchor_overflow_and_does_not_substitute_a_live_answer(tmp_path):
    payload = RetrievalPayload(trace={'answer_anchor_exceeds_window': True})
    service, registry, connections = setup_service(tmp_path, payload)
    lookup = AsyncMock()
    make_source(registry, connections, query=lookup)
    result = await service.retrieve(RetrievalQuery(query='Which trip?', user_id='u'))
    recall = result['recall']
    assert recall['coverage']['reason'] == 'answer_anchor_exceeds_window'
    assert recall['insufficient_evidence'] and not recall['findings']
    assert recall['answering_hints']['must_not_claim_absence']
    lookup.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("local,action,allowed", [
    (True, "local_only", True), (False, "local_only", False), (True, "drop", False),
])
async def test_live_read_checks_complete_source_before_returning_evidence(tmp_path, monkeypatch, local, action, allowed):
    from magi.config.memory_models import PrivacyFilterSettings
    cfg = PrivacyFilterSettings(default_action=action)
    monkeypatch.setattr("magi.memory.privacy_filter.resolve_privacy_filter_settings", lambda settings=None: settings or cfg)
    service, registry, connections = setup_service(tmp_path, local_payload())

    async def read(request):
        result = source_result(request)
        item = result.items[0].model_copy(update={"url": "https://secure.chase.com", "text": "Bank marker"})
        return result.model_copy(update={"items": [item]})

    make_source(registry, connections, query=read)
    result = await service.retrieve(RetrievalQuery(query="Find my travel plan", is_local_llm=local))
    assert ("Bank marker" in str(result["recall"])) is allowed


@pytest.mark.asyncio
async def test_retained_evidence_discloses_historical_gap_after_later_success(tmp_path):
    from magi_plugin_sdk import SourceChangeBatch

    service, registry, connections = setup_service(tmp_path, local_payload([local_event()]))
    make_source(registry, connections)
    owner = connections["work"]
    for start, end, quality in [(50, 120, "partial"), (120, 200, "complete")]:
        point = await service.store.checkpoint(owner, "mail", "mail")
        batch = await service.store.stage_batch(owner, point, SourceChangeBatch(
            coverage=SourceCoverage(checked_at=200, scope=SourceCoverageScope(start=start, end=end), completeness=quality),
        ))
        await service.store.accept_batch(owner, batch)
    data = await service.retrieve(RetrievalQuery(query="travel"), retrieval_policy="memory_only")
    coverage = data["recall"]["coverage"]
    assert coverage["retained_sources"][0]["first_gap"] == {"start": 50, "end": 120}
    assert not coverage["can_claim_total"]
    assert data["recall"]["answering_hints"]["must_not_claim_absence"]


@pytest.mark.asyncio
@pytest.mark.parametrize("has_store", [True, False])
async def test_memory_recall_without_coverage_keeps_evidence_but_cannot_assert_total(tmp_path, has_store):
    service, registry, connections = setup_service(tmp_path, local_payload([local_event()]))
    make_source(registry, connections)
    if not has_store:
        service.store = None

    data = await service.retrieve(RetrievalQuery(query="travel"), retrieval_policy="memory_only")
    recall = data["recall"]
    assert recall["findings"]
    assert recall["coverage"]["retained_sources"] == [
        {"connection_id": "work", "source_id": "mail", "latest": "unknown", "gap_count": 0},
    ]
    assert not recall["coverage"]["can_claim_total"]
    assert recall["answering_hints"]["must_not_claim_absence"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,reason", [("partial", "scan_budget"), ("failed", "archive_read_failed"),
                                            ("stale", "restart_search"), ("skipped", "active_term_match")])
async def test_incomplete_archive_reaches_answer_and_never_proves_absence(tmp_path, status, reason):
    payload = local_payload()
    report = {"status": status, "reason": reason, "scanned_files": 8, "next_cursor": "next-page"}
    payload.trace["archive_coverage"] = report
    service, _, _ = setup_service(tmp_path, payload)
    recall = (await service.retrieve(RetrievalQuery(query="travel"), retrieval_policy="memory_only"))["recall"]
    assert recall["coverage"]["archive_coverage"] == {k: v for k, v in report.items() if k != "next_cursor"}
    assert "next-page" not in str(recall)
    assert recall["coverage"]["reason"] == reason
    assert recall["status"] == "ambiguous" and recall["answerability"] == "insufficient"
    assert recall["answering_hints"]["must_not_claim_absence"] and not recall["coverage"]["can_claim_total"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cursor,other,policy", [
    ("invalid", {}, "auto"), (32, {}, "auto"), ("x" * 32, {"read_event_id": "known"}, "memory_only"),
    ("x" * 32, {}, "verify_source"),
])
async def test_archive_continuation_rejects_invalid_requests_before_io(tmp_path, cursor, other, policy):
    service, _, _ = setup_service(tmp_path, local_payload())
    with pytest.raises(ValueError):
        await service.retrieve(RetrievalQuery(query="travel", archive_cursor=cursor, **other), retrieval_policy=policy)
    service.memory.query.assert_not_awaited()


@pytest.mark.asyncio
async def test_timeout_is_not_a_completed_empty_search(tmp_path):
    service, _, _ = setup_service(tmp_path, local_payload())
    service.memory.query.side_effect = TimeoutError()
    recall = (await service.retrieve(RetrievalQuery(query="travel"), retrieval_policy="memory_only"))["recall"]
    assert recall["coverage"]["reason"] == "local_retrieval_timeout"
    assert recall["status"] == "ambiguous" and recall["insufficient_evidence"]
    assert recall["answering_hints"]["must_not_claim_absence"]


@pytest.mark.asyncio
async def test_an_earlier_review_cannot_justify_a_different_original_on_a_later_page(tmp_path):
    payload = local_payload([
        {"evidence_class": "user_self_report", "event_id": "a", "content": "我的合同放在抽屉。", "timestamp": 300},
        {"evidence_class": "user_self_report", "event_id": "b", "content": "相机放在书房。", "timestamp": 200},
    ], domain_hint="unknown")
    payload.trace["fact_verification"] = bind_details({
        "complete": True, "usable": False,
        "support": [{"idx": 2, "slot": 1, "value": "书房", "format": "text", "relation": "direct"}],
    }, payload.l1_events, content_cap=4000)
    service, _, _ = setup_service(tmp_path, payload)
    for offset in [0, 1]:
        request = RetrievalQuery(query="我的相机放在哪里？", limit=1, page_offset=offset)
        recall = (await service.retrieve(request, retrieval_policy="memory_only"))["recall"]
        assert recall["answerability"] == ("sufficient" if offset == 0 else "partial")
        assert ("书房" in recall["findings"][0]["statement"]) == (offset == 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(("timestamp", "metadata", "expected"), [
    (100, {}, "partial"), (None, {}, "partial"), (0, {}, "partial"), (float("inf"), {}, "partial"),
    (200, {"time_basis": "file_mtime"}, "partial"), (200, {"time_confidence": "unknown"}, "partial"),
    (200, {"activity_snapshot": {"provenance": {"capture_time_source": "modified"}}}, "partial"),
    (200, {}, "sufficient"),
])
async def test_recorded_update_uses_comparable_event_time_not_import_time(tmp_path, timestamp, metadata, expected):
    payload = local_payload([
        {"evidence_class": "external_observation", "event_id": "late-import", "content": "取件柜密码是 8245。", "timestamp": 100, "created_at": 999},
        {"evidence_class": "external_observation", "event_id": "new", "content": "取件柜密码改为 6302。", "timestamp": timestamp, "metadata": metadata},
    ], domain_hint="unknown", operation="latest_observation")
    review_observations(payload, "8245", "6302")
    service, _, _ = setup_service(tmp_path, payload)
    recall = (await service.retrieve(RetrievalQuery(query="取件柜密码现在改成多少了？")))["recall"]
    assert recall["answerability"] == expected
    if expected == "sufficient":
        assert "6302" in recall["findings"][0]["statement"]
    assert "8245" not in recall["summary"] and "6302" not in recall["summary"]
    assert recall["answering_hints"]["must_not_claim_current_state"]


@pytest.mark.asyncio
@pytest.mark.parametrize("texts", [
    ["工作室电表读数是 35。", "家里的电表读数是 71。"],
    ["电表型号是 35，功率是 100。"],
    ["电表读数可能是 72。"],
])
async def test_unreviewed_readings_cannot_establish_recency(tmp_path, texts):
    payload = local_payload([{"evidence_class": "external_observation", "event_id": str(i), "content": text, "timestamp": 200 + i}
                             for i, text in enumerate(texts)], domain_hint="unknown", operation="latest_observation")
    payload.trace["grounding_filter"] = {"applied": True, "kept_events": len(texts)}
    service, _, _ = setup_service(tmp_path, payload)
    recall = (await service.retrieve(RetrievalQuery(query="电表最新读数是多少？")))["recall"]
    assert recall["answerability"] == "partial"
    assert recall["answering_hints"]["latest_observation_scope"] == "unresolved"


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "candidate"), [
    ("我的相机放在哪里？", "我的相机现在已经损坏。"),
    ("我的相机放在哪里？", "我的相机拍到了放在柜子上的合同。"),
    ("我的相机放在哪里？", "我的相机不在抽屉里。"),
    ("我的相机放在哪里？", "我的相机没有放在抽屉。"),
    ("《芦苇与白雁》是谁唱的？", "我昨天在路上听的《芦苇与白雁》很动人。"),
    ("《芦苇与白雁》是谁唱的？", "我听《芦苇与白雁》的时候，店里还在放橘洲的《晚风》。"),
    ('Who sang "Northern Lights"?', 'I drove by the river while listening to "Northern Lights".'),
    ("我那次住在哪家酒店？", "我取消了西城酒店的预订。"),
])
async def test_related_words_do_not_establish_requested_relation(tmp_path, query, candidate):
    payload = local_payload([{"evidence_class": "external_observation", "event_id": "noise", "content": candidate, "timestamp": 100}], domain_hint="unknown")
    payload.trace["grounding_filter"] = {"applied": True, "kept_events": 1}
    service, _, _ = setup_service(tmp_path, payload)
    recall = (await service.retrieve(RetrievalQuery(query=query), retrieval_policy="memory_only"))["recall"]
    assert recall["insufficient_evidence"] and recall["answerability"] == "unreviewed"
    assert not recall["answering_hints"].get("prefer_direct_findings")


@pytest.mark.asyncio
@pytest.mark.parametrize("noise", [
    "A栋电表照片模糊，燃气表读数是 789。", "A栋电表已停用，取件码是 7284。", "A栋电表读数是 520，但这个数字有误。",
])
async def test_only_comparable_readings_from_review_reach_the_answer(tmp_path, noise):
    payload = local_payload([
        {"evidence_class": "external_observation", "event_id": "a", "content": "A栋电表读数是 412。", "timestamp": 100},
        {"evidence_class": "external_observation", "event_id": "b", "content": noise, "timestamp": 200},
    ], domain_hint="unknown", operation="latest_observation")
    review_observations(payload, "412", None)
    service, _, _ = setup_service(tmp_path, payload)
    recall = (await service.retrieve(RetrievalQuery(query="上次记录的A栋电表读数是多少？")))["recall"]
    assert recall["findings"][0]["memory_ref"] == "a"
    assert recall["answerability"] == "sufficient"
    assert recall["answering_hints"]["must_not_claim_current_state"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("source", "fields", "expected"), [
    ("field_notes", ["content"], "sufficient"),
    ("calendar", ["content"], "partial"),
    ("field_notes", ["labels"], "partial"),
])
async def test_followup_domain_guess_does_not_determine_the_originals_authority(tmp_path, source, fields, expected):
    payload = local_payload([
        {"evidence_class": "external_observation", "event_id": "field", "content": "Recorded list length is 120.", "source": source, "timestamp": 100},
    ], domain_hint="calendar", operation="latest_observation", required_fields=fields)
    review_observations(payload, "120")
    service, _, _ = setup_service(tmp_path, payload)
    recall = (await service.retrieve(RetrievalQuery(query="What was the last recorded list length?")))["recall"]
    assert recall["answerability"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", [
    {"account": "work"}, {"provider": "gmail"}, {"domain": "mail"},
    {"account": "work", "object_id": "m1"}, {"account": "work", "thread_id": "t1"},
])
async def test_exact_scope_precedes_grounding_and_does_not_enter_request_data(tmp_path, scope):
    import json
    from dataclasses import asdict

    from magi.memory.hybrid_retrieval.grounding_filter import GroundingFilter
    from magi.memory.hybrid_retrieval.retained_scope import current_retained_scope

    inside = local_event("work", "The laptop was black.")
    outside = local_event("private", "Hidden red laptop.")
    if "object_id" in scope or "thread_id" in scope:
        outside["metadata"].update(source_connection_id="work", source_object_id="m2", thread_id="t2")
    if "domain" in scope:
        outside["metadata"].update(source_domain="calendar")
    payload = local_payload([outside, inside])
    payload.l2_relationships.append({"source_event_ids": ["event-private"], "natural_summary": "Hidden detail."})
    service, registry, connections = setup_service(tmp_path, payload)
    make_source(registry, connections)
    make_source(registry, connections, name="private", provider="qq")
    bridge = SimpleNamespace(
        llm=SimpleNamespace(base_url="https://provider.invalid/v1"),
        chat=AsyncMock(return_value=json.dumps({
            "complete": True, "usable": False,
            "support": [{"slot": 1, "idx": 1, "format": "text", "value": "black", "relation": "direct"}],
        })),
    )

    async def query(request):
        assert "work" not in json.dumps(asdict(request))
        assert current_retained_scope() is not None
        return await GroundingFilter(llm_bridge=bridge, min_candidates=16).apply(payload, request)

    service.memory.query = query
    result = await service.retrieve(
        RetrievalQuery(query="What color was my laptop?"), source_scope=scope, retrieval_policy="memory_only",
    )
    assert current_retained_scope() is None
    prompt = json.loads(bridge.chat.await_args.kwargs["messages"][0]["content"])
    assert [item["content"] for item in prompt["candidates"]] == [inside["content"]]
    assert "event-private" not in str(result) and "Hidden" not in str(result)
    assert [row["memory_ref"] for row in result["recall"]["findings"]] == ["event-work"]


@pytest.mark.asyncio
async def test_concurrent_account_filters_do_not_leak_or_change_unrestricted_queries(tmp_path):
    import asyncio

    from magi.memory.hybrid_retrieval.retained_scope import current_retained_scope
    from magi.memory.recall_events import recall_event_filter

    accounts = ("work", "private")
    rows = [dict(local_event(account), l1_retrieval_scope="fact_authoritative") for account in accounts]
    service, registry, connections = setup_service(tmp_path, local_payload(rows))
    for account in accounts:
        make_source(registry, connections, name=account)

    async def query(request):
        await asyncio.sleep(0)
        scope = current_retained_scope()
        if request.query == "unrestricted":
            assert scope is None
        else:
            assert scope is not None
            check = recall_event_filter(request, ["fact_authoritative"])
            assert [row["event_id"] for row in rows if check(row)] == [f"event-{request.query}"]
        return local_payload(rows)

    service.memory.query = query
    results = await asyncio.gather(*(
        service.retrieve(RetrievalQuery(query=name), source_scope=scope, retrieval_policy="memory_only")
        for name, scope in [("work", {"account": "work"}), ("private", {"account": "private"}), ("unrestricted", {})]
    ))
    refs = [{item["memory_ref"] for item in result["recall"]["findings"]} for result in results]
    assert refs == [{"event-work"}, {"event-private"}, {"event-work", "event-private"}]
    assert current_retained_scope() is None


@pytest.mark.asyncio
async def test_unresolved_scope_never_falls_back_to_unrestricted_model_review(tmp_path):
    from magi.memory.hybrid_retrieval.grounding_filter import GroundingFilter

    payload = local_payload([local_event("private", "Restricted detail")])
    service, registry, connections = setup_service(tmp_path, payload)
    make_source(registry, connections, name="private")
    bridge = SimpleNamespace(chat=AsyncMock())

    async def query(request):
        return await GroundingFilter(llm_bridge=bridge).apply(payload, request)

    service.memory.query = query
    result = await service.retrieve(
        RetrievalQuery(query="What did I order?"), source_scope={"account": "unknown"}, retrieval_policy="memory_only",
    )
    bridge.chat.assert_not_awaited()
    assert not result["recall"]["findings"]
    assert "Restricted detail" not in str(result)


@pytest.mark.asyncio
async def test_scoped_service_ranks_only_the_authorized_original(tmp_path, monkeypatch):
    from _shared.memory_schema import apply_memory_shared_schema
    from magi.memory.hybrid_retrieval.cross_encoder import CrossEncoderReranker
    from magi.memory.hybrid_retrieval.models import RetrievalConfig
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from magi.memory.l2.store import L2CognitionStore

    rows = {row["event_id"]: row for row in [local_event("private"), local_event("work")]}
    service, registry, connections = setup_service(tmp_path, local_payload())
    make_source(registry, connections)
    make_source(registry, connections, name="private")
    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    l2 = L2CognitionStore(db_path=path)
    await l2.initialize()
    ranked = []

    async def fetch(ids, **kwargs):
        return [dict(rows[key]) for key in ids]

    async def rank(self, **kwargs):
        ranked.append([row["event_id"] for row in kwargs["results"]])
        return kwargs["results"]

    monkeypatch.setattr(CrossEncoderReranker, "rerank", rank)
    store = SimpleNamespace(
        fetch_events=fetch,
        bm25_search=AsyncMock(return_value=[("event-private", 5.0), ("event-work", 1.0)]),
        vector_search=AsyncMock(return_value=[]), query_events=AsyncMock(return_value=list(rows.values())),
    )
    memory = SimpleNamespace(l0=None, l1=store, l2=l2, l2_entity_catalog=None, l3=None, l4=None)
    config = RetrievalConfig(
        intent_decider_llm_enabled=False, query_expansion_enabled=False, cross_encoder_enabled=True,
        cross_encoder_model_id="test",
    )
    service.memory = HybridRetrievalService(memory, config=config)
    result = await service.retrieve(
        RetrievalQuery(query="travel"), source_scope={"account": "work"}, retrieval_policy="memory_only",
    )
    assert ranked and all(ids == ["event-work"] for ids in ranked)
    assert [item["memory_ref"] for item in result["recall"]["findings"]] == ["event-work"]


@pytest.mark.asyncio
async def test_structured_recall_rechecks_unlisted_rows_and_coverage_after_scope_selection(tmp_path, monkeypatch):
    from magi.memory.hybrid_retrieval.recall_shape import FacetFilter, RecallShape
    from magi.memory.structured_recall import expand_structured_recall
    from magi.memory.tool_context_historical import compact_historical_recall

    service, _, connections = setup_service(tmp_path, RetrievalPayload())
    # No source registration: the retained records carry the historical owner.
    rows = []
    for account in ("work", "private"):
        connections[account] = PluginConnection(
            connection_id=account, plugin_id="reader", display_name=account, enabled=True,
        )
        for number in range(102):
            rows.append({
                "evidence_class": "external_observation", "event_id": f"{account}-{number}", "content": f"Page {number}", "timestamp": number,
                "source": "reader", "l1_retrieval_scope": "fact_authoritative", "user_id": "u1",
                "metadata_json": {
                    "source_domain": "timeline", "source_provider": "", "source_connection_id": account,
                    "source_plugin_id": "reader",
                    "source_id": "history", "source_object_id": str(number), "source_object_version": "v1",
                    "source_facets": [
                        {"name": "browser.domain", "text": "example.com"},
                        {"name": "browser.visit_count", "numeric": 2},
                    ],
                },
            })
    store = SimpleNamespace(find_events_by_source_facets=AsyncMock(return_value=rows))
    shape = RecallShape(domain_hint="browser", operation="count", desired_coverage="exhaustive", filter=FacetFilter("domain", "example.com"))

    async def query(request):
        payload = RetrievalPayload(trace={"recall_shape": shape.to_dict()})
        result = await expand_structured_recall(
            l1_store=store, request=request, recall_shape=shape, payload=payload,
        )
        payload.structured_results.append(result)
        return payload

    service.memory.query = query
    lookup = AsyncMock(return_value={
        ("work", "history"): {"latest": "complete", "gap_count": 0, "start": None, "end": None},
    })
    monkeypatch.setattr("magi.awareness.retrieval.service.coverage_reports", lookup)

    async def recall():
        result = await service.retrieve(
            RetrievalQuery(query="Count visits to example.com", user_id="u1"),
            source_scope={"account": "work", "domain": "browser", "provider": "reader"},
            retrieval_policy="memory_only",
        )
        return result["recall"]

    result = await recall()
    assert set(lookup.await_args.args[1]) == {("work", "history")}
    assert result["coverage"]["can_claim_total"] is True
    assert result["structured_results"][0]["summary"]["metric_total"] == 204
    assert len(result["structured_results"][0]["items"]) == 100
    assert "work-101" not in str(result)
    reads = service.governance.all_visible.await_args.args[1]
    assert len(reads) == 102 and reads[-1].event_ids == ("work-101",)
    assert "Total visits: 204" in compact_historical_recall(result, max_items=5, max_text_chars=400)

    lookup.return_value = {}
    result = await recall()
    assert result["coverage"]["can_claim_total"] is False
    assert result["structured_results"][0]["coverage"]["kind"] == "partial"
    assert "metric_total" not in result["structured_results"][0]["summary"]
    assert "Total visits" not in compact_historical_recall(result, max_items=5, max_text_chars=400)

    service.governance.all_visible.return_value = False
    result = await recall()
    assert result["coverage"]["reason"] == "memory_changed"
    assert not result.get("structured_results")

    service.governance.all_visible.return_value = True

    async def withdraw(*args, **kwargs):
        connections.pop("work")
        return {}

    lookup.side_effect = withdraw
    result = await recall()
    assert result["coverage"]["reason"] == "memory_changed"
    assert not result.get("structured_results")


@pytest.mark.asyncio
@pytest.mark.parametrize(("source", "plugin", "domain", "facets"), [
    ("chrome_history", "chrome-history", "browser", [{"name": "browser.domain", "text": "example.com"}]),
    ("edge_history", "edge-history", "browser", [{"name": "browser.visit_count", "numeric": 1}]),
    ("netease_music", "netease-music", "music", [{"name": "music.track", "text": "Ferry"}]),
    ("system_media", "system-media", "music", [{"name": "music.artist", "text": "Anne"}]),
    ("photo_library_apple_photos", "apple-photos", "photo", [{"name": "photo.count", "numeric": 2}]),
    ("calendar", "calendar", "calendar", []),
    ("third_party_2026", "test-import", "browser", [{"name": "browser.domain", "text": "example.com"}]),
])
async def test_scoped_timeline_original_uses_host_identity_before_and_after_planning(
    tmp_path, source, plugin, domain, facets,
):
    from magi.memory.hybrid_retrieval.retained_scope import current_retained_scope

    event = local_event("work", "Ferry at the harbor")
    event.update(source=source, archived=True)
    event["metadata"].update(
        source_domain="timeline", source_id=f"timeline.{source}", source_provider="", source_plugin_id=plugin,
        source_facets=facets,
    )
    service, _, connections = setup_service(tmp_path, None)
    connections["work"] = PluginConnection(connection_id="work", plugin_id=plugin, display_name="Work", enabled=False)

    async def query(request):
        predicate = current_retained_scope()
        assert predicate and predicate.allows(event)
        assert not predicate.allows(dict(event, metadata={**event["metadata"], "source_plugin_id": "other"}))
        return local_payload([event], domain_hint=domain)

    service.memory.query = query
    for scope in ({"account": "work"}, {"domain": domain}, {"provider": plugin},
                  {"account": "work", "domain": domain, "provider": plugin}):
        result = await service.retrieve(
            RetrievalQuery(query="Where was the ferry?"), source_scope=scope, retrieval_policy="memory_only",
        )
        assert [row["memory_ref"] for row in result["recall"]["findings"]] == ["event-work"]


@pytest.mark.asyncio
async def test_scoped_timeline_does_not_guess_source_authority_from_labels_or_short_names(tmp_path):
    from magi_plugin_sdk.source_query import SourceScope

    event = local_event("work", "Chrome music calendar")
    event["source"] = "chrome_history"
    event["metadata"].update(
        source_domain="timeline", source_provider="", source_plugin_id="chrome-history",
        projection={"recall": {"label_en": "Music"}},
        source_facets=[{"name": "browser.domain", "text": "example.com"}],
    )
    service, _, connections = setup_service(tmp_path, local_payload([event], domain_hint="music"))
    connections["work"] = PluginConnection(
        connection_id="work", plugin_id="chrome-history", display_name="Work", enabled=False,
    )
    request = RetrievalQuery(query="Chrome")
    account = await service.retrieve(request, source_scope={"account": "work"}, retrieval_policy="memory_only")
    assert account["recall"]["findings"]
    for scope in (
        {"provider": "chrome"}, {"domain": "music"}, {"account": "other"},
        {"account": "work", "object_id": "another"}, {"account": "work", "thread_id": "another"},
        {"account": "work", "domain": "music", "provider": "chrome-history"},
    ):
        result = await service.retrieve(request, source_scope=scope, retrieval_policy="memory_only")
        assert not result["recall"]["findings"]

    scope = service._retained_scope(SourceScope(domain="browser", provider="chrome-history"), [])
    assert scope.allows(event)
    for changed in (
        {"source_domain": "mail"}, {"source_provider": "different"}, {"source_plugin_id": None},
        {"source_facets": []}, {"source_facets": [{"name": "browser.domain", "text": ""}]},
        {"source_facets": [{"name": "browser.custom", "text": "other"}]},
        {"source_facets": [], "_facet_domains": ["browser"]},
    ):
        assert not scope.allows({**event, "metadata": {**event["metadata"], **changed}})


@pytest.mark.asyncio
async def test_queryable_source_types_do_not_hide_other_retained_owners_in_the_domain(tmp_path):
    from magi.memory.hybrid_retrieval.retained_scope import current_retained_scope

    event = local_event("old")
    event["source"] = "retained_letters"
    event["metadata"].update(source_id="old_letters", source_domain="mail", source_plugin_id="letters")
    service, registry, connections = setup_service(tmp_path, None)
    make_source(registry, connections)
    connections["old"] = PluginConnection(
        connection_id="old", plugin_id="letters", display_name="Old", enabled=False,
    )

    async def query(request):
        assert request.source_filters == ["mail", "retained_letters"]
        assert current_retained_scope().allows(event)
        return local_payload([event])

    service.memory.query = query
    result = await service.retrieve(
        RetrievalQuery(query="Travel", source_filters=["mail", "retained_letters"]),
        source_scope={"domain": "mail"}, retrieval_policy="memory_only",
    )
    assert [row["memory_ref"] for row in result["recall"]["findings"]] == ["event-old"]


@pytest.mark.asyncio
async def test_unrequested_external_source_cannot_be_discovered_or_queried(tmp_path, monkeypatch):
    from magi.config import get_config
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "query_only")
    service, registry, connections = setup_service(tmp_path, local_payload(freshness="current"))
    monkeypatch.setattr(registry, "list_queryable_sources", lambda **kw: pytest.fail("Source discovery"))
    use = UseContext.capture(owner_id="u", sender_ref="u", persona_id=None, purpose="chat", visibility_scope=OWNER_PRIVATE)
    request = RetrievalQuery(user_id="u", query="look up a message")
    with bind_use(use):
        with pytest.raises(PermissionError):
            await service.retrieve(RetrievalQuery(user_id="other", query="details"))
        for extra in [{"source_scope": {"domain": "mail"}}, {"retrieval_policy": "verify_source"}]:
            with pytest.raises(PermissionError):
                await service.retrieve(request, **extra)
        service.memory.query.assert_not_awaited()
        service.governance.capture.assert_not_awaited()
        response = await service.retrieve(request)
        assert response["recall"]["insufficient_evidence"]
        service.memory.query.assert_awaited_once()

@pytest.mark.asyncio
@pytest.mark.parametrize("earlier_cutoff", [False, True])
async def test_local_read_reserves_finalization_within_the_inherited_budget(tmp_path, earlier_cutoff):
    service, _, _ = setup_service(tmp_path, local_payload())
    deadline = Deadline.after(12, source="caller")
    requested = deadline.expires_at - 7 if earlier_cutoff else None
    request = RetrievalQuery(user_id="owner", query="travel", fallback_deadline=requested)
    deadlines = []

    async def query(local_request):
        deadlines.append((current_deadline(), local_request.fallback_deadline))
        return local_payload()

    service.memory.query.side_effect = query
    await deadline.run(lambda: service.retrieve(request, retrieval_policy="memory_only"))
    assert deadlines == [(deadline, requested if earlier_cutoff else deadline.expires_at - 5)]
    assert request.fallback_deadline is requested
    assert current_deadline() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("early_timeouts", [0, 1, 3, 8])
async def test_retained_retries_are_scoped_to_one_governed_lookup(tmp_path, monkeypatch, early_timeouts):
    service, registry, connections = setup_service(tmp_path, local_payload())
    source = make_source(registry, connections)
    service.memory.query.side_effect = [TimeoutError()] * early_timeouts + [local_payload()]
    monkeypatch.setattr("magi.awareness.retrieval.service._EARLY_TIMEOUT_DELAYS", (0, 0, 0))
    use = UseContext.capture(
        owner_id="owner", sender_ref="owner", persona_id=None, purpose="lookup",
        visibility_scope=OWNER_PRIVATE, explicit_lookup=True,
    )
    with bind_use(use):
        data = await service.retrieve(
            RetrievalQuery(user_id="owner", query="travel"), retrieval_policy="memory_only",
        )
    assert service.memory.query.await_count == min(early_timeouts + 1, 4)
    requests = [call.args[0] for call in service.memory.query.await_args_list]
    assert all(request is requests[0] and request.user_id == "owner" for request in requests)
    assert all(request.fallback_deadline == requests[0].fallback_deadline for request in requests)
    assert (data["recall"]["coverage"].get("reason") == "local_retrieval_timeout") == (early_timeouts > 3)
    source.query_source.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["withdrawn", "revoked", "cancelled", "late", "permanent"])
async def test_early_timeout_recovery_honors_changes_and_deadline(tmp_path, cause):
    service, _, _ = setup_service(tmp_path, local_payload())
    stop = asyncio.Event()
    allowed = True

    async def authorize():
        return allowed

    async def fail(request):
        nonlocal allowed
        if cause == "withdrawn":
            service.governance.unchanged.return_value = False
        if cause == "revoked":
            allowed = False
        if cause == "cancelled":
            stop.set()
        if cause == "permanent":
            raise PermissionError("Access denied")
        raise TimeoutError

    service.memory.query.side_effect = fail
    use = UseContext.capture(
        owner_id="owner", sender_ref="owner", persona_id=None, purpose="chat",
        visibility_scope=OWNER_PRIVATE, verify_delivery=authorize,
    )
    query = RetrievalQuery(
        user_id="owner", query="travel", fallback_deadline=time.monotonic() if cause == "late" else None,
    )
    with bind_use(use):
        operation = service.retrieve(query, retrieval_policy="memory_only", cancellation=stop)
        if cause in {"withdrawn", "late"}:
            result = await operation
            expected = "memory_changed" if cause == "withdrawn" else "local_retrieval_timeout"
            assert result["recall"]["coverage"]["reason"] == expected
        else:
            exception = {"revoked": RuntimeError, "cancelled": asyncio.CancelledError, "permanent": PermissionError}[cause]
            with pytest.raises(exception):
                await operation
    service.memory.query.assert_awaited_once()

@pytest.mark.asyncio
@pytest.mark.parametrize("has_match", [True, False])
async def test_native_recall_never_discovers_connections_from_semantic_hints(tmp_path, has_match):
    from magi.memory.tool_context_historical import compact_historical_recall

    chat = {"user_id": "u", "evidence_class": "user_self_report", "event_id": "chat-id", "source": "chat", "content": "Travel by train"}
    payload = local_payload([chat] if has_match else [], provider_hint="gmail", account_hint="work")
    service, registry, _ = setup_service(tmp_path, payload)
    registry.list_queryable_sources = lambda **kwargs: pytest.fail("Native lookup must not discover connections")
    use = UseContext.capture(
        owner_id="u", sender_ref="u", persona_id=None, purpose="chat", visibility_scope=OWNER_PRIVATE,
    )
    with bind_use(use):
        data = await service.retrieve(RetrievalQuery(query="travel", user_id="u"))
        with pytest.raises(PermissionError):
            await service.retrieve(RetrievalQuery(query="travel", user_id="u"), source_scope={"provider": "gmail"})
    recall = data["recall"]
    assert len(recall["findings"]) == int(has_match)
    assert recall["access"] == data["debug"]["retrieval_trace"]["access"]
    assert recall["access"]["permitted"] == "native_chat"
    assert recall["access"]["checked"] == ["native_chat"]
    assert recall["access"]["matched"] == {"retained": int(has_match), "live": 0}
    text = compact_historical_recall(recall, max_items=4, max_text_chars=500)
    assert 'search_scope: {"sources": "native_chat"' in text
    assert "permitted" not in text and "matched" not in text
    assert "gmail" not in text and "work" not in text
    assert recall["access"]["permitted"] == "native_chat"
    assert "no_matching_source" not in text


@pytest.mark.asyncio
async def test_source_permissions_and_successful_checks_do_not_imply_a_matching_record(tmp_path):
    service, registry, connections = setup_service(tmp_path, local_payload())
    source = make_source(registry, connections)
    source.query_source.side_effect = lambda request: source_result(request, items=False)
    data = await service.retrieve(RetrievalQuery(query="travel"))
    recall = data["recall"]
    assert recall["access"]["permitted"] == "private_records"
    assert "live" in recall["access"]["checked"]
    assert recall["source_checks"][0]["connection_id"] == "work"
    assert recall["source_checks"][0]["source_id"] == "mail"
    assert recall["access"]["matched"] == {"retained": 0, "live": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["tombstone", "correction", "clear", "unrelated"])
async def test_a_later_dispatch_rechecks_the_original_after_the_tool_returns(tmp_path, runtime_paths_with_schema, change):
    from contextlib import asynccontextmanager

    from magi.core.sqlite import sqlite_connection_async
    from magi.memory.clear_generation import advance_memory_clear_generation
    from magi.memory.source_event_governance import tombstone_source_event_ids
    from magi.memory.source_read_governance import SourceReadGovernance
    from magi.memory.use_context import model_lookup

    @asynccontextmanager
    async def guard():
        yield

    path = runtime_paths_with_schema.memory_db_path
    corrections = AsyncMock(return_value=set())
    governance = SourceReadGovernance(SimpleNamespace(
        memory_db_path=path, memory_operation_guard=guard, memory_operation_epoch=lambda: 0,
        l2=SimpleNamespace(db_path=str(path), active_correction_evidence_event_ids=corrections),
    ))
    event = {**local_event(), "user_id": "owner"}
    service, registry, connections = setup_service(tmp_path, local_payload([event]))
    make_source(registry, connections)
    service.governance = governance
    use = UseContext.capture(owner_id="owner", sender_ref="owner", persona_id=None, purpose="chat",
                             visibility_scope=OWNER_PRIVATE, explicit_lookup=True)
    with bind_use(use):
        async with model_lookup("owner"):
            result = await service.retrieve(
                RetrievalQuery(query="Find my travel plan", user_id="owner"), retrieval_policy="memory_only",
            )
    assert result["recall"]["findings"][0]["memory_ref"] == "event-work"
    await use.recheck()
    async with sqlite_connection_async(path) as db:
        if change == "clear":
            await advance_memory_clear_generation(db, updated_at=200)
        elif change == "correction":
            corrections.return_value = {"event-work"}
        else:
            await tombstone_source_event_ids(db, event_ids=["other" if change == "unrelated" else "event-work"],
                                             reason="user_forget", created_at=200)
        await db.commit()
    if change == "unrelated":
        await use.recheck()
    else:
        with pytest.raises((PermissionError, RuntimeError)):
            await use.recheck()


@pytest.mark.asyncio
@pytest.mark.parametrize("has_items", [True, False])
async def test_live_connection_and_query_permission_remain_required_after_return(tmp_path, has_items):
    service, registry, connections = setup_service(
        tmp_path, local_payload([local_event()], freshness="current", required_fields=["thread"]),
    )
    source = make_source(registry, connections, query=AsyncMock(
        side_effect=lambda request: source_result(request, items=has_items)
    ))
    use = UseContext.capture(owner_id="owner", sender_ref="owner", persona_id=None, purpose="lookup",
                             visibility_scope=OWNER_PRIVATE)
    with bind_use(use):
        result = await service.retrieve(RetrievalQuery(query="Any reply now?", user_id="owner"))
    assert any(item["origin"] == "source" for item in result["recall"]["findings"]) == has_items
    await use.recheck()
    connections.clear()
    with pytest.raises((PermissionError, RuntimeError)):
        await use.recheck()
    source.query_source.assert_awaited_once()


def test_historical_scope_survives_external_source_identity():
    from magi.awareness.retrieval.evidence import event_source_ref, retained_reads

    (read,) = retained_reads([{
        "evidence_semantics": "historical_record", "source_ref": event_source_ref(local_event()),
    }])
    assert read.event_ids == ("event-work",)
    assert read.historical


@pytest.mark.asyncio
async def test_ambiguous_person_preempts_unrelated_live_lookup_and_hides_candidate_values(tmp_path):
    payload = local_payload([local_event(text="hidden tag")], freshness="current")
    payload.trace["ambiguous_person_reference"] = True
    service, registry, connections = setup_service(tmp_path, payload)
    source = make_source(registry, connections, query=AsyncMock(side_effect=source_result))
    result = await service.retrieve(RetrievalQuery(query="Which tag is Chris using now?", user_id="owner"))
    recall = result["recall"]
    assert recall["status"] == "ambiguous"
    assert recall["insufficient_evidence"] and not recall["findings"]
    assert recall["coverage"]["reason"] == "ambiguous_person_reference"
    assert "hidden tag" not in str(recall)
    source.query_source.assert_not_awaited()

@pytest.mark.asyncio
async def test_shared_name_search_keeps_only_introductions_and_no_action_evidence(tmp_path):
    from magi.memory.tool_context_historical import compact_historical_recall

    payload = local_payload([
        {"evidence_class": "user_self_report", "event_id": "intro", "content": "Chris at work is Ada. Her tag is blue.", "score": 0.9},
        {"evidence_class": "user_self_report", "event_id": "other", "content": "A different tag is green.", "score": 1.0},
    ], freshness="current")
    payload.trace.update(ambiguous_person_reference=True, person_introduction_event_ids=["intro"])
    service, registry, connections = setup_service(tmp_path, payload)
    service.projection = SimpleNamespace(build_recall_artifacts=AsyncMock())
    source = make_source(registry, connections, query=AsyncMock(side_effect=source_result))
    result = await service.retrieve(RetrievalQuery(query="Which tag is Chris using now?", user_id="owner"))
    recall = result["recall"]
    assert [row["memory_ref"] for row in recall["findings"]] == ["intro"]
    assert recall["status"] == "ambiguous" and recall["insufficient_evidence"]
    assert "green" not in str(recall)
    assert not recall["asset_refs"] and not recall["entity_refs"]
    page = compact_historical_recall(recall, max_items=5, max_text_chars=512, max_encoded_chars=8000)
    assert "clarify" in page and "identity_uncertain" in page
    assert "Ada" not in page and "blue" not in page
    service.governance.all_visible.assert_awaited_once()
    source.query_source.assert_not_awaited()
    service.projection.build_recall_artifacts.assert_not_awaited()


@pytest.mark.asyncio
async def test_unavailable_person_check_never_authorizes_live_fallback_or_a_negative_claim(tmp_path):
    payload = local_payload([local_event(text="hidden tag")], freshness="current")
    payload.trace["person_check_incomplete"] = True
    service, registry, connections = setup_service(tmp_path, payload)
    source = make_source(registry, connections, query=AsyncMock(side_effect=source_result))
    result = await service.retrieve(RetrievalQuery(query="Which tag is Chris using now?", user_id="owner"))
    recall = result["recall"]
    assert recall["status"] == "incomplete" and not recall["findings"]
    assert recall["coverage"]["reason"] == "person_check_incomplete"
    assert recall["answering_hints"]["must_not_claim_absence"]
    assert "hidden tag" not in str(recall)
    source.query_source.assert_not_awaited()
