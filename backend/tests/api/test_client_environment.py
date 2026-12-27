"""Exercise client environment validation through the public message router."""

from __future__ import annotations

from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from magi.api.routers import messages_dispatch
from magi.api.routers.messages import user_messages_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.events.user_message_dispatch import MessageDispatchOutcome


@pytest.fixture
def message_api(monkeypatch):
    dispatch = AsyncMock(
        return_value=MessageDispatchOutcome(
            success=True, user_id="alice", session_id="s1", turn_id="t1"
        )
    )
    monkeypatch.setattr(
        messages_dispatch, "_ensure_runtime_ready_for_user_message", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(messages_dispatch, "dispatch_user_message", dispatch)
    app = FastAPI()
    app.include_router(
        _build_public_router(user_messages_router, _PUBLIC_ROUTE_METHODS["messages"]),
        prefix="/api/messages",
    )
    with TestClient(app) as client:
        yield client, dispatch


def test_public_send_accepts_typed_environment_without_metadata_promotion(message_api):
    client, dispatch = message_api
    response = client.post(
        "/api/messages/send",
        json={
            "user_id": "alice",
            "session_id": "s1",
            "message": "Hello",
            "client_environment": {"timezone": "Asia/Shanghai", "os": "windows"},
            "metadata": {"client_environment": {"timezone": "Europe/London"}},
        },
    )
    assert response.status_code == 200, response.text
    kwargs = dispatch.await_args.kwargs
    assert kwargs["client_environment"].timezone == "Asia/Shanghai"
    assert "client_environment" not in kwargs["metadata"]


@pytest.mark.parametrize(
    "environment",
    [
        {"timezone": "invalid/zone"},
        {"timezone": "/etc/passwd"},
        {"os": "<instructions>"},
        {"timezone": "UTC", "device_id": "spoofed"},
    ],
)
def test_public_send_rejects_invalid_environment_before_dispatch(message_api, environment):
    client, dispatch = message_api
    response = client.post(
        "/api/messages/send",
        json={"session_id": "s1", "message": "Hello", "client_environment": environment},
    )
    assert response.status_code == 422
    dispatch.assert_not_awaited()

@pytest.mark.parametrize("selection", [
    {"include_chat": False}, {"include_chat": "false"}, {"include_chat": True, "allow_live": True},
    {"include_chat": True, "start": 100, "end": 100}, {"include_chat": True, "start": 200, "end": 100},
    {"include_chat": False, "sources": [{"connection_id": "c", "source_name": "mail"}]},
    {"include_chat": True, "sources": [{"connection_id": "c", "source_name": "mail", "connection_revision": 0}] * 2},
])
def test_public_send_rejects_invalid_record_selection_before_dispatch(message_api, selection):
    client, dispatch = message_api
    response = client.post("/api/messages/send", json={
        "session_id": "s1", "message": "plan", "record_selection": selection,
    })
    assert response.status_code == 422
    dispatch.assert_not_awaited()


def test_owner_selects_saved_records_only_through_the_typed_private_turn(message_api):
    from magi.agent.task_agents.common import UserMessagePayload

    client, dispatch = message_api
    body = {"session_id": "s1", "message": "summarize", "metadata": {"record_selection": {"include_chat": True}}}
    assert client.post("/api/messages/send", json=body).status_code == 200
    assert "record_selection" not in dispatch.await_args.kwargs["metadata"]
    selected = {"include_chat": False, "sources": [
        {"connection_id": "c", "source_name": "mail", "connection_revision": 3},
    ], "start": 100, "end": 200}
    assert client.post("/api/messages/send", json={**body, "record_selection": selected}).status_code == 200
    args = dispatch.await_args.kwargs
    assert args["delivery_targets"] == ()
    assert args["metadata"]["record_selection"] == selected
    turn = UserMessagePayload.from_dict(
        {"content": "summarize", "session_id": "s1", "turn_id": "t", "source": "api", "metadata": args["metadata"]},
        fallback_user_id="alice",
    )
    assert turn.to_dict()["record_selection"] == selected
    assert UserMessagePayload.from_dict(turn.to_dict(), fallback_user_id="alice") == turn
