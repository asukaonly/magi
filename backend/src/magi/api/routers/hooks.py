"""Read-only inventory for the connected service's active hooks."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, computed_field

from ...core.container import get_container
from ...hooks.registry import HookDescription, HookRegistry

hooks_router = APIRouter(prefix="/api/hooks", tags=["hooks"])


class HooksListResponse(BaseModel):
    entries: list[HookDescription]

    @computed_field
    def total(self) -> int:
        return len(self.entries)


@hooks_router.get("", response_model=HooksListResponse)
async def list_hooks() -> HooksListResponse:
    """Return active registration metadata without exposing command text."""
    registry = get_container().hook_registry()
    if not isinstance(registry, HookRegistry):
        raise HTTPException(status_code=503, detail="Hook registry unavailable")
    return HooksListResponse(entries=registry.describe())
