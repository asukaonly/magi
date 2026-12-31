"""API route registration for external services."""

from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute

_PUBLIC_ROUTE_METHODS: dict[str, dict[str, set[str]]] = {
    # Mounted only by the separate sample worker, never by register_api_routes.
    "demo": {
        "/state": {"GET"}, "/memories": {"GET"}, "/experiences": {"GET"},
        "/threads/{thread}": {"GET"}, "/timeline/{day}": {"GET"},
        "/search": {"POST"}, "/evidence": {"POST"}, "/ask": {"POST"},
        "/decide": {"POST"}, "/reset": {"POST"},
    },
    "personal_tasks": {
        "/review/summary": {"GET"},
        "": {"GET"}, "/{item_id}": {"GET"}, "/mutations": {"POST"},
        "/watches": {"GET"}, "/watches/{watch_id}": {"GET"}, "/watch-mutations": {"POST"},
    },
    "tts": {
        "/settings": {"GET", "PUT"},
        "/syntheses": {"POST"},
        "/syntheses/by-request/{request_id}": {"GET"},
        "/syntheses/by-request/{request_id}/cancel": {"POST"},
        "/syntheses/{job_id}": {"GET"},
        "/syntheses/{job_id}/segments/{seq}": {"GET", "POST"},
        "/syntheses/{job_id}/cancel": {"POST"},
        "/models": {"GET", "DELETE"},
        "/models/download": {"POST"},
        "/models/download/cancel": {"POST"},
        "/models/inspect": {"POST"},
        "/references": {"POST"},
        "/references/{reference_id}": {"DELETE"},
    },
    "asr": {
        "/status": {"GET"},
        "/transcriptions/{request_id}": {"POST", "GET"},
        "/transcriptions/{request_id}/cancel": {"POST"},
        "/models": {"GET"},
        "/models/{model_id}/download": {"POST"},
        "/models/{model_id}/download/cancel": {"POST"},
        "/models/{model_id}": {"DELETE"},
    },
    "files": {"/browse": {"GET"}, "/directories": {"POST"}, "/uploads": {"POST"}, "/uploads/{resource_id}": {"PUT", "DELETE"}, "/outputs/{operation_id}": {"GET"}, "/outputs/{operation_id}/chunks": {"GET"}},
    "tools": {
        "/config": {"GET"},
        "/{tool_name}/config": {"GET", "PUT"},
    },
    "memory": {
        "/archives/search": {"GET"},
        "/l0/sessions": {"GET"},
        "/l0/workbench/{session_id}": {"GET"},
        "/l1/events": {"GET"},
        "/l1/events/{event_id}": {"DELETE"},
        "/l1/source-records": {"GET"},
        "/clear": {"DELETE"},
        "/eval/replay": {"POST"},
        "/eval/query": {"POST"},
        "/eval/judge-answer": {"POST"},
        "/eval/finalize-replay": {"POST"},
        "/background/pending": {"GET"},
        "/l2/statistics": {"GET"},
        "/l2/pending": {"GET"},
        "/l2/relations": {"GET"},
        "/l2/assertions": {"GET"},
        "/l2/assertions/{assertion_id}/feedback": {"PATCH"},
        "/l2/chat-changes": {"GET"},
        "/l2/chat-changes/{change_id}/resolve": {"POST"},
        "/l2/reviews": {"GET"},
        "/l2/reviews/{review_id}/resolve": {"POST"},
        "/l2/corrections": {"GET", "POST"},
        "/l2/corrections/{correction_id}/revert": {"POST"},
        "/l2/context-options": {"GET"},
        "/l2/entities": {"GET"},
        "/l2/entities/changes/preview": {"POST"},
        "/l2/entities/changes/apply": {"POST"},
        "/l2/entities/reviews": {"GET"},
        "/l2/entities/reviews/keep": {"POST"},
        "/l2/entities/reviews/keep-batch": {"POST"},
        "/l2/entities/reviews/{review_id}/reject": {"POST"},
        "/l2/entities/identity-audit": {"GET"},
        "/l2/mentions": {"GET"},
        "/l2/snapshots": {"GET"},
        "/l2/conflict-rules": {"GET"},
        "/l2/conflict-rules/{predicate}": {"PUT"},
        "/l2/projection-flush": {"POST"},
        "/l2/retry-failed": {"POST"},
        "/l2/failures": {"GET"},
        "/l2/failures/records": {"GET"},
        "/l2/failures/disposition": {"POST"},
        "/post-turn/retry-failed": {"POST"},
        "/l2/episodes": {"GET"},
        "/l2/episodes/{episode_id}": {"GET", "PATCH"},
        "/l2/episodes/{episode_id}/event-candidates": {"GET"},
        "/l2/episodes/{episode_id}/events": {"POST", "DELETE"},
        "/l2/episodes/{episode_id}/regenerate": {"POST"},
        "/l2/episodes/{episode_id}/merge-candidates": {"GET"},
        "/l2/episodes/{episode_id}/merge": {"POST"},
        "/l2/episodes/{episode_id}/split-preview": {"POST"},
        "/l2/episodes/{episode_id}/split": {"POST"},
        "/l2/episodes/reconsolidate": {"POST"},
        "/l2/consolidation": {"GET", "POST"},
        "/forget/entity": {"POST"},
        "/forget/time-range": {"POST"},
        "/forget/episode": {"POST"},
        "/forget/source/preview": {"POST"},
        "/forget/source": {"POST"},
        "/l3/summaries": {"GET"},
        "/dashboard": {"GET"},
        "/maintenance/tasks": {"GET"},
        "/storage": {"GET"},
        "/history-cache": {"DELETE"},
        "/quality": {"GET"},
        "/statistics": {"GET"},
        "/embeddings/status": {"GET"},
        "/embeddings/rebuild": {"POST"},
        "/embeddings/rebuild/{job_id}": {"GET"},
        "/embeddings/rebuild/{job_id}/cancel": {"POST"},
        "/search": {"POST"},
        "/search/preview": {"POST"},
        "/library": {"GET"},
        "/library/evidence/{event_id}": {"GET"},
        "/procedures": {"GET"},
        "/tom/{entity_id}": {"GET"},
        "/portrait": {"GET"},
        "/portrait/self": {"GET"},
        "/stories": {"GET"},
        "/stories/{summary_id}/review": {"PATCH"},
        "/stories/{summary_id}/evidence": {"GET"},
        "/manual-entries": {"GET", "POST"},
        "/manual-entries/{entry_id}": {"GET", "PATCH", "DELETE"},
        "/manual-entries/{entry_id}/weather": {"DELETE"},
        "/manual-entries/assets": {"POST"},
        "/history-imports/markdown/preview": {"POST"},
        "/history-imports/{job_id}/markdown/append": {"POST"},
        "/history-imports/importers": {"GET"},
        "/history-imports/importers/{plugin_id}/{importer_id}/preview": {"POST"},
        "/history-imports": {"GET"},
        "/history-imports/{job_id}": {"GET", "DELETE"},
        "/history-imports/{job_id}/events": {"GET"},
        "/history-imports/{job_id}/source-preview": {"GET"},
        "/history-imports/{job_id}/selection": {"PATCH"},
        "/history-imports/{job_id}/confirm": {"POST"},
        "/history-imports/{job_id}/resume": {"POST"},
        "/portability/backups": {"POST"},
        "/portability/exports": {"POST"},
        "/portability/restores/inspect": {"POST"},
        "/portability/restores/{candidate_id}/confirm": {"POST"},
        "/portability/restores/{candidate_id}": {"DELETE"},
        "/portability/operations/active": {"GET"},
        "/portability/operations/latest": {"GET"},
        "/portability/operations/{operation_id}": {"GET"},
    },
    "messages": {
        "/confirmation": {"POST"},
        "/session/{session_id}/turn/{turn_id}": {"GET"},
        "/send": {"POST"},
        "/history": {"GET"},
        "/trace": {"GET"},
        "/history/clear": {"POST"},
        "/session/new": {"POST"},
        "/workspaces/recent": {"GET", "POST"},
        "/session/{session_id}": {"GET", "PATCH", "DELETE"},
        "/session/{session_id}/attachments": {"POST"},
        "/session/{session_id}/attachments/{attachment_id}/content": {"GET"},
        "/session/{session_id}/workspace": {"PATCH"},
        "/session/{session_id}/cancel-run": {"POST"},
        "/session/{session_id}/detach-run": {"POST"},
        "/session/{session_id}/message/{message_id}": {"DELETE"},
        "/session/{session_id}/message/{message_id}/label": {"POST"},
        "/sessions": {"GET"},
        "/search": {"GET"},
    },
    "config": {
        "/": {"GET", "PUT"},
        "/template": {"GET"},
        "/preferences/language": {"PUT"},
        "/security-status": {"GET"},
        "/privacy-filter/test": {"POST"},
        "/test": {"POST"},
        "/embedding-preflight": {"POST"},
        "/channels/telegram/test": {"POST"},
        "/onboarding-status": {"GET"},
        "/onboarding-template": {"GET"},
        "/onboarding-draft": {"PUT"},
        "/onboarding-prepare": {"POST"},
        "/onboarding-complete": {"POST"},
    },
    "llm": {
        "/providers/catalog": {"GET", "POST"},
        "/providers/custom-template": {"GET"},
        "/providers/discover-models": {"POST"},
        "/providers/test": {"POST"},
    },
    "skills": {
        "/api/skills/": {"GET"},
    },
    "hooks": {
        "/api/hooks": {"GET"},
        "/api/hooks/": {"GET"},
    },
    "timeline": {
        "/album": {"POST"},
        "/album/review": {"POST"},
        "/album/review/cancel": {"POST"},
        "/album/edition": {"POST"},
        "/album/imports": {"POST"},
        "/keeps": {"POST"},
        "/keeps/read": {"POST"},
        "/reflections": {"POST"},
        "/reflections/read": {"POST"},
        "/reflections/unlink": {"POST"},
        "/seals": {"POST"},
        "/seals/chat": {"POST"},
        "/seals/chat/read": {"POST"},
        "/seals/list": {"POST"},
        "/seals/open": {"POST"},
        "/seals/release": {"POST"},
        "/suggestions": {"GET"},
        "/revisit-feedback": {"POST"},
        "/organization": {"GET", "POST"},
        "/experiences": {"GET"},
        "/experiences/{experience_id}": {"GET", "PATCH"},
        "/experiences/apply": {"POST"},
        "/experiences/{experience_id}/review": {"POST"},
        "/experiences/{experience_id}/cover": {"POST"},
        "/experiences/{experience_id}/evidence": {"GET"},
        "/drafts": {"GET", "POST"},
        "/drafts/{draft_id}": {"GET", "PATCH", "DELETE"},
        "/drafts/{draft_id}/cover": {"POST"},
        "/drafts/{draft_id}/commit": {"POST"},
        "/find": {"POST"},
        "/discover": {"POST"},
        "/events/{event_id}/around": {"GET"},
        "/context": {"POST"},
        "/viewport": {"GET"},
        "/context/{anchor_id}": {"GET"},
        "/standout": {"GET"},
        "/mood-calendar": {"GET"},
        # The route is declared with `:path` so the asset_ref can contain
        # both ":" and "/" (e.g. ``manual-entry-asset://<sha>.jpg``,
        # ``source-object://...``). The gateway's allowlist matches
        # FastAPI's `route.path` string verbatim, so the converter
        # suffix has to be included here too — otherwise the route
        # silently doesn't get mounted on the public router.
        "/asset/{asset_ref:path}": {"GET"},
        "/cover": {"POST"},
    },
    "sources": {
        "/shared": {"GET"},
        "/shared/{connection_id}/{source_id}/records": {"GET"},
        "/shared/{connection_id}/{source_id}/history": {"GET"},
        "/shared/{connection_id}/{source_id}/history/{delivery_id}/retry": {"POST"},
        "/status": {"GET"},
        "/today-summary": {"GET"},
        "/{source_name}/memory-readiness": {"GET"},
        "/{source_name}/sync-history": {"GET"},
        "/{source_name}/sync": {"POST"},
        "/{source_name}/flush-state": {"POST"},
        "/{source_name}/authorize": {"POST"},
    },
    "plugins": {
        "/requests/{operation_id}": {"GET"},
        "/requests/{operation_id}/resolve": {"POST"},
        "/{plugin_id}/connections": {"GET", "POST"},
        "/{plugin_id}/trust": {"POST"},
        "/{plugin_id}/connections/{connection_id}": {"GET", "PATCH", "DELETE"},
        "/{plugin_id}/connections/{connection_id}/clear": {"POST"},
        "": {"GET"},
        "/rescan": {"POST"},
        "/registry": {"GET"},
        "/source-catalog": {"GET"},
        "/updates": {"GET"},
        "/{plugin_id}/update": {"POST"},
        "/{plugin_id}/update/jobs": {"POST"},
        "/install/candidates": {"POST"},
        "/install/candidates/{candidate_id}": {"DELETE"},
        "/install/candidates/{candidate_id}/jobs": {"POST"},
        "/install/registry": {"POST"},
        "/install/registry/plan": {"POST"},
        "/install/registry/jobs": {"POST"},
        "/install/jobs/{job_id}": {"GET"},
        "/{plugin_id}": {"DELETE"},
        "/{plugin_id}/reload": {"POST"},
        "/connections/{connection_id}/settings/resources/{resource_name}": {"GET"},
        "/connections/{connection_id}/settings/actions/{action_id}/start": {"POST"},
        "/connections/{connection_id}/settings/actions/{action_id}/sessions/{session_id}/poll": {
            "POST"
        },
        "/connections/{connection_id}/settings/actions/{action_id}/sessions/{session_id}/cancel": {
            "POST"
        },
    },
    "local_embedding": {
        "/models/{model_id}/download/cancel": {"POST"},
        "/models": {"GET"},
        "/models/{model_id}/download": {"POST"},
        "/models/{model_id}/status": {"GET"},
        "/models/{model_id}": {"DELETE"},
        "/discovered": {"GET"},
    },
    "local_reranker": {
        "/models/{model_id}/download/cancel": {"POST"},
        "/models": {"GET"},
        "/models/{model_id}/download": {"POST"},
        "/models/{model_id}/status": {"GET"},
        "/models/{model_id}": {"DELETE"},
    },
    "personality_config": {
        "/greeting": {"GET"},
        "/adjust": {"POST"},
        "/generate": {"POST"},
        "/generation-intents/resolve": {"POST"},
        "/generation-intents/verify": {"POST"},
        "/generation-jobs": {"POST"},
        "/generation-jobs/{job_id}": {"GET"},
        "/bootstrap/init": {"POST"},
        "/reflections/{persona_id}": {"GET"},
        "/reflections/share": {"POST"},
        "/reflections/{persona_id}/{thought_id}": {"GET", "DELETE"},
    },
    "personality_presets": {
        "/": {"GET"},
        "/avatar/upload": {"POST"},
        "/{preset_id}": {"GET"},
    },
    "personas": {
        "/": {"GET", "POST"},
        "/active": {"GET", "PUT"},
        "/seed-previews": {"GET"},
        "/seed": {"POST"},
        "/{persona_id}": {"GET", "PUT", "DELETE"},
        "/{persona_id}/relationship": {"GET"},
        "/{persona_id}/relationship/norms/{norm_id}": {"DELETE"},
    },
    "background_tasks": {
        "": {"GET"},
        "/{task_id}": {"GET"},
        "/{task_id}/cancel": {"POST"},
        "/{task_id}/retry": {"POST"},
        "/{task_id}/dismiss": {"POST"},
    },
    "metrics": {
        "/llm/usage/summary": {"GET"},
        "/llm/usage/timeseries": {"GET"},
    },
    "schedules": {
        "/executions/recent": {"GET"},
        "/{schedule_id}/executions": {"GET"},
        "": {"GET", "POST"},
        "/activity": {"GET"},
        "/activity/{activity_id}/cancel": {"POST"},
        "/{schedule_id}": {"DELETE", "GET", "PATCH"},
        "/{schedule_id}/run": {"POST"},
    },
    "control": {
        "/settings": {"GET", "PUT"},
        "/sessions/{session_id}/settings": {"GET", "PUT"},
        "/rules": {"GET", "DELETE"},
        "/rules/{rule_id}": {"DELETE"},
        "/permission/{request_id}/respond": {"POST"},
        "/ask/{request_id}/respond": {"POST"},
        "/sessions/{session_id}/plan": {"GET"},
        "/sessions/{session_id}/permissions": {"GET"},
        "/sessions/{session_id}/ask": {"GET"},
    },
    "mcp": {
        "/servers": {"GET", "POST"},
        "/servers/{server_id}": {"PATCH", "DELETE"},
        "/servers/{server_id}/start": {"POST"},
        "/servers/{server_id}/stop": {"POST"},
        "/servers/{server_id}/logs": {"GET"},
        "/resources": {"GET"},
        "/resources/read": {"POST"},
    },
    "commands": {
        "/": {"GET"},
        "/run": {"POST"},
        "/run-skill-as-background": {"POST"},
    },
    "code_agent": {
        "/probe": {"GET"},
        "/rescan": {"POST"},
        "/settings": {"GET", "PATCH"},
        "/settings/reset": {"POST"},
        "/delegations/{session_id}/{delegation_id}": {"GET"},
        "/delegations/{session_id}/{delegation_id}/cancel": {"POST"},
        "/delegations/{session_id}/{delegation_id}/apply": {"POST"},
        "/delegations/{session_id}/{delegation_id}/discard": {"POST"},
    },
    "profile": {
        "/me": {"GET", "PATCH"},
        "/me/refresh": {"POST"},
    },
    "availability": {
        "/availability": {"GET"},
        "/availability/refresh": {"POST"},
    },
    "chat_preview": {
        "/chat/preview": {"POST"},
    },
    "system_suggestions": {
        "/system-suggestions/check": {"POST"},
        "/system-suggestions/dismiss": {"POST"},
        "/system-suggestions/dismissals": {"GET"},
        "/system-suggestions/dismissals/{dedupe_key}": {"DELETE"},
        "/system-suggestions/installable": {"GET"},
    },
    "delivery": {"/events": {"POST"}, "/collector/{connection_id}": {"GET", "POST"}, "/collector/{connection_id}/release": {"POST"}, "/status": {"GET"}, "/retry": {"POST"}, "/discard": {"POST"},
                 "/connections/{connection_id}": {"GET"}},
    "notifications": {
        "/notifications": {"GET"},
        "/notifications/{notification_id}": {"GET"},
        "/notifications/mark-read": {"POST"},
        "/notifications/dismiss-all": {"POST"},
        "/notifications/{notification_id}/dismiss": {"POST"},
        "/notifications/{notification_id}/action": {"POST"},
        "/notifications/{notification_id}/resolve-conflict": {"POST"},
    },
    "channels_bindings": {
        "/endpoints": {"GET"},
        "/delivery-preferences": {"GET", "PUT"},
        "/delivery-status": {"GET"},
        "/bindings": {"GET"},
        "/bindings/{channel_type}/{external_user_id}/auto-approve": {"PUT"},
    },
}


