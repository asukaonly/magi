"""Verify the worker composition root and its narrow IPC surface in a new interpreter."""

import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

import pytest

# Record attempts even if a library catches its own connection or I/O failure.
_PROBE = """
import os, runpy, sys
def audit(event, args):
    outbound = event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "subprocess.Popen"}
    access = event in {"open", "os.listdir", "os.scandir", "sqlite3.connect"}
    if outbound or (access and "/.magi/" in str(args[0]) + "/"):
        print("Unexpected dependency:", event, file=sys.stderr, flush=True)
        raise RuntimeError("Offline worker attempted an external operation")
sys.addaudithook(audit)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@pytest.mark.skipif(os.name != "posix", reason="This test uses Unix IPC")
def test_private_worker_has_no_deployment_handlers_or_outbound_dependencies():
    launcher = Path(__file__).resolve().parents[2] / "run_server.py"
    with tempfile.TemporaryDirectory(prefix="magi-demo-", dir="/tmp") as directory:
        root = Path(directory).resolve()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        token = secrets.token_hex(32)
        address = str(runtime / "ipc.sock")
        env = {key: str(root) for key in ("HOME", "MAGI_HOME", "TEMP", "TMP", "TMPDIR")}
        env.update(
            MAGI_SERVER_PARENT_PID=str(os.getpid()),
            MAGI_IPC_SOCKET=address,
            MAGI_IPC_AUTH_TOKEN=token,
            LANG="en_US.UTF-8",
        )
        with subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", _PROBE, str(launcher), "--demo-worker"],
            cwd=root,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        ) as worker:
            assert worker.stdin and worker.stderr
            try:
                deadline = time.monotonic() + 60
                while not (runtime / "demo.ready").exists():
                    if worker.poll() is not None:
                        pytest.fail(worker.stderr.read().decode())
                    assert time.monotonic() < deadline
                    time.sleep(0.05)
                with socket.socket(socket.AF_UNIX) as ipc, ipc.makefile("rb") as reader:
                    ipc.settimeout(10)
                    ipc.connect(address)

                    def send(command: str, **params: object) -> dict:
                        message = {"id": secrets.token_hex(8), "method": command, "params": params}
                        ipc.sendall(json.dumps(message).encode() + b"\n")
                        response = json.loads(reader.readline())
                        assert response["id"] == message["id"]
                        assert isinstance(response, dict)
                        return response

                    assert send("ipc.authenticate", token=token)["result"]["authenticated"]
                    for name in (
                        "runtime.metrics",
                        "chat.resolve_attachment",
                        "runtime.notifications",
                    ):
                        assert "error" in send(name)
                    result = send("api.forward", path="/api/demo/state", body_file_path="outside")
                    assert result["result"]["status"] == 400
                    for path in ("state", "timeline/2025-11-24", "experiences"):
                        result = send("api.forward", path="/api/demo/" + path)["result"]
                        assert result["status"] == 200
                        assert str(root) not in result["body_raw"]
                        assert token not in result["body_raw"]
                    state = send("api.forward", path="/api/demo/state")["result"]["body_raw"]
                    for path, body in [
                        ("ask", {"revision": json.loads(state)["revision"], "id": "train"}),
                        ("search", {"query": "花の塔"}),
                    ]:
                        result = send(
                            "api.forward", path="/api/demo/" + path, method="POST", body=body
                        )
                        assert result["result"]["status"] == 200
            finally:
                worker.stdin.close()
                try:
                    worker.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    raise
            assert worker.returncode == 0
            assert b"Unexpected dependency:" not in worker.stderr.read()
            assert not list((root / "data").glob("visit-*"))
