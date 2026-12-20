#!/usr/bin/env python3
"""Exercise a source or bundled offline edition through two real local gateways."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import queue
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Client:
    port: int
    token: str

    def request(
        self, path: str, body: dict | None = None, *, expected: int = 200, token: str | None = None
    ) -> dict:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"x-magi-session-token": self.token if token is None else token}
        try:
            url = path if path.startswith("/") else "/api/demo/" + path
            if body is not None:
                headers["Content-Type"] = "application/json"
                conn.request("POST", url, json.dumps(body), headers)
            else:
                conn.request("GET", url, headers=headers)
            response = conn.getresponse()
            payload = response.read()
            assert response.status == expected, (path, response.status, expected)
            assert self.token.encode() not in payload and b"profile-canary" not in payload
            if expected == 200:
                assert response.headers["cache-control"] == "private, no-store"
                return json.loads(payload)
            return {}
        finally:
            conn.close()


@contextmanager
def service(command: list[str]) -> Iterator[Client]:
    # Keep the Unix socket short even on hosts with a deeply nested TMPDIR.
    with tempfile.TemporaryDirectory(dir="/tmp" if os.name == "posix" else None) as folder:
        root = Path(folder).resolve()
        profile = root / "profile"
        profile.mkdir()
        marker = profile / "config.yaml"
        marker.write_bytes(b"profile-canary")
        env = {
            key: str(profile)
            for key in ("MAGI_HOME", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
        }
        env.update({key: str(root) for key in ("TMPDIR", "TEMP", "TMP")})
        if os.name == "nt":
            env["SystemRoot"] = os.environ["SystemRoot"]
        env.update(
            OPENAI_API_KEY="profile-canary", MAGI_EXTERNAL_BACKEND_SESSION_TOKEN="profile-canary"
        )
        token = secrets.token_urlsafe(32)
        started = time.monotonic()
        with subprocess.Popen(
            command, cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as owner:
            assert owner.stdin and owner.stdout
            try:
                owner.stdin.write(json.dumps({"session_token": token}).encode() + b"\n")
                owner.stdin.flush()
                lines: queue.Queue[bytes] = queue.Queue()
                threading.Thread(
                    target=lambda: lines.put(owner.stdout.readline()), daemon=True
                ).start()
                ready = json.loads(lines.get(timeout=130))
                url = urlsplit(ready["baseUrl"])
                assert ready["serverPid"] == owner.pid and url.port
                assert (url.scheme, url.hostname, url.path) == ("http", "127.0.0.1", "/api")
                (private,) = root.glob("magi-demo-*")
                assert (private / "runtime/demo.ready").is_file()
                assert len(list(private.glob("data/visit-*/memory/l1_events.db"))) == 1
                print(f"Ready in {time.monotonic() - started:.2f}s", flush=True)
                yield Client(url.port, token)
            finally:
                owner.stdin.close()
                try:
                    owner.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    owner.kill()
                    raise
            assert owner.returncode == 0 and not owner.stdout.read()
        assert list(root.iterdir()) == [profile]
        assert list(profile.iterdir()) == [marker] and marker.read_bytes() == b"profile-canary"


def check_history(client: Client, state: dict) -> None:
    assert state["answers"] == "scripted" and state["search"] == "local_keyword"
    assert len(state["days"]) == 90
    originals, replies = set(), set()
    for day in state["days"]:
        data = client.request("timeline/" + day["date"])
        assert len(data["records"]) == day["count"]
        rows = {r["id"] for r in data["records"] if r.get("role") != "assistant"}
        assert rows == {key for c in data["viewport"]["clusters"] for key in c["source_event_ids"]}
        assert all("shot" not in r for r in data["records"])
        originals.update(rows)
        replies.update(r["id"] for r in data["records"] if r.get("role") == "assistant")
    assert len(originals) == 1140 and len(replies) == 60
    messages = [
        r
        for key in state["edition"]["threads"]
        for r in client.request("threads/" + key)["messages"]
    ]
    assert len(messages) == 120 and {r["id"] for r in messages if "refs" in r} == replies
    found = []
    cursor = None
    while True:
        result = client.request("search", {"cursor": cursor, "limit": 100})
        assert not result["partial"]
        found.extend(r["id"] for r in result["records"])
        cursor = result["next_cursor"]
        if not cursor:
            break
        assert len(found) < 1140
    assert set(found) == originals and len(found) == 1140
    song = client.request("search", {"query": "花の塔", "source": "music", "end": "2025-11-24"})
    assert [r["id"] for r in song["records"]] == ["1124-1035"]
    assert len(client.request("memories")["items"]) == 17


def run(command: list[str]) -> None:
    with service(command) as a, service(command) as b:
        for client, other in [(a, b), (b, a)]:
            client.request("state", token="", expected=401)
            client.request("state", token=other.token, expected=401)
            client.request("/api/memory/statistics", expected=404)
            client.request("/api/auth/pair", {}, expected=404)
        first, second = a.request("state"), b.request("state")
        assert first["revision"] != second["revision"]
        check_history(a, first)
        before = a.request("experiences")["saved"]
        a.request(
            "ask",
            {"revision": first["revision"], "id": "train", "text": "profile-canary"},
            expected=422,
        )
        answer = a.request("ask", {"revision": first["revision"], "id": "train"})
        route = ["1124-0912", "1124-1019", "1124-1035", "1124-1126"]
        assert [r["id"] for r in answer["evidence"]] == route
        assert a.request("evidence", {"ids": route})["records"] == answer["evidence"]
        assert all("shot" not in r for r in answer["evidence"])
        print(
            answer["turn"]["user"], "".join(p["text"] for p in answer["turn"]["parts"]), flush=True
        )
        blue = a.request("ask", {"revision": answer["revision"], "id": "blue"})
        tenant = a.request("ask", {"revision": blue["revision"], "id": "tenant"})
        assert [r["id"] for r in tenant["evidence"]] == ["0927-1516", "1026-1251", "1206-1604"]
        assert all(r["role"] == "user" for r in tenant["evidence"])
        books = {r["id"]: r for r in a.request("threads/books")["messages"]}
        assert "房客" in books["0927-1516.a"]["text"]
        edit = a.request(
            "decide", {"revision": tenant["revision"], "id": "pin", "action": "accepted"}
        )
        album = next(r for r in a.request("experiences")["saved"] if r["id"] == "atlas")
        assert album["chapters"][-1]["refs"] == ["1217-2156", "1218-2237"]
        assert b.request("experiences")["saved"] == before
        reset = a.request("reset", {"revision": edit["revision"]})
        assert not reset["decisions"] and not reset["transcript"]
        a.request("reset", {"revision": edit["revision"]}, expected=409)
        assert a.request("experiences")["saved"] == before and b.request("state") == second
    print(
        "PASS: 90 days, 1140 originals, 60 replies, evidence, curation, isolation, reset and cleanup"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, default=ROOT / "target/debug/magi-server")
    parser.add_argument("--worker", type=Path, help="Bundled executable (default: run from source)")
    args = parser.parse_args()
    worker = (
        [str(args.worker.absolute())]
        if args.worker
        else [sys.executable, "--script", str(ROOT / "backend/run_server.py")]
    )
    run([str(args.server.absolute()), "demo", "--worker", *worker])
