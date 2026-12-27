"""Observable tool progress must survive handoff without retaining private inputs."""

from __future__ import annotations

import json

from magi.agent.execution.context_fingerprint import stable_hash
from magi.agent.execution.function_calling.types import ToolCallResult
from magi.agent.execution.tool_effects import ToolEffectReplayPolicy
from magi.agent.execution.tool_metadata import ToolCapabilityMetadata, ToolEffectClass
from magi.agent.execution.tool_progress import ToolProgress, tool_attempt_fingerprint


def test_attempt_identity_uses_only_declared_optional_defaults_without_conflating_types():
    schema = {
        "properties": {
            "mode": {"default": "overwrite"}, "path": {"default": "required.txt"},
            "create_dirs": {"default": False}, "extra": True,
        },
        "required": ["path"],
    }
    original = {"content": "private"}
    key = tool_attempt_fingerprint("write", original, schema)
    assert original == {"content": "private"} and "private" not in key
    assert key == tool_attempt_fingerprint("write", dict(original, mode="overwrite", create_dirs=False), schema)
    for change in [
        {"mode": "append"}, {"content": "new"}, {"create_dirs": 0}, {"create_dirs": True},
        {"path": "required.txt"}, {"extra": False}, {"other": None},
    ]:
        assert key != tool_attempt_fingerprint("write", {**original, **change}, schema)
    assert key != tool_attempt_fingerprint("edit", original, schema)


def _read(target, data=None, *, error=None, call_id="new"):
    return stable_hash(target), ToolCallResult(
        tool_call_id=call_id, tool_name="read", success=error is None, data=data, error_code=error,
        effect_metadata=ToolCapabilityMetadata(
            "read", ToolEffectClass.READ_ONLY, ToolEffectReplayPolicy.READ_ONLY, "standard",
        ),
    )


def test_batch_counts_only_new_targets_and_observations_and_restores_the_cycle():
    progress = ToolProgress()
    a = _read("private-a", {"value": "private-answer"}, call_id="1")
    b = _read("private-b", {"value": "private-answer"})
    assert progress.observe([a, a], revision=1).novel == 1
    assert progress.observe([a, b], revision=1).novel == 1
    assert progress.observe([_read("private-a", a[1].data)], revision=1).unchanged == 1
    serialized = json.dumps(progress.to_dict())
    assert "private-" not in serialized
    restored = ToolProgress.from_dict(json.loads(serialized))
    assert restored.observe([b], revision=1).unchanged == 2
    assert restored.observe([a], revision=1).unchanged == 3
    assert restored.observe([b], revision=2).unchanged == 0
    assert progress.observe([b], revision=1).unchanged == 2


def test_changed_page_or_revision_counts_but_a_queued_job_is_distinct_from_an_empty_read():
    progress = ToolProgress()
    for revision in range(5):
        page = _read("current", {"version": revision, "status": "pending"})
        assert progress.observe([page], revision=1).unchanged == 0
        repeat = progress.observe([page], revision=1)
        assert repeat.waiting and repeat.unchanged == 1
    assert not progress.observe([_read("current", {"status": "ready"})], revision=1).waiting
    for cursor in (None, "first", "second"):
        assert progress.observe([_read("list", {"next": cursor})], revision=1).novel == 1
    assert progress.observe([_read("list", {"next": None})], revision=1).unchanged == 1


def test_missing_candidates_advance_but_the_same_blocker_and_changing_error_text_do_not():
    progress = ToolProgress()
    for target in ("one", "two", "three", "four"):
        observed = progress.observe([_read(target, error="NOT_FOUND")], revision=1)
        assert observed.unchanged == 0 and observed.novel == 1
    for offset in range(1, 4):
        item = _read("two", error="NOT_FOUND")
        item[1].error = f"Different request id {offset}"
        assert progress.observe([item], revision=1).unchanged == offset
    assert progress.observe([_read("two", {"exists": True})], revision=1).unchanged == 0


