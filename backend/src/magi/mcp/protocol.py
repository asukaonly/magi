from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional, Union

PROTOCOL_VERSION = "2025-11-25"


@dataclass
class JsonRpcError:
    code: int
    message: str
    data: Any = None


@dataclass
class JsonRpcRequest:
    id: int | str
    method: str
    params: dict | list | None = None
    jsonrpc: str = "2.0"


@dataclass
class JsonRpcNotification:
    method: str
    params: dict | list | None = None
    jsonrpc: str = "2.0"


@dataclass
class JsonRpcResponse:
    id: int | str
    result: Any = None
    error: Optional[JsonRpcError] = None
    jsonrpc: str = "2.0"


Message = Union[JsonRpcRequest, JsonRpcNotification, JsonRpcResponse]


def encode_message(msg: Message) -> bytes:
    if isinstance(msg, JsonRpcRequest):
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": msg.id, "method": msg.method}
        if msg.params is not None:
            body["params"] = msg.params
    elif isinstance(msg, JsonRpcNotification):
        body = {"jsonrpc": "2.0", "method": msg.method}
        if msg.params is not None:
            body["params"] = msg.params
    elif isinstance(msg, JsonRpcResponse):
        body = {"jsonrpc": "2.0", "id": msg.id}
        if msg.error is not None:
            err: dict[str, Any] = {"code": msg.error.code, "message": msg.error.message}
            if msg.error.data is not None:
                err["data"] = msg.error.data
            body["error"] = err
        else:
            body["result"] = msg.result
    else:
        raise TypeError(f"unsupported message: {type(msg)!r}")
    payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if b"\n" in payload:
        raise ValueError("MCP messages must not contain embedded newlines")
    return payload + b"\n"


def parse_message(raw: bytes) -> Message:
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0":
        raise ValueError("Invalid JSON-RPC envelope")
    if "id" in obj and type(obj["id"]) not in (int, str):
        raise ValueError("Invalid MCP message ID")
    if "method" in obj:
        method, params = obj["method"], obj.get("params")
        if not isinstance(method, str) or not method or "result" in obj or "error" in obj:
            raise ValueError("Invalid JSON-RPC request")
        if params is not None and not isinstance(params, (list, dict)):
            raise ValueError("Invalid JSON-RPC parameters")
        if "id" in obj:
            return JsonRpcRequest(id=obj["id"], method=method, params=params)
        return JsonRpcNotification(method=method, params=params)
    if "id" not in obj or ("error" in obj) == ("result" in obj):
        raise ValueError("Invalid JSON-RPC response")
    if "result" in obj:
        return JsonRpcResponse(id=obj["id"], result=obj["result"])
    err = obj["error"]
    if not isinstance(err, dict) or type(err.get("code")) is not int or not isinstance(err.get("message"), str):
        raise ValueError("Invalid JSON-RPC error")
    return JsonRpcResponse(
        id=obj["id"],
        error=JsonRpcError(code=err["code"], message=err["message"], data=err.get("data")),
    )


def answer_server_request(request: JsonRpcRequest) -> JsonRpcResponse:
    """Ping is the only inbound request supported by this client."""
    if request.method == "ping":
        return JsonRpcResponse(id=request.id, result={})
    return JsonRpcResponse(id=request.id, error=JsonRpcError(code=-32601, message="Method not found"))


class FrameDecoder:
    """Buffers bytes and yields complete newline-delimited JSON-RPC payloads.

    Per MCP spec: each message is a single line of JSON terminated by `\\n`,
    with no embedded newlines. Blank lines are ignored.
    """

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, chunk: bytes) -> None:
        self._buf.extend(chunk)

    def next(self) -> bytes | None:
        while True:
            idx = self._buf.find(b"\n")
            if idx == -1:
                return None
            line = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            if line.endswith(b"\r"):
                line = line[:-1]
            if not line.strip():
                continue
            return line
