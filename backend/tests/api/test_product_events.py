"""The public event schema validates native projection and production fixtures."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from magi.core.client_events import ProductEvent

CONTRACTS = Path(__file__).resolve().parents[3] / "contracts" / "api"


def test_native_event_and_product_payloads_match_language_independent_contract():
    native = json.loads((CONTRACTS / "frontend-native-notification.json").read_text())
    ProductEvent.model_validate(native)
    fixtures = json.loads((CONTRACTS / "frontend-events-examples.json").read_text())
    for event_type, fixture in [
        ("chat_message_upserted", "upsert"), ("chat_message_hidden", "hidden"),
        ("chat_memory_projected", "memoryProjected"),
        ("turn_execution_control", "control"), ("agent_response_chunk", "chunk"),
        ("agent_response", "response"), ("turn_ux_plan", "presentation"), ("context_usage", "usage"),
    ]:
        ProductEvent.model_validate({**native, "event_type": event_type, "data": fixtures[fixture]})
    with pytest.raises(ValidationError):
        ProductEvent.model_validate({**native, "event_type": "runtime.notification"})
    with pytest.raises(ValidationError):
        ProductEvent.model_validate({**native, "event_type": "control.ask.requested", "data": {"session_id": "s", "tool_arguments": {}}})


def test_projection_hint_requires_exact_message_identity_only() -> None:
    native = json.loads((CONTRACTS / "frontend-native-notification.json").read_text())
    source = {"user_id": "u", "session_id": "s", "message_id": "m"}
    for data in ({**source, "text": "private"}, {**source, "session_id": ""}, {"message_id": "m"}):
        with pytest.raises(ValidationError):
            ProductEvent.model_validate({**native, "event_type": "chat_memory_projected", "data": data})


@pytest.mark.parametrize(("event_type", "fixture", "invalid"), [
    ("chat_message_upserted", "upsert", {"message_id": "other"}),
    ("chat_message_upserted", "upsert", {"session_id": "other"}),
    ("chat_message_hidden", "hidden", {"session_id": "other"}),
    ("chat_message_hidden", "hidden", {"user_id": ""}),
    ("agent_response", "response", {"is_final": False}),
    ("agent_response", "response", {"is_final": 1}),
    ("agent_response", "response", {"message_id": None}),
    ("agent_response", "response", {"message_kind": "assistant_interim"}),
    ("agent_response", "response", {"turn_id": ""}),
    ("agent_response", "response", {"ux_plan": {"assistant_surface_mode": "none"}}),
    ("turn_ux_plan", "presentation", {"ux_plan": {"assistant_surface_mode": "reaction_only"}}),
    ("turn_ux_plan", "presentation", {"message_id": "phantom"}),
    ("agent_response_chunk", "chunk", {"seq": -1}),
    ("agent_response_chunk", "chunk", {"is_final": True}),
    ("agent_response_chunk", "chunk", {"event": {"kind": "done"}}),
    ("turn_execution_control", "control", {"session_id": " "}),
])
def test_invalid_live_identity_or_reply_phase_is_rejected(event_type, fixture, invalid):
    native = json.loads((CONTRACTS / "frontend-native-notification.json").read_text())
    data = json.loads((CONTRACTS / "frontend-events-examples.json").read_text())[fixture]
    envelope = {**native, "event_type": event_type, "data": data}
    ProductEvent.model_validate(envelope)
    with pytest.raises(ValidationError):
        ProductEvent.model_validate({**envelope, "data": {**data, **invalid}})


def test_history_and_event_messages_share_a_required_attachment_list() -> None:
    from magi.api.routers.messages_models import HistoryPageResponse

    fixtures = json.loads((CONTRACTS / "frontend-events-examples.json").read_text())
    page = fixtures["historyPage"]
    message = fixtures["upsert"]["message"]
    assert page["messages"] == [message]
    assert message["attachments"] == []
    for invalid in ({k: v for k, v in message.items() if k != "attachments"}, {**message, "attachments": None}):
        with pytest.raises(ValidationError):
            HistoryPageResponse.model_validate({**page, "messages": [invalid]})
