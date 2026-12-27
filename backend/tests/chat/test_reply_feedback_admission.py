"""Check feedback controls independently of ordinary question handling."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from magi.chat import ingress_interactions


@pytest.mark.asyncio
async def test_reply_feedback_never_resolves_an_ask_appearing_during_admission(monkeypatch):
    ask = SimpleNamespace(request_id="ask-1")
    check = Mock(side_effect=[None, ask])
    broker = AsyncMock()
    monkeypatch.setattr(ingress_interactions, "_active_pending_ask_state", check)
    monkeypatch.setattr(ingress_interactions, "resolve_control_interaction_broker", lambda: broker)
    args = dict(
        user_id="u", validated=SimpleNamespace(message="please don't", session_id="s", attachments=[]),
        metadata={"reply_feedback_scope": "turn"},
    )
    assert await ingress_interactions._resolve_new_turn_pending_interaction(**args) is None
    assert check.call_count == 1
    blocked = await ingress_interactions._resolve_new_turn_pending_interaction(**args)
    assert blocked.error_code == "REPLY_FEEDBACK_PENDING_ASK"
    broker.resolve.assert_not_awaited()
