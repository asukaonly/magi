#!/usr/bin/env python3
"""Exercise onboarding, chat, tools and durable memory through the development gateway."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

from service_smoke_client import Service, eventually

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "Use the clock tool to check the time."
TURN = "smoke-clock"
CALL_ID = "call_clock"


class Provider(BaseHTTPRequestHandler):
    """Replace only the remote model. The real tool result must reach its next request."""

    receipts: ClassVar[list[dict[str, Any]]] = []

    def log_message(self, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        last = body["messages"][-1]
        names = {tool["function"]["name"] for tool in body.get("tools", [])}
        message: dict[str, Any] = {"role": "assistant", "content": "Clock checked."}
        if last.get("tool_call_id") == CALL_ID:
            receipt = json.loads(last["content"])
            self.receipts.append(receipt)
        elif "current_time" in names and QUESTION in last["content"]:
            message.update(content=None, tool_calls=[{
                "id": CALL_ID, "type": "function",
                "function": {"name": "current_time", "arguments": "{}"},
            }])
        elif not names:
            # Background extraction and post-turn attention share the selected provider.
            result: dict[str, Any] = {"entities": [], "fact_claims": [], "resolved_refs": []}
            if "attention_actions" in body["messages"][0]["content"]:
                result = {"attention_actions": [], "turns": [
                    {"turn_id": row["turn_id"], "sentiment": 0, "engagement": "medium",
                     "complexity": 0.1, "outcome": "success", "satisfaction": "neutral"}
                    for row in json.loads(last["content"])["turns"]
                ]}
            message["content"] = json.dumps(result)
        payload = json.dumps({
            "id": "smoke", "object": "chat.completion", "created": int(time.time()), "model": body["model"],
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@contextmanager
def running(executable: Path, config: Path) -> Iterator[Service]:
    service = Service(executable, config)
    try:
        eventually(lambda: service.request("/config/onboarding-status")[0] == 200)
        yield service
    finally:
        service.close()
    assert service.process.returncode == 0, service.errors[-5:]


def request(service: Service, path: str, method: str = "GET", body: dict | None = None, expected: int = 200) -> dict:
    status, reply = service.request(path, method=method, body=body)
    assert status == expected, (method, path, status, reply.get("detail"))
    assert reply.get("success") is not False, (method, path, reply.get("message"))
    return reply


def wait_for_agent(service: Service) -> None:
    eventually(lambda: request(service, "/ready")["data"]["runtime_ready"])


def onboard(service: Service, port: int) -> str:
    template = request(service, "/config/onboarding-template")["data"]["config"]
    chat = {"enabled": True, "base_url": f"http://127.0.0.1:{port}/v1"}
    llm = template["llm"]
    llm["providers"]["custom"] = {
        **chat, "provider_type": "custom", "display_name": "Local test", "api_format": "openai",
        "services": {"chat": chat}, "custom_models": ["probe"], "custom_default_model": "probe",
    }
    llm["selections"]["core"] = {"provider_id": "custom", "model": "probe"}
    draft = request(service, "/config/onboarding-draft", "PUT", {
        "revision": template["revision"], "language": "en", "communication_language": "auto", "llm": llm,
    })["data"]
    revision = {"revision": draft["revision"]}
    request(service, "/config/onboarding-prepare", "POST", revision)
    request(service, "/personas/seed?locale=zh", "POST")
    personas = request(service, "/personas/")["data"]
    selected = next(item["persona_id"] for item in personas if item["seed_slug"] == "xiaoman")
    request(service, "/personas/active", "PUT", {"persona_id": selected})
    request(service, "/config/onboarding-complete", "POST", revision)
    return selected


def receipts_ready(data: Path) -> bool:
    with closing(sqlite3.connect((data / "chat/chat.db").as_uri() + "?mode=ro", uri=True)) as db:
        receipt = db.execute(
            "SELECT delivery_state, projection_completed FROM chat_user_turn_delivery WHERE turn_id = ?", (TURN,)
        ).fetchone()
        if receipt != ("terminal", 1) or db.execute("SELECT count(*) FROM chat_assistant_memory_outbox").fetchone()[0]:
            return False
    with closing(sqlite3.connect((data / "memory/l1_events.db").as_uri() + "?mode=ro", uri=True)) as db:
        facts = db.execute(
            "SELECT event_type, content FROM fact_events WHERE source='chat' AND turn_id=? ORDER BY event_type", (TURN,)
        ).fetchall()
        return facts == [("AIResponse", "Clock checked."), ("UserMessage", QUESTION)]


def exercise(executable: Path, root: Path, port: int) -> None:
    config, data = root / "server.json", root / "data"
    subprocess.run([
        str(executable), "init", "--config", str(config), "--data-dir", str(data),
        "--development-root", str(ROOT), "--port", "0",
    ], check=True, stdout=subprocess.DEVNULL)
    with running(executable, config) as service:
        persona = onboard(service, port)
        wait_for_agent(service)
        session = request(service, "/messages/session/new", "POST", expected=201)["session_id"]
        submission = {"session_id": session, "message": QUESTION, "client_turn_id": TURN}
        accepted = request(service, "/messages/send", "POST", submission)["data"]
        turn = f"/messages/session/{session}/turn/{TURN}"
        eventually(lambda: request(service, turn)["terminal"])
        assert request(service, turn)["state"] == "completed"
        assert len(Provider.receipts) == 1 and Provider.receipts[0]["success"]
        assert Provider.receipts[0]["data"]["local_datetime"]
        eventually(lambda: receipts_ready(data / "data"))
    with running(executable, config) as restarted:
        wait_for_agent(restarted)
        retried = request(restarted, "/messages/send", "POST", submission)["data"]
        assert retried["message_id"] == accepted["message_id"]
        history = request(restarted, f"/messages/history?session_id={session}")
        answers = [row for row in history["messages"] if row["role"] == "assistant" and row["turn_id"] == TURN]
        assert [(m["content"], m["persona_id"]) for m in answers] == [("Clock checked.", persona)]
        assert len(Provider.receipts) == 1 and receipts_ready(data / "data")
    log = (data / "logs/backend.log").read_text(encoding="utf-8")
    for error in ("Dropping critical event", "PydanticSerializationUnexpectedValue", "L1 idempotency hit"):
        assert error not in log, error
    print("PASS: persona activation, tool receipt, chat and memory delivery, restart and idempotent retry")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", type=Path, default=ROOT / "target/debug/magi-server")
    executable = parser.parse_args().executable.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="magi-chat-", dir="/tmp" if os.name == "posix" else None) as temp:
        root = Path(temp).resolve()
        for key in list(os.environ):
            if key.startswith("MAGI_") or key in {"OPENAI_API_KEY", "ANTHROPIC_API_KEY"}:
                del os.environ[key]
        os.environ.update(HOME=str(root), USERPROFILE=str(root), MAGI_SECRET_STORE="memory",
                          NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
        with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                exercise(executable, root, server.server_port)
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
