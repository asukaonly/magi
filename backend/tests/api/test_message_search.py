"""Tests for cross-session message search and exported speech/search contracts."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from _shared.chat_stores import build_chat_reader
from magi.api.routers import messages_sessions
from magi.api.routers.messages import user_messages_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.chat.storage.schema import CHAT_STORE_SCHEMA_SQL
from magi.chat.storage.sqlite_database import SqliteChatReadDatabase
from magi_chat_storage.isolated_reads import IsolatedChatReads
from magi_plugin_sdk.storage import StorageCall
from magi_plugin_sdk.storage_dispatch import CHAT_REPOSITORY_CONTRACTS, CHAT_REPOSITORY_METHODS, RepositoryDispatcher


def _init_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(CHAT_STORE_SCHEMA_SQL)
    conn.commit()
    conn.close()


def _insert_session(
    db_path: Path,
    *,
    session_id: str,
    user_id: str = "local_user",
    title: str = "Session",
    deleted_at: int | None = None,
    archived_at: int | None = None,
) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        INSERT INTO chat_sessions (
            session_id, user_id, title, title_overridden, summary, created_at_ms, updated_at_ms,
            last_message_at_ms, last_user_message_at_ms, last_message_preview,
            last_user_message_preview, message_count, history_version, workspace_path,
            archived_at_ms, deleted_at_ms
        ) VALUES (?, ?, ?, 0, '', 1000, 1000, 1000, 1000, '', '', 0, 0, NULL, ?, ?)
        """,
        (session_id, user_id, title, archived_at, deleted_at),
    )
    conn.commit()
    conn.close()


