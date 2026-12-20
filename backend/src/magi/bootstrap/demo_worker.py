"""Dedicated composition root for the supervised offline demo process."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
from typing import Any

from ..api.demo import demo_app
from ..demo.content import load_edition
from ..demo.workspace import Workspace
from ..ipc.handlers import ApiForwardHandler
from ..ipc.server import IpcServer


async def _serve(root: Path) -> None:
    token = os.environ.pop("MAGI_IPC_AUTH_TOKEN")
    workspace = Workspace(root / "data", load_edition())
    async with workspace.lifetime():
        app = demo_app(workspace)
        handler = ApiForwardHandler(app)
        # Passing the general app to IpcServer would register attachments, notifications
        # and system metrics. A demo has only ping and this limited HTTP dispatcher.
        ipc = IpcServer(auth_token=token)

        async def forward(params: dict[str, Any] | None) -> dict[str, Any]:
            if not params or params.get("body_file_path"):
                return {"status": 400, "body": {"error_code": "INVALID_DEMO_REQUEST"}}
            response = await handler.handle(params)
            if response["status"] >= 500 and response["status"] != 503:
                return {"status": 500, "body": {"error_code": "DEMO_REQUEST_FAILED"}}
            return response

        ipc.register("api.forward", forward)
        try:
            await ipc.start()
            marker = root / "runtime" / "demo.ready"
            with marker.open("x", encoding="ascii") as ready:
                ready.write(str(os.getpid()))
            await asyncio.to_thread(sys.stdin.buffer.read, 1)
        finally:
            await ipc.stop()
            await handler.close()


def run_demo(root: Path) -> None:
    """Run until the owner closes its lifetime pipe."""
    asyncio.run(_serve(root))