def test_external_change_resets_prior_observations_without_treating_a_write_as_a_read():
    progress = ToolProgress()
    read = _read("target", {})
    progress.observe([read], revision=1)
    assert progress.observe([read], revision=1).unchanged == 1
    write = ToolCallResult(
        "write", "edit", True, effect_metadata=ToolCapabilityMetadata(
            "edit", ToolEffectClass.LOCAL_WRITE, ToolEffectReplayPolicy.RECONCILABLE, "standard",
        ),
    )
    assert progress.observe([(stable_hash("edit"), write)], revision=1).unchanged == 0
    assert progress.observe([read], revision=1).novel == 1

def test_request_tracing_cannot_disguise_a_spin_or_hide_business_evidence():
    progress = ToolProgress()

    def observe(sequence, **changes):
        body = {
            "request_id": f"req-{sequence}", "trace_id": f"trace-{sequence}",
            "tool_call_id": sequence, "latency_ms": sequence * 2, "value": 42, **changes,
        }
        target, result = _read("same", body)
        result.model_text = json.dumps(body)
        batch = progress.observe([(target, result)], revision=1)
        assert body["request_id"] == f"req-{sequence}"
        assert json.loads(result.model_text) == body
        return batch

    assert [observe(i).response for i in range(4)] == ["continue", "continue", "redirect", "finalize"]
    for key in ("version", "updated_at", "cursor", "task_id", "duration_ms"):
        for sequence in (1, 2):
            assert observe(sequence, **{key: sequence}).novel == 1
    for request_id in ("order-42", "order-47"):
        assert observe(3, record={"request_id": request_id}).novel == 1


def test_distinct_text_observations_remain_distinct_even_when_data_is_identical():
    progress = ToolProgress()
    target, result = _read("same", {})
    for text in ("{truncated", "ready", '{"code":"one"}', '{"code":"two"}'):
        result.model_text = text
        assert progress.observe([(target, result)], revision=1).novel == 1

def test_only_live_poll_results_get_periodic_notices_instead_of_a_stall_stop():
    for row in ({"status": "ready", "retryable": True}, {"status": "pending", "terminal": True},
                {"status": "running", "retryable": False}, {"retryable": True}):
        progress = ToolProgress()
        for _ in range(4):
            result = progress.observe([_read("same", row)], revision=1)
        assert result.response == "finalize"
    progress = ToolProgress()
    for _ in range(10):
        result = progress.observe([_read("same", {"status": "pending"})], revision=1)
    assert result.response == "poll"
    restored = ToolProgress.from_dict(progress.to_dict())
    assert restored.observe([_read("same", {"status": "pending"})], revision=1).response == "continue"
    assert restored.observe([_read("same", {"status": "ready"})], revision=1).unchanged == 0


def test_in_flight_read_may_require_a_fresh_companion_check_each_time():
    progress = ToolProgress()
    companion = _read("owner", {"enabled": True})
    pending = _read("operation", {"status": "queued"})
    for _ in range(10):
        batch = progress.observe([companion, pending], revision=1)
    assert batch.response == "poll" and batch.unchanged == 9
    for _ in range(3):
        assert progress.observe([pending, companion], revision=1).response == "continue"
    final = progress.observe([companion, _read("operation", {"status": "ready"})], revision=1)
    assert final.novel == 1 and final.unchanged == 0 and not final.waiting


def test_one_pending_read_cannot_hide_rejected_or_non_replayable_companions():
    unsafe = _read("b", {"code": 4})
    unsafe[1].effect_metadata = ToolCapabilityMetadata(
        "read", ToolEffectClass.READ_ONLY, ToolEffectReplayPolicy.UNKNOWN, "standard",
    )
    for companion in (
        unsafe, _read("b", {"terminal": True}), _read("b", {"retryable": False}),
        _read("b", error="NOT_FOUND"), _read("b", error="TIMEOUT"), _read("b", error="PERMISSION_DENIED"),
    ):
        progress = ToolProgress()
        for _ in range(7):
            batch = progress.observe([_read("a", {"status": "queued"}), companion], revision=1)
        assert batch.response == "finalize"
