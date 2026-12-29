"""A single structured origin controls background authority and priority."""
from __future__ import annotations

import pytest

from magi_plugin_sdk.run_trigger import RunTrigger

from magi.agent.budget_root import TaskBudgetRoot
from magi.agent.background.contracts import BackgroundTaskSpec
from magi.core.model_priority import LLMRequestPriority


def _spec(kind="user_message", *, requester="u1", priority="foreground", **kwargs):
    return BackgroundTaskSpec(
        user_id="u1",
        session_id="s1",
        origin_turn_id="t1",
        title="x",
        goal="g",
        trigger=RunTrigger(
            trigger_type=kind,
            source_channel=None,
            requester=requester,
            priority=priority,
            correlation=[kwargs["parent_run_id"]] if kwargs.get("parent_run_id") else [],
        ),
        budget_root=TaskBudgetRoot("chat", "t1"),
        **kwargs,
    )


def test_spec_roundtrips_only_structured_origin():
    data = _spec().to_dict()
    assert "trigger_source" not in data and "priority" not in data
    assert BackgroundTaskSpec.from_dict(data).to_dict() == data
    with pytest.raises(ValueError, match="Unexpected"):
        BackgroundTaskSpec.from_dict({**data, "trigger_source": "user"})
    with pytest.raises(ValueError, match="structured"):
        BackgroundTaskSpec.from_dict({**data, "trigger": None})
    data["trigger"].pop("priority")
    with pytest.raises(KeyError, match="priority"):
        BackgroundTaskSpec.from_dict(data)
    with pytest.raises(ValueError, match="requester"):
        _spec(requester=" ")


@pytest.mark.parametrize(
    "kind,priority,preset,interactive,medium",
    [
        ("user_message", "foreground", "background", True, True),
        ("external_inbound", "foreground", "background", True, True),
        ("user_command", "foreground", "skill", True, True),
        ("user_message", "background", "background", False, False),
        ("agent_self", "foreground", "background", False, False),
        ("child_run", "foreground", "child_research", False, True),
        ("child_run", "background", "child_research", False, False),
        ("scheduled", "background", "scheduled", False, False),
        ("batch", "background", "batch", False, False),
    ],
)
def test_priority_uses_verified_trigger_and_never_budget(kind, priority, preset, interactive, medium):
    spec = _spec(
        kind, priority=priority, execution_preset=preset,
        parent_run_id="p" if kind == "child_run" else None,
        parent_run_revision=1 if kind == "child_run" else None,
        allow_memory_lookup=False,
    )
    restored = BackgroundTaskSpec.from_dict(spec.to_dict())
    assert restored.origin_matches
    assert restored.interactive_request is interactive
    assert restored.model_priority is (LLMRequestPriority.MEDIUM if medium else LLMRequestPriority.LOW)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,opts",
    [
        ("user_message", {"requester": "another"}),
        ("user_message", {"execution_preset": "batch"}),
        ("unverified", {}),
        ("scheduled", {"execution_preset": "scheduled", "allow_memory_lookup": False}),
        ("batch", {"execution_preset": "scheduled", "priority": "background"}),
        ("scheduled", {"execution_preset": "scheduled", "priority": "background"}),
        ("child_run", {"execution_preset": "child_research"}),
        ("user_message", {"execution_preset": "child_research"}),
        ("agent_self", {"execution_preset": "skill"}),
        ("user_command", {"execution_preset": "background"}),
    ],
)
async def test_origin_mismatch_is_never_dispatchable(kind, opts):
    spec = _spec(kind, **opts)
    assert not spec.origin_matches
    assert not spec.interactive_request
    assert spec.model_priority is LLMRequestPriority.LOW
    with pytest.raises(PermissionError, match="origin"):
        await spec.verify_access()


@pytest.mark.parametrize("revision", [None, "0", False, -1])
def test_unverifiable_child_revision_cannot_authorize_a_run(revision):
    spec = _spec("child_run", execution_preset="child_review", parent_run_id="parent", parent_run_revision=0)
    assert spec.origin_matches
    data = spec.to_dict()
    if revision is None:
        data.pop("parent_run_revision")
    else:
        data["parent_run_revision"] = revision
    assert not BackgroundTaskSpec.from_dict(data).origin_matches
