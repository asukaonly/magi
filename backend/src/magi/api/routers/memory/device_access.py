"""Authenticated owner device from the gateway-controlled request identity."""

from fastapi import HTTPException, Request


def owner_device(request: Request) -> str:
    """Only the gateway may supply these headers, after authenticating the device."""
    client_id = request.headers.get("x-magi-client-id", "").strip()
    if not client_id or "x-magi-collector-source" in request.headers:
        raise HTTPException(403, "An authenticated owner device is required")
    return client_id