def _iter_api_routes(router: APIRouter):
    """Yield leaf APIRoutes, descending into included sub-routers.

    fastapi <0.137 flattens ``include_router`` routes into ``router.routes`` as
    plain ``APIRoute`` objects. fastapi >=0.137 instead appends one
    ``_IncludedRouter`` wrapper per ``include_router`` call (no ``.path``),
    exposing the child via ``original_router``. Recurse through both shapes so
    route discovery is fastapi-version-agnostic. (magi's public sub-routers carry
    no prefixes, so leaf ``route.path`` already matches the allowlist keys.)
    """
    for route in getattr(router, "routes", ()):  # default () guards non-router nodes
        if isinstance(route, APIRoute):
            yield route
            continue
        nested = getattr(route, "original_router", None)
        if nested is None and hasattr(route, "routes"):
            nested = route
        if nested is not None and nested is not router:
            yield from _iter_api_routes(nested)


@dataclass(frozen=True)
class _RouterRegistrationSpec:
    router_attr: str
    allowlist_key: str
    prefix: str
    tag: str


_ROUTER_REGISTRATION_SPECS: tuple[_RouterRegistrationSpec, ...] = (
    _RouterRegistrationSpec("tts_router", "tts", "/api/speech/tts", "Text to speech"),
    _RouterRegistrationSpec("asr_router", "asr", "/api/speech/asr", "Speech Input"),
    _RouterRegistrationSpec("files_router", "files", "/api/files", "Center Files"),
    _RouterRegistrationSpec("tools_router", "tools", "/api/tools", "Tools"),
    _RouterRegistrationSpec("memory_router", "memory", "/api/memory", "Memory"),
    _RouterRegistrationSpec("user_messages_router", "messages", "/api/messages", "Messages"),
    _RouterRegistrationSpec("config_router", "config", "/api/config", "Config"),
    _RouterRegistrationSpec("llm_router", "llm", "/api/llm", "LLM"),
    _RouterRegistrationSpec(
        "personality_config_router",
        "personality_config",
        "/api/personality",
        "Personality Config",
    ),
    _RouterRegistrationSpec(
        "personality_presets_router",
        "personality_presets",
        "/api/personalities",
        "Personality Presets",
    ),
    _RouterRegistrationSpec("personas_router", "personas", "/api/personas", "Personas"),
    _RouterRegistrationSpec("skills_router", "skills", "", "Skills"),
    _RouterRegistrationSpec("hooks_router", "hooks", "", "Hooks"),
    _RouterRegistrationSpec("sources_router", "sources", "/api/sources", "Sources"),
    _RouterRegistrationSpec("timeline_router", "timeline", "/api/timeline", "Timeline"),
    _RouterRegistrationSpec("plugins_router", "plugins", "/api/plugins", "Plugins"),
    _RouterRegistrationSpec(
        "local_embedding_router",
        "local_embedding",
        "/api/local-embedding",
        "Local Embedding",
    ),
    _RouterRegistrationSpec(
        "local_reranker_router",
        "local_reranker",
        "/api/local-reranker",
        "Local Reranker",
    ),
    _RouterRegistrationSpec(
        "background_tasks_router",
        "background_tasks",
        "/api/background-tasks",
        "Background Tasks",
    ),
    _RouterRegistrationSpec("metrics_router", "metrics", "/api/metrics", "Metrics"),
    _RouterRegistrationSpec("schedules_router", "schedules", "/api/schedules", "Schedules"),
    _RouterRegistrationSpec("control_router", "control", "/api/control", "Control"),
    _RouterRegistrationSpec("mcp_router", "mcp", "/api/mcp", "MCP"),
    _RouterRegistrationSpec("commands_router", "commands", "/api/commands", "Commands"),
    _RouterRegistrationSpec("code_agent_router", "code_agent", "/api/code_agent", "CodeAgent"),
    _RouterRegistrationSpec("profile_router", "profile", "/api/profile", "Profile"),
    _RouterRegistrationSpec("personal_tasks_router", "personal_tasks", "/api/personal-tasks", "Personal Tasks"),
    _RouterRegistrationSpec("availability_router", "availability", "/api", "Availability"),
    _RouterRegistrationSpec("chat_preview_router", "chat_preview", "/api", "Chat Preview"),
    _RouterRegistrationSpec(
        "system_suggestions_router",
        "system_suggestions",
        "/api",
        "System Suggestions",
    ),
    _RouterRegistrationSpec("notifications_router", "notifications", "/api", "Notifications"),
    _RouterRegistrationSpec("delivery_router", "delivery", "/api/delivery", "Background Delivery"),
    _RouterRegistrationSpec(
        "channels_bindings_router",
        "channels_bindings",
        "/api/channels",
        "Channels",
    ),
)


def _build_public_router(
    source_router: APIRouter, allowed_routes: Mapping[str, Set[str]]
) -> APIRouter:
    """Create a filtered router that only exposes approved product endpoints."""
    public_routes = []
    for route in _iter_api_routes(source_router):
        allowed_methods = allowed_routes.get(route.path)
        if not allowed_methods:
            continue
        route_methods = {
            method for method in (route.methods or set()) if method not in {"HEAD", "OPTIONS"}
        }
        if route_methods & set(allowed_methods):
            public_routes.append(route)
    return APIRouter(routes=public_routes)


def register_api_routes(app: FastAPI) -> None:
    """Register all product-facing API routes."""
    router_module = _public_router_module()
    for registration in _ROUTER_REGISTRATION_SPECS:
        _include_public_router(app, registration, router_module)


def _include_public_router(
    app: FastAPI,
    registration: _RouterRegistrationSpec,
    router_module: Any,
) -> None:
    source_router = getattr(router_module, registration.router_attr)
    app.include_router(
        _build_public_router(
            source_router,
            _PUBLIC_ROUTE_METHODS[registration.allowlist_key],
        ),
        prefix=registration.prefix,
        tags=[registration.tag],
    )


def _public_router_module() -> Any:
    from . import routers

    return routers