def _insert_message(
    db_path: Path,
    *,
    message_id: str,
    session_id: str,
    user_id: str = "local_user",
    role: str = "user",
    message_kind: str = "user_text",
    content_text: str,
    created_at_ms: int,
    sequence_no: int = 1,
    is_visible: int = 1,
    replaced_by_message_id: str | None = None,
) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        INSERT INTO chat_messages (
            message_id, session_id, turn_id, user_id, role, message_kind,
            content_text, payload_json, is_final, is_visible, created_at_ms,
            sequence_no, replaces_message_id, replaced_by_message_id
        ) VALUES (?, ?, 't1', ?, ?, ?, ?, '{}', 1, ?, ?, ?, NULL, ?)
        """,
        (
            message_id,
            session_id,
            user_id,
            role,
            message_kind,
            content_text,
            is_visible,
            created_at_ms,
            sequence_no,
            replaced_by_message_id,
        ),
    )
    conn.commit()
    conn.close()


def test_search_route_is_public_router_reachable_and_filters_visibility(tmp_path, monkeypatch):
    db_path = tmp_path / "chat.db"
    _init_db(db_path)

    _insert_session(db_path, session_id="s-active", title="Trip Planning")
    _insert_session(db_path, session_id="s-other", title="Work Notes")
    _insert_session(db_path, session_id="s-deleted", title="Deleted")
    _insert_session(db_path, session_id="s-archived", title="Archived")
    _insert_session(db_path, session_id="s-foreign", user_id="u2", title="Other User")

    _insert_message(
        db_path,
        message_id="m-user",
        session_id="s-active",
        role="user",
        message_kind="user_text",
        content_text="Book Kyoto hotel 100%_confirmed near station",
        created_at_ms=2000,
        sequence_no=1,
    )
    _insert_message(
        db_path,
        message_id="m-assistant",
        session_id="s-other",
        role="assistant",
        message_kind="assistant_final",
        content_text=("prefix " * 30) + "Kyoto itinerary review ready" + (" suffix" * 30),
        created_at_ms=3000,
        sequence_no=2,
    )
    _insert_message(
        db_path,
        message_id="m-status",
        session_id="s-active",
        role="assistant",
        message_kind="status_note",
        content_text="Kyoto internal status",
        created_at_ms=4000,
    )
    _insert_message(
        db_path,
        message_id="m-replaced",
        session_id="s-active",
        role="assistant",
        message_kind="assistant_final",
        content_text="Kyoto obsolete draft",
        created_at_ms=4500,
        replaced_by_message_id="m-assistant",
    )
    _insert_message(
        db_path,
        message_id="m-hidden",
        session_id="s-active",
        role="user",
        message_kind="user_text",
        content_text="Kyoto invisible",
        created_at_ms=4600,
        is_visible=0,
    )
    _insert_message(
        db_path,
        message_id="m-deleted-session",
        session_id="s-deleted",
        role="user",
        message_kind="user_text",
        content_text="Kyoto deleted",
        created_at_ms=5000,
    )
    _insert_message(
        db_path,
        message_id="m-archived-session",
        session_id="s-archived",
        role="user",
        message_kind="user_text",
        content_text="Kyoto archived",
        created_at_ms=5100,
    )
    _insert_message(
        db_path,
        message_id="m-other-user",
        session_id="s-foreign",
        user_id="u2",
        role="user",
        message_kind="user_text",
        content_text="Kyoto secret",
        created_at_ms=5200,
    )

    _insert_message(
        db_path, message_id="scheduled", session_id="s-active", role="assistant",
        message_kind="assistant_rhythm_segment", content_text="Kyoto future",
        created_at_ms=9_999_999_999_999,
    )
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE chat_sessions SET deleted_at_ms = 9999 WHERE session_id = 's-deleted'")
    conn.execute("UPDATE chat_sessions SET archived_at_ms = 9999 WHERE session_id = 's-archived'")
    conn.commit()
    conn.close()

    reader = build_chat_reader(database=SqliteChatReadDatabase(db_path))
    monkeypatch.setattr(messages_sessions, "require_chat_read_service", lambda: reader)

    public = _build_public_router(user_messages_router, _PUBLIC_ROUTE_METHODS["messages"])
    assert "/search" in {route.path for route in public.routes}

    app = FastAPI()
    app.include_router(public, prefix="/api/messages")
    client = TestClient(app)

    # Cross-session search returns only visible, active, non-replaced user/assistant hits newest-first.
    res = client.get("/api/messages/search", params={"query": "kyoto", "limit": 1})
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 1
    assert body["has_more"] is True
    assert body["user_id"] == "local_user"
    assert body["next_before"]
    assert body["hits"][0]["message_id"] == "m-assistant"
    assert body["hits"][0]["session_title"] == "Work Notes"
    assert "Kyoto itinerary" in body["hits"][0]["snippet"]
    assert body["hits"][0]["snippet"].startswith("…")
    assert body["hits"][0]["snippet"].endswith("…")

    # Inserting a newer message cannot shift the boundary of this page.
    _insert_message(
        db_path, message_id="new", session_id="s-other", content_text="Kyoto new", created_at_ms=6000,
    )
    # Second page returns the older hit.
    page2 = client.get(
        "/api/messages/search",
        params={"query": "kyoto", "limit": 1, "before": body["next_before"]},
    )
    assert page2.status_code == 200
    body2 = page2.json()
    assert [hit["message_id"] for hit in body2["hits"]] == ["m-user"]
    assert body2["has_more"] is False
    assert body2["next_before"] is None

    # SQL wildcard characters are literal substring characters.
    escaped = client.get(
        "/api/messages/search",
        params={"query": "100%_confirmed"},
    )
    assert escaped.status_code == 200
    assert [hit["message_id"] for hit in escaped.json()["hits"]] == ["m-user"]

    no_wildcard = client.get(
        "/api/messages/search",
        params={"query": "100%Xconfirmed"},
    )
    assert no_wildcard.status_code == 200
    assert no_wildcard.json()["hits"] == []

    # Optional session scoping narrows hits to one session.
    scoped = client.get(
        "/api/messages/search",
        params={"query": "kyoto", "session_id": "s-active"},
    )
    assert scoped.status_code == 200
    assert [hit["message_id"] for hit in scoped.json()["hits"]] == ["m-user"]

    # Blank query is rejected.
    blank = client.get("/api/messages/search", params={"query": "   "})
    assert blank.status_code == 400
    assert client.get("/api/messages/search", params={"query": "kyoto", "session_id": " "}).status_code == 400
    foreign = client.get("/api/messages/search", params={"query": "secret", "user_id": "u2"})
    assert foreign.json()["hits"] == []
    for changes in ({"query": "another"}, {"session_id": "s-active"}, {"before": "invalid"}):
        params = {"query": "kyoto", "before": body["next_before"], **changes}
        assert client.get("/api/messages/search", params=params).status_code == 400
    _insert_session(db_path, session_id="new-session")
    stale = client.get("/api/messages/search", params={"query": "kyoto", "before": body["next_before"]})
    assert stale.status_code == 409


def test_unicode_message_search_matches_literals_across_whitespace(tmp_path):
    db_path = tmp_path / "chat.db"
    _init_db(db_path)
    _insert_session(db_path, session_id="main")
    _insert_message(
        db_path, message_id="m1", session_id="main", created_at_ms=1,
        content_text="padding " * 40 + "École\t\n  大学\u3000notebook!_% " + "tail " * 40,
    )
    reader = build_chat_reader(database=SqliteChatReadDatabase(db_path))
    try:
        for query in ("École", "éCOLE  大学", "大学 notebook!_%", "notebook!_%"):
            result = reader.search_messages("local_user", query)
            assert result["count"] == 1
            assert "École 大学 notebook!_%" in result["hits"][0]["snippet"]
        assert reader.search_messages("local_user", "notebook!_x")["count"] == 0
    finally:
        reader.close()


@pytest.mark.asyncio
async def test_storage_dispatch_exposes_both_search_operations(tmp_path):
    db_path = tmp_path / "chat.db"
    _init_db(db_path)
    _insert_session(db_path, session_id="main")
    _insert_message(db_path, message_id="m1", session_id="main", created_at_ms=1, content_text="École")
    dispatcher = RepositoryDispatcher(
        {"reads": IsolatedChatReads(SqliteChatReadDatabase(db_path), Mock())},
        {"reads": CHAT_REPOSITORY_METHODS["reads"]},
        {"reads": CHAT_REPOSITORY_CONTRACTS["reads"]},
    )
    for operation in ("asearch_messages", "search_messages"):
        result = await dispatcher.invoke(StorageCall(
            session_id="storage", repository="reads", operation=operation,
            arguments={"user_id": "local_user", "query": "école"},
        ))
        assert result.error is None
        assert [hit["message_id"] for hit in result.value["hits"]] == ["m1"]


def test_exported_product_contract_includes_search_and_speech_product_routes():
    root = Path(__file__).resolve().parents[3]
    product = json.loads((root / "contracts/api/client-product.json").read_text())
    paths = product["paths"]

    operation = paths["/api/messages/search"]["get"]
    assert {parameter["name"] for parameter in operation["parameters"]} == {
        "query", "session_id", "limit", "before"
    }
    assert "next_before" in product["components"]["schemas"]["MessageSearchResponse"]["required"]
    assert "get" in paths["/api/speech/asr/status"]
    assert {"post", "get"} <= set(paths["/api/speech/asr/transcriptions/{request_id}"])
    assert "post" in paths["/api/speech/asr/transcriptions/{request_id}/cancel"]
    assert set(paths["/api/speech/tts/settings"]) == {"get"}
    assert "post" in paths["/api/speech/tts/syntheses"]
    assert "get" in paths["/api/speech/tts/syntheses/{job_id}"]
    assert {"get", "post"} <= set(paths["/api/speech/tts/syntheses/{job_id}/segments/{seq}"])
    assert "/api/speech/asr/models" not in paths
    assert "/api/speech/tts/models" not in paths

    from magi.speech.asr.contracts import REQUEST_ID_PATTERN
    from magi_plugin_sdk.audio import MAX_AUDIO_BYTES, MAX_AUDIO_SECONDS

    post = paths["/api/speech/asr/transcriptions/{request_id}"]["post"]
    assert {parameter["name"] for parameter in post["parameters"] if parameter["required"]} == {
        "request_id", "x-magi-data-epoch", "x-magi-asr-runtime", "x-magi-asr-config",
    }
    request_id = next(p for p in post["parameters"] if p["name"] == "request_id")
    assert request_id["schema"]["pattern"] == REQUEST_ID_PATTERN
    wav = post["requestBody"]["content"]["audio/wav"]["schema"]
    assert (wav["maxLength"], wav["x-max-duration-seconds"]) == (MAX_AUDIO_BYTES, MAX_AUDIO_SECONDS)
    segment = paths["/api/speech/tts/syntheses/{job_id}/segments/{seq}"]["get"]
    assert "audio/wav" in segment["responses"]["200"]["content"]
    surface = json.loads((root / "contracts/api/client-surface.json").read_text())
    for operation in surface["operations"]:
        path = operation["path"]
        if path.startswith("/api/speech/"):
            exported = operation["method"].lower() in paths.get(path, {})
            assert exported == (operation["surface"] == "product")
