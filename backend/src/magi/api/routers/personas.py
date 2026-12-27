"""Persona registry API routes.

Provides UUID-keyed CRUD, active persona management, and seed previews.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError

from ...core.async_cleanup import finish_cleanup
from ...core.logger import get_logger
from ...identity.defaults import CANONICAL_LOCAL_USER, canonicalize_user_id
from ...personality.authoring import IncompletePersonaError, require_persona_minimum
from ...personality.communication import ConversationLanguage
from ...personality.growth_memory import GrowthMemoryEngine
from ...personality.persona_repository import PersonaConflictError, PersonaRecord, PersonaRepository
from ...personality.reference_research.models import ReferenceDossier
from ... import i18n as core_i18n
from ...personality.persona_seed import list_seed_previews, seed_builtin_personas
from ...personality.turn_planner import resolve_closeness_stage
from ...utils.runtime import get_runtime_paths
from ..services.personality_generation.reference_guard import (
    ReferenceGenerationError,
    ensure_public_reference_boundaries,
)
from .personality_config_schemas import PersonalityConfigModel

logger = get_logger(__name__)

personas_router = APIRouter()
_ACTIVE_PERSONA_SWITCH_LOCK = asyncio.Lock()


# ---- response models ----

class PersonaSummaryModel(BaseModel):
    persona_id: str
    name: str
    slug: str
    locale: str
    avatar_path: str = ""
    group_name: str = "general"
    sort_order: int = 0
    is_builtin: bool = False
    seed_slug: Optional[str] = None
    description: str = ""
    deleted_at: Optional[float] = None


class PersonaDetailModel(BaseModel):
    default_name: str
    has_translations: bool
    persona_id: str
    name: str
    slug: str
    locale: str
    config: dict
    avatar_path: str = ""
    group_name: str = "general"
    sort_order: int = 0
    is_builtin: bool = False
    seed_slug: Optional[str] = None
    created_at: float = 0
    updated_at: float = 0
    deleted_at: Optional[float] = None
    reference_dossier: Optional[ReferenceDossier] = None


class PersonaListResponse(BaseModel):
    success: bool = True
    data: list[PersonaSummaryModel] = Field(default_factory=list)


class PersonaDetailResponse(BaseModel):
    success: bool = True
    data: Optional[PersonaDetailModel] = None


def _detail(record: PersonaRecord, reference_dossier: ReferenceDossier | None) -> PersonaDetailResponse:
    return PersonaDetailResponse(
        data=PersonaDetailModel(
            persona_id=record.persona_id,
            name=record.name,
            default_name=record.default_name,
            has_translations=len(record.source_names) > 1,
            slug=record.slug,
            locale=record.locale,
            config=record.config.to_dict(),
            avatar_path=record.avatar_path,
            group_name=record.group_name,
            sort_order=record.sort_order,
            is_builtin=record.is_builtin,
            seed_slug=record.seed_slug,
            created_at=record.created_at,
            updated_at=record.updated_at,
            deleted_at=record.deleted_at,
            reference_dossier=reference_dossier,
        ),
    )


_RegistryOrder = Annotated[int, Field(strict=True, ge=-(2**63), le=2**63 - 1)]


class _RegistryMetadata(BaseModel):
    group: str = "general"
    order: _RegistryOrder = 0


class _AuthoredPersonaConfig(PersonalityConfigModel):
    # These values become typed registry columns alongside the editable content.
    meta: _RegistryMetadata = Field(default_factory=_RegistryMetadata)


class PersonaCreateRequest(BaseModel):
    persona_id: Optional[UUID] = None
    config_json: str
    locale: str = "en"
    slug: Optional[str] = None
    reference_dossier: Optional[ReferenceDossier] = None


class PersonaUpdateRequest(BaseModel):
    presentation_locale: Literal["zh", "en"] | None = None
    expected_updated_at: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    name: Optional[str] = None
    config_json: Optional[str] = None
    slug: Optional[str] = None
    avatar_path: Optional[str] = None
    sort_order: _RegistryOrder | None = None
    reference_dossier: Optional[ReferenceDossier] = None


class ActivePersonaRequest(BaseModel):
    persona_id: str


class ActivePersonaResponse(BaseModel):
    success: bool = True
    persona_id: Optional[str] = None


class SeedPreviewResponse(BaseModel):
    success: bool = True
    data: list[dict] = Field(default_factory=list)


class SeedResponse(BaseModel):
    success: bool = True
    created_ids: list[str] = Field(default_factory=list)


class RelationshipNormModel(BaseModel):
    norm_id: str
    category: str
    content: str
    evidence_text: str = ""
    confidence: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0


class PersonaRelationshipSummaryModel(BaseModel):
    persona_id: str
    stage: str = "initial"
    total_interactions: int = 0
    active_days: int = 0
    turning_point_reached: bool = False
    norms: list[RelationshipNormModel] = Field(default_factory=list)


class PersonaRelationshipResponse(BaseModel):
    success: bool = True
    data: PersonaRelationshipSummaryModel


class DeleteNormResponse(BaseModel):
    success: bool = True
    deleted: bool = False


# ---- helpers ----

def _get_repo() -> PersonaRepository:
    return PersonaRepository(str(get_runtime_paths().persona_registry_db_path))


def _request_language(request: Request) -> str | None:
    return request.headers.get("Accept-Language") or None


async def _restore_previous_persona(
    repo: PersonaRepository,
    previous_record: PersonaRecord | None,
    memory: Any | None,
) -> None:
    """Compensate a failed live persona switch back to its previous state."""
    from ...personality.active_persona import (
        clear_active_persona,
        set_current_personality,
    )

    rollback_errors: list[str] = []
    try:
        if previous_record is None:
            await repo.clear_active()
        else:
            await repo.set_active(previous_record.persona_id)
    except Exception as exc:
        rollback_errors.append(f"registry: {exc}")

    try:
        if previous_record is None:
            clear_active_persona()
        else:
            set_current_personality(previous_record.slug, config=previous_record.config)
    except Exception as exc:
        rollback_errors.append(f"cache: {exc}")

    if memory is not None and previous_record is not None:
        try:
            await memory.reload_personality(
                previous_record.slug,
                personality_config=previous_record.config,
                persona_id=previous_record.persona_id,
            )
        except Exception as exc:
            rollback_errors.append(f"live memory: {exc}")

    if rollback_errors:
        logger.error(
            "Failed to fully restore previous persona state: %s",
            "; ".join(rollback_errors),
        )


async def _restore_previous_persona_safely(
    repo: PersonaRepository,
    previous_record: PersonaRecord | None,
    memory: Any | None,
) -> None:
    """Finish compensation even if the request is cancelled while restoring."""
    restore_task = asyncio.create_task(
        _restore_previous_persona(repo, previous_record, memory)
    )
    cancelled_while_restoring = False
    while not restore_task.done():
        try:
            await asyncio.shield(restore_task)
        except asyncio.CancelledError:
            cancelled_while_restoring = True
    try:
        restore_task.result()
    except Exception:
        logger.exception("Unexpected error while restoring a persona switch")
    if cancelled_while_restoring:
        raise asyncio.CancelledError


# ---- endpoints ----

def _validate_authoring_payload(request: Request, data: object) -> dict[str, Any]:
    try:
        config = _AuthoredPersonaConfig.model_validate(data, strict=True)
        validated = config.model_dump(exclude_unset=True)
        require_persona_minimum(validated)
        return validated
    except (ValidationError, IncompletePersonaError) as exc:
        raise HTTPException(
            status_code=422,
            detail=core_i18n.t(
                "personality.personas.errors.incomplete_config",
                language=_request_language(request),
                fallback="The persona configuration is incomplete or invalid.",
            ),
        ) from exc


def _validate_authored_config(request: Request, config_json: str, name: str | None = None) -> dict[str, Any]:
    try:
        data = json.loads(config_json)
    except json.JSONDecodeError:
        raise HTTPException(
            status_code=400,
            detail=core_i18n.t(
                "personality.personas.errors.invalid_config_json",
                language=_request_language(request),
                fallback="Invalid config_json",
            ),
        ) from None
    if name is not None and isinstance(data, dict):
        data["name"] = name
    return _validate_authoring_payload(request, data)


def _validate_linked_identity(data: dict[str, Any], dossier: ReferenceDossier | None) -> None:
    try:
        ensure_public_reference_boundaries(data, dossier.canonical_identity if dossier else None)
    except ReferenceGenerationError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc), "error_code": exc.code}) from exc


@personas_router.get("/", response_model=PersonaListResponse)
async def list_personas(include_deleted: bool = False):
    """List all registered personas."""
    repo = _get_repo()
    await repo.init()
    summaries = await repo.list_all(include_deleted=include_deleted, locale=ConversationLanguage.configured().locale)
    return PersonaListResponse(
        data=[PersonaSummaryModel(**asdict(s)) for s in summaries],
    )


@personas_router.get("/active", response_model=ActivePersonaResponse)
async def get_active_persona():
    """Return the active persona ID."""
    repo = _get_repo()
    await repo.init()
    active_id = await repo.get_active_id()
    return ActivePersonaResponse(persona_id=active_id)


@personas_router.put("/active", response_model=ActivePersonaResponse)
async def set_active_persona(request: Request, payload: ActivePersonaRequest):
    """Switch the active persona and reload agent personality state."""
    repo = _get_repo()
    await repo.init()
    async with _ACTIVE_PERSONA_SWITCH_LOCK:
        previous_id = await repo.get_active_id()
        previous_record = await repo.get(previous_id) if previous_id is not None else None
        try:
            record = await repo.get(payload.persona_id)
        except KeyError:
            raise HTTPException(
                status_code=404,
                detail=core_i18n.t(
                    "personality.personas.errors.not_found",
                    language=_request_language(request),
                    fallback="Persona not found",
                ),
            ) from None

        _validate_authoring_payload(request, record.config.to_dict())
        memory = None
        try:
            await repo.set_active(payload.persona_id)

            from ...personality.active_persona import set_current_personality
            from magi.core.runtime_bindings import get_optional_agent_runtime
            from ...agent.runtime import TaskAgentType

            set_current_personality(record.slug, config=record.config)
            runtime = get_optional_agent_runtime()
            if runtime is not None:
                manager = runtime.get_task_agent_manager()
                chat_agent = await manager.ensure_agent(TaskAgentType.CHAT, "default")
                memory = getattr(chat_agent, "memory", None)
                if memory is None:
                    raise RuntimeError("Chat agent memory is unavailable")
                await memory.reload_personality(
                    record.slug,
                    personality_config=record.config,
                    persona_id=record.persona_id,
                )
        except asyncio.CancelledError:
            await _restore_previous_persona_safely(repo, previous_record, memory)
            raise
        except Exception as exc:
            logger.warning("Failed to activate persona, restoring previous state: %s", exc)
            await _restore_previous_persona_safely(repo, previous_record, memory)
            raise HTTPException(
                status_code=503,
                detail=core_i18n.t(
                    "personality.personas.errors.activation_failed",
                    language=_request_language(request),
                    fallback="Failed to activate persona",
                ),
            ) from exc

        return ActivePersonaResponse(persona_id=payload.persona_id)


@personas_router.get("/seed-previews", response_model=SeedPreviewResponse)
async def get_seed_previews(locale: Literal["zh", "en"] = "en"):
    """Return lightweight previews of available seed personas."""
    previews = await list_seed_previews(locale)
    return SeedPreviewResponse(data=previews)


@personas_router.post("/seed", response_model=SeedResponse)
async def seed_personas(locale: Literal["zh", "en"] = "en"):
    """Seed builtin personas from bundled presets (idempotent)."""
    repo = _get_repo()
    await repo.init()
    created_ids = await seed_builtin_personas(repo, locale)
    return SeedResponse(created_ids=created_ids)


@personas_router.post("/", response_model=PersonaDetailResponse, status_code=201)
async def create_persona(request: Request, payload: PersonaCreateRequest):
    """Create a new custom persona."""
    repo = _get_repo()
    await repo.init()
    data = _validate_authored_config(request, payload.config_json)
    _validate_linked_identity(data, payload.reference_dossier)
    try:
        persona_id = await repo.create(
            config_json=payload.config_json,
            locale=payload.locale,
            slug=payload.slug,
            persona_id=str(payload.persona_id) if payload.persona_id is not None else None,
            reference_dossier_json=(
                payload.reference_dossier.model_dump_json()
                if payload.reference_dossier is not None
                else None
            ),
        )
    except PersonaConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record, reference_dossier = await repo.get_snapshot(persona_id)
    return _detail(record, reference_dossier)


@personas_router.get("/{persona_id}", response_model=PersonaDetailResponse)
async def get_persona(request: Request, persona_id: str, include_deleted: bool = False):
    """Get full persona detail by ID."""
    repo = _get_repo()
    await repo.init()
    try:
        record, reference_dossier = await repo.get_snapshot(persona_id, include_deleted=include_deleted)
        record = record.for_locale(ConversationLanguage.configured().locale)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=core_i18n.t(
                "personality.personas.errors.not_found",
                language=_request_language(request),
                fallback="Persona not found",
            ),
        ) from None
    return _detail(record, reference_dossier)


async def _update_persona_snapshot(
    repo: PersonaRepository, persona_id: str, payload: PersonaUpdateRequest, data: dict[str, Any] | None,
) -> tuple[PersonaRecord, ReferenceDossier | None]:
    from ...agent.runtime import TaskAgentType
    from ...core.runtime_bindings import get_optional_agent_runtime
    from ...personality.active_persona import set_current_personality

    presentation_locale = payload.presentation_locale or ConversationLanguage.configured().locale
    async with _ACTIVE_PERSONA_SWITCH_LOCK:
        active = await repo.get_active_id() == persona_id
        memory = None
        refresh_started = False

        async def refresh(record: PersonaRecord) -> None:
            nonlocal refresh_started
            refresh_started = True
            if memory is not None:
                await memory.reload_personality(
                    record.slug, personality_config=record.config, persona_id=record.persona_id,
                )
            set_current_personality(record.slug, config=record.config)

        async def restore_committed() -> None:
            committed = await repo.get(persona_id)
            await refresh(committed)

        try:
            needs_review = data is not None or payload.name is not None or payload.reference_dossier is not None
            if active or needs_review:
                current, linked = await repo.get_snapshot(persona_id)
                if current.updated_at != payload.expected_updated_at:
                    raise PersonaConflictError("Persona changed; reload its current snapshot")
                if "reference_dossier" in payload.model_fields_set:
                    linked = payload.reference_dossier
                if linked is not None and needs_review:
                    proposed = data if data is not None else current.config.to_dict()
                    if payload.name is not None:
                        proposed["name"] = payload.name
                    _validate_linked_identity(proposed, linked)
            if active:
                runtime = get_optional_agent_runtime()
                if runtime is not None:
                    manager = runtime.get_task_agent_manager()
                    agent = await manager.ensure_agent(TaskAgentType.CHAT, "default")
                    memory = getattr(agent, "memory", None)
                    if memory is None:
                        raise RuntimeError("Chat agent memory is unavailable")

            record, dossier = await repo.update(
                persona_id, name=payload.name, config_json=payload.config_json,
                slug=payload.slug, avatar_path=payload.avatar_path, sort_order=payload.sort_order,
                reference_dossier=payload.reference_dossier, expected_updated_at=payload.expected_updated_at,
                clear_reference_dossier="reference_dossier" in payload.model_fields_set and payload.reference_dossier is None,
                presentation_locale=presentation_locale, before_commit=refresh if active else None,
            )
            return record.for_locale(presentation_locale), dossier
        except (PersonaConflictError, KeyError):
            if not refresh_started:
                raise
            await finish_cleanup(restore_committed())
            raise RuntimeError("Failed to refresh the active persona") from None
        except (Exception, asyncio.CancelledError):
            if refresh_started:
                await finish_cleanup(restore_committed())
            raise


@personas_router.put("/{persona_id}", response_model=PersonaDetailResponse)
async def update_persona(request: Request, persona_id: str, payload: PersonaUpdateRequest):
    """Update mutable fields of an existing persona."""
    if payload.expected_updated_at is None:
        raise HTTPException(status_code=428, detail="Persona snapshot version is required")
    data = None
    if payload.config_json is not None:
        data = _validate_authored_config(request, payload.config_json, payload.name)
    elif payload.name is not None and not payload.name.strip():
        raise HTTPException(
            status_code=422,
            detail=core_i18n.t(
                "personality.personas.errors.incomplete_config",
                language=_request_language(request),
                fallback="Persona name cannot be empty",
            ),
        )
    repo = _get_repo()
    await repo.init()
    try:
        record, reference_dossier = await _update_persona_snapshot(repo, persona_id, payload, data)
    except HTTPException:
        raise
    except PersonaConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=core_i18n.t(
                "personality.personas.errors.not_found",
                language=_request_language(request),
                fallback="Persona not found",
            ),
        ) from None
    except Exception as exc:
        logger.exception("Could not save persona %s", persona_id)
        raise HTTPException(status_code=503, detail=core_i18n.t(
            "personality.personas.errors.save_failed", language=_request_language(request),
            fallback="Failed to save persona. Your draft can be retried.",
        )) from exc
    return _detail(record, reference_dossier)


@personas_router.delete("/{persona_id}")
async def delete_persona(
    request: Request, persona_id: str,
    expected_updated_at: float | None = Query(default=None, ge=0, allow_inf_nan=False),
):
    """Delete a persona (cannot delete the active one)."""
    if expected_updated_at is None:
        raise HTTPException(status_code=428, detail="Persona snapshot version is required")
    repo = _get_repo()
    await repo.init()
    try:
        await repo.delete(persona_id, expected_updated_at=expected_updated_at)
    except PersonaConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=core_i18n.t(
                "personality.personas.errors.not_found",
                language=_request_language(request),
                fallback="Persona not found",
            ),
        ) from None
    except ValueError:
        raise HTTPException(
            status_code=409,
            detail=core_i18n.t(
                "personality.personas.errors.cannot_delete_active",
                language=_request_language(request),
                fallback="Cannot delete the currently active persona",
            ),
        ) from None
    return {"success": True}


@personas_router.get("/{persona_id}/relationship", response_model=PersonaRelationshipResponse)
async def get_persona_relationship(
    request: Request,
    persona_id: str,
    user_id: str = Query(default=str(CANONICAL_LOCAL_USER)),
):
    """Return closeness stage, interaction stats, and dynamic shared norms for a persona."""
    repo = _get_repo()
    await repo.init()
    try:
        record = await repo.get(persona_id)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=core_i18n.t(
                "personality.personas.errors.not_found",
                language=_request_language(request),
                fallback="Persona not found",
            ),
        ) from None

    uid = str(canonicalize_user_id(user_id))
    growth_db_path = get_runtime_paths().growth_db_path
    if not growth_db_path.exists():
        return PersonaRelationshipResponse(
            data=PersonaRelationshipSummaryModel(persona_id=record.persona_id),
        )

    growth = GrowthMemoryEngine(str(growth_db_path), persona_id=record.persona_id)
    relationship = await growth.get_relationship(uid)
    milestones = await growth.get_milestones(limit=200, user_id=uid)
    norms = await growth.list_norms(uid)

    rel_dict = asdict(relationship) if relationship is not None else {}
    milestone_dicts = [asdict(m) for m in milestones]
    record = record.for_locale(ConversationLanguage.configured().locale)
    closeness_growth = getattr(record.config, "closeness_growth", None)
    has_turning_point = bool(
        (getattr(closeness_growth, "turning_point", "") or "").strip()
    )
    stage, active_days, turning_point_reached = resolve_closeness_stage(
        rel_dict,
        milestone_dicts,
        has_turning_point=has_turning_point,
    )
    total_interactions = int(rel_dict.get("total_interactions", 0) or 0)
    return PersonaRelationshipResponse(
        data=PersonaRelationshipSummaryModel(
            persona_id=record.persona_id,
            stage=stage,
            total_interactions=total_interactions,
            active_days=active_days,
            turning_point_reached=turning_point_reached,
            norms=[RelationshipNormModel(**asdict(item)) for item in norms],
        ),
    )


@personas_router.delete(
    "/{persona_id}/relationship/norms/{norm_id}",
    response_model=DeleteNormResponse,
)
async def delete_persona_relationship_norm(
    request: Request,
    persona_id: str,
    norm_id: str,
    user_id: str = Query(default=str(CANONICAL_LOCAL_USER)),
):
    """Delete one user-visible dynamic relationship norm for a persona."""
    repo = _get_repo()
    await repo.init()
    try:
        record = await repo.get(persona_id)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=core_i18n.t(
                "personality.personas.errors.not_found",
                language=_request_language(request),
                fallback="Persona not found",
            ),
        ) from None

    uid = str(canonicalize_user_id(user_id))
    growth_db_path = get_runtime_paths().growth_db_path
    if not growth_db_path.exists():
        return DeleteNormResponse(success=True, deleted=False)

    growth = GrowthMemoryEngine(str(growth_db_path), persona_id=record.persona_id)
    deleted = await growth.delete_norm(uid, norm_id)
    return DeleteNormResponse(success=True, deleted=deleted)
