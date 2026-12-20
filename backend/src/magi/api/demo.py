"""A closed set of routes for the demo-only ASGI app."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ..demo.content import Row
from ..demo.session import Conflict, InvalidSelection
from ..demo.workspace import Unavailable, Workspace
from .routes import _PUBLIC_ROUTE_METHODS, _build_public_router

Key = Annotated[str, Field(pattern=r"^[a-z0-9-]{1,48}$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Search(Body):
    query: str = Field(default="", max_length=128)
    source: Key | None = None
    start: str | None = Field(default=None, max_length=10)
    end: str | None = Field(default=None, max_length=10)
    limit: int = Field(default=25, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=128)


class Evidence(Body):
    ids: list[Key] = Field(min_length=1, max_length=100)


class Change(Body):
    revision: str = Field(pattern=r"^[0-9a-f]{32}$")


class Prompt(Change):
    id: Key


class Decision(Prompt):
    action: Key


def _routes(workspace: Workspace) -> APIRouter:
    router = APIRouter()

    @router.get("/state")
    async def state() -> Row:
        async with workspace.access() as session:
            return {"revision": session.revision, **session.state()}

    @router.get("/memories")
    async def memories() -> Row:
        async with workspace.access() as session:
            return {"revision": session.revision, **session.memories()}

    @router.get("/experiences")
    async def experiences() -> Row:
        async with workspace.access() as session:
            return {"revision": session.revision, **await session.experiences()}

    @router.get("/threads/{thread}")
    async def messages(thread: Key) -> Row:
        async with workspace.access() as session:
            return {"revision": session.revision, "messages": await session.thread(thread)}

    @router.get("/timeline/{day}")
    async def timeline(day: str, scale: Literal["day", "week", "month"] = "day") -> Row:
        async with workspace.access() as session:
            return {"revision": session.revision, **await session.timeline(day, scale)}

    @router.post("/search")
    async def search(body: Search) -> Row:
        async with workspace.access() as session:
            return {"revision": session.revision, **await session.search(**body.model_dump())}

    @router.post("/evidence")
    async def evidence(body: Evidence) -> Row:
        async with workspace.access() as session:
            return {"revision": session.revision, "records": await session.evidence(body.ids)}

    @router.post("/ask")
    async def ask(body: Prompt) -> Row:
        async with workspace.access(body.revision) as session:
            result = await session.ask(body.id)
        return {"revision": session.revision, **result}

    @router.post("/decide")
    async def decide(body: Decision) -> Row:
        async with workspace.access(body.revision) as session:
            result = await session.decide(body.id, body.action)
        return {"revision": session.revision, **result}

    @router.post("/reset")
    async def reset(body: Change) -> Row:
        async with workspace.access(body.revision, reset=True) as session:
            result = session.state()
        return {"revision": session.revision, **result}

    return router


def demo_app(workspace: Workspace) -> FastAPI:
    """Register no normal product routes, docs, static assets or fallback handlers."""
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)
    app.include_router(
        _build_public_router(_routes(workspace), _PUBLIC_ROUTE_METHODS["demo"]), prefix="/api/demo"
    )

    @app.exception_handler(InvalidSelection)
    @app.exception_handler(Conflict)
    @app.exception_handler(RequestValidationError)
    @app.exception_handler(Unavailable)
    async def rejected(_: Request, exc: Exception) -> JSONResponse:
        # Never echo user-supplied values, including rejected free-form chat or paths.
        status, code = {
            InvalidSelection: (404, "DEMO_SELECTION_NOT_FOUND"),
            Conflict: (409, "DEMO_STATE_CHANGED"),
            RequestValidationError: (422, "INVALID_DEMO_REQUEST"),
            Unavailable: (503, "DEMO_RESTART_REQUIRED"),
        }[type(exc)]
        return JSONResponse({"error_code": code}, status_code=status)

    return app
