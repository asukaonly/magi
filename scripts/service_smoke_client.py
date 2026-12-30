"""Shared authenticated client for isolated Magi service smoke tests."""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any


class Service:
    def __init__(self, executable: Path, config: Path, *, headless: bool = False) -> None:
        self.headless = headless
        self.token = uuid.uuid4().hex * 2
        self.process = subprocess.Popen(
            [str(executable), "run", "--config", str(config), *([] if headless else ["--bootstrap-stdin"])],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.errors: list[str] = []
        threading.Thread(target=lambda: self.errors.extend(self.process.stderr.readlines()), daemon=True).start()
        if not headless:
            self.process.stdin.write(json.dumps({"session_token": self.token}) + "\n")
            self.process.stdin.flush()
        self.announcements: queue.Queue[str] = queue.Queue()

        def read_announcements() -> None:
            for line in self.process.stdout:
                self.announcements.put(line)

        threading.Thread(target=read_announcements, daemon=True).start()
        try:
            self.read_announcement()
        except BaseException:
            self.close()
            raise

    def read_announcement(self) -> None:
        report = json.loads(self.announcements.get(timeout=15))
        self.base, self.service_pid = report["baseUrl"], report["serverPid"]

    def request(self, path: str, *, token: str | None = None, method: str = "GET", body: dict[str, object] | None = None) -> tuple[int, dict[str, Any]]:
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode() if body is not None else None,
            method=method, headers={"x-magi-session-token": token or self.token, "Content-Type": "application/json"},
        )
        try:
            response = urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def close(self) -> None:
        if self.headless and self.process.poll() is None:
            self.process.terminate()
        if self.process.stdin and not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        for pipe in (self.process.stdout, self.process.stderr):
            if pipe:
                pipe.close()


def eventually(check: Callable[[], bool], timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("Isolated lifecycle condition did not complete before its deadline")
