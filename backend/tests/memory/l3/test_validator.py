"""Tests for L3 reflection validation and routing."""

from __future__ import annotations

import pytest

from magi.memory.l3.models import L3Candidate, TaskKind, TaskOutcomePacket
from magi.memory.l3.validator import validate_candidate


class TestValidateCandidate:
    def test_rejects_missing_evidence(self) -> None:
        candidate = L3Candidate(
            summary_type="insight",
            summary_category="task_reflection",
            content="The user clarified the main decision criteria.",
            source_event_ids=[],
        )

        decision = validate_candidate(candidate, evidence_events=[])

        assert decision.action == "reject"
        assert decision.reason == "missing_evidence"

    @pytest.mark.parametrize(
        ("kind", "source", "owner", "domain", "expected"),
        [
            ("user_goal_task", "decision", "u1", "user_authored", "accept"),
            ("tool_task", "decision", "u1", "user_authored", "reject"),
            ("system_task", "decision", "u1", "user_authored", "reject"),
            ("orchestration_task", "decision", "u1", "user_authored", "reject"),
            ("user_goal_task", "other", "u1", "user_authored", "reject"),
            ("user_goal_task", "decision", "u2", "user_authored", "reject"),
            ("user_goal_task", "decision", "u1", "runtime_telemetry", "reject"),
            ("user_goal_task", "decision", "u1", "system_control", "reject"),
        ],
    )
    @pytest.mark.parametrize("title", ["Choosing a job", "Discuss salary targets"])
    def test_task_evidence_controls_admission(
        self, kind: TaskKind, source: str, owner: str, domain: str, expected: str, title: str,
    ) -> None:
        packet = TaskOutcomePacket(
            task_id="task-1", user_id="u1", task_kind=kind, task_title=title,
            task_status="completed", evidence_event_ids=["decision"],
        )
        candidate = L3Candidate(
            summary_type="insight", summary_category="task_reflection",
            content="Growth matters more than salary.", source_event_ids=[source],
        )
        event = {"event_id": source, "user_id": owner, "memory_domain": domain, "retention_class": "permanent"}
        unrelated = dict(event, event_id="unrelated", user_id="u1", memory_domain="user_authored")
        decision = validate_candidate(candidate, task_outcome=packet, evidence_events=[event, unrelated])
        assert decision.action == expected
        assert validate_candidate(candidate, evidence_events=[event]).action == "reject"
        assert validate_candidate(candidate, task_outcome=packet, evidence_events=[unrelated]).action == "reject"
