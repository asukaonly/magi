"""Plugin installation and uninstallation routes."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import BinaryIO

from fastapi import APIRouter, HTTPException, UploadFile, status

from ... import i18n as core_i18n
from ...core.async_cleanup import finish_cleanup
from ...plugins.operation_execution import (
    run_plugin_archive_operation,
    run_plugin_lifecycle_operation,
    run_plugin_preparation_operation,
)
from ...plugins.dependency_installation import (
    DependencyInstallResourceLimitError,
    PluginInstallWorkflowTimeoutError,
)
from ...plugins.install_candidates import (
    PluginInstallCandidateCapacityError,
    PluginInstallCandidateClaimedError,
    PluginInstallCandidateDigestMismatchError,
    PluginInstallCandidateNotFoundError,
    get_plugin_install_candidate_store,
)
from ...plugins.install_admission import (
    PluginInstallCapacityError,
    PluginInstallConflictError,
)
from ...plugins.install_types import PluginInstallRollbackError
from ...plugins.install_service import (
    DirectLibraryInstallError,
    PluginDependencyConflictError,
    PluginPackageConflictError,
    PluginPackageNotInstalled,
    PluginRegistryEntryNotFound,
    PluginRegistrySourceConflictError,
    PluginRegistrySnapshotMismatchError,
    PluginInstallApprovalMismatchError,
)
from ...plugins.package_files import InvalidPluginArchiveError
from .plugins_common import (
    _plugin_install_service,
    _require_plugin_manager,
    _serialize_package,
    _try_plugin_manager,
)
from .plugins_install_jobs import (
    PluginInstallJobCapacityError,
    PluginInstallJobConflictError,
    plugin_install_jobs,
    require_plugin_install_job,
)
from .plugins_schemas import (
    PluginInstallCandidateApprovalRequest,
    PluginInstallCandidateResponse,
    PluginInstallJobSnapshot,
    PluginInstallRequest,
    PluginInstallPlanRequest,
    PluginInstallPlanResponse,
    PluginManifestResponse,
    PluginPackageResponse,
)

plugins_install_router = APIRouter()
logger = logging.getLogger(__name__)

MAX_PLUGIN_ARCHIVE_UPLOAD_BYTES = 8 * 1024 * 1024
PLUGIN_UPLOAD_CHUNK_BYTES = 64 * 1024


class _PluginArchiveUploadTooLargeError(ValueError):
    """Raised when an uploaded archive exceeds the route's compressed-size limit."""


def _archive_suffix(filename: str) -> str | None:
    name = filename.lower()
    if name.endswith(".tar.gz") or name.endswith(".tgz"):
        return ".tar.gz"
    if name.endswith(".zip"):
        return ".zip"
    return None


def _display_filename(filename: str) -> str:
    normalized = filename.replace("\\", "/")
    return (normalized.rsplit("/", 1)[-1].strip() or "plugin-archive")[:255]


def _write_candidate_archive(source: BinaryIO, archive_path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total_bytes = 0
    with archive_path.open("xb") as handle:
        archive_path.chmod(0o600)
        while chunk := source.read(PLUGIN_UPLOAD_CHUNK_BYTES):
            total_bytes += len(chunk)
            if total_bytes > MAX_PLUGIN_ARCHIVE_UPLOAD_BYTES:
                raise _PluginArchiveUploadTooLargeError
            digest.update(chunk)
            handle.write(chunk)
    if total_bytes == 0:
        raise InvalidPluginArchiveError("Plugin archive is empty")
    return digest.hexdigest(), total_bytes


def _candidate_manifest_response(manifest) -> PluginManifestResponse:
    return PluginManifestResponse(
        protocol_version=manifest.protocol_version,
        min_sdk_version=manifest.min_sdk_version,
        device_collectors=manifest.device_collectors,
        execution_mode=manifest.execution_mode,
        settings_fields=[{**item.model_dump(), **({"default": ""} if item.type == "secret" else {})} for item in manifest.settings_fields],
        activation_flow=manifest.activation_flow.model_dump() if manifest.activation_flow else None,
        settings_actions=[item.model_dump() for item in manifest.settings_actions],
        settings_resources=[item.model_dump() for item in manifest.settings_resources],
        settings_ui_blocks=[item.model_dump() for item in manifest.settings_ui_blocks],
        plugin_id=manifest.plugin_id,
        name=manifest.name,
        version=manifest.version,
        description=manifest.description,
        author=manifest.author,
        icon=manifest.icon,
        display_group=manifest.display_group,
        official=False,
        contribution_types=[item.value for item in manifest.contribution_types],
        source="external",
        plugin_dir="",
        manifest_path="",
        capabilities=manifest.capabilities,
        consented_capabilities=None,
    )


@plugins_install_router.post(
    "/install/candidates",
    response_model=PluginInstallCandidateResponse,
)
async def create_plugin_install_candidate(file: UploadFile):
    """Stage and inspect one archive for later single-use installation approval."""

    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=core_i18n.t("plugins.errors.filename_required", fallback="Filename required"),
        )
    suffix = _archive_suffix(file.filename)
    if suffix is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=core_i18n.t(
                "plugins.errors.archive_extension_invalid",
                fallback="Archive must be .tar.gz, .tgz, or .zip",
            ),
        )

    filename = _display_filename(file.filename)
    pending_id: str | None = None
    try:
        store = await asyncio.to_thread(get_plugin_install_candidate_store)

        def reserve() -> tuple[str, Path]:
            nonlocal pending_id
            pending_id, path = store.reserve_archive(suffix)
            return pending_id, path

        # A cancelled request still owns any reservation its worker just created.
        candidate_id, archive_path = await finish_cleanup(asyncio.to_thread(reserve))
        archive_sha256, total_bytes = await run_plugin_preparation_operation(
            lambda: _write_candidate_archive(file.file, archive_path)
        )
        await finish_cleanup(file.close())
        manager = _require_plugin_manager()
        inspection = await run_plugin_archive_operation(
            lambda: manager.inspect_plugin_archive(archive_path)
        )
        manifest = inspection.manifest
        if manifest.kind == "library":
            raise DirectLibraryInstallError(
                "Library components cannot be installed directly from an archive"
            )
        if await run_plugin_lifecycle_operation(lambda: manager.get_package(manifest.plugin_id)) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=core_i18n.t(
                    "plugins.errors.sideload_already_installed",
                    fallback="A plugin with this id is already installed",
                ),
            )
        candidate = await asyncio.to_thread(
            store.register,
            candidate_id=candidate_id,
            archive_path=archive_path,
            original_filename=filename,
            archive_sha256=archive_sha256,
            package_sha256=inspection.package_sha256,
            manifest=manifest,
        )
        pending_id = None
    except _PluginArchiveUploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=core_i18n.t(
                "plugins.errors.archive_too_large",
                fallback="The plugin archive is too large",
            ),
        ) from exc
    except PluginInstallCandidateCapacityError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=core_i18n.t(
                "plugins.errors.install_candidate_capacity",
                fallback="Too many plugin packages are already waiting for confirmation",
            ),
        ) from exc
    except InvalidPluginArchiveError as exc:
        logger.warning(
            "Plugin candidate rejected because the archive is invalid",
            extra={"upload_filename": filename, "error": str(exc)},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=core_i18n.t(
                "plugins.errors.archive_invalid",
                fallback="The uploaded file is not a valid plugin archive",
            ),
        ) from exc
    except PluginDependencyConflictError as exc:
        logger.warning(
            "Plugin candidate rejected because package dependencies require registry provenance",
            extra={"upload_filename": filename, "error": str(exc)},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=core_i18n.t(
                "plugins.errors.sideload_dependencies_unsupported",
                fallback=(
                    "Plugins with shared package dependencies must be installed "
                    "from the marketplace"
                ),
            ),
        ) from exc
    except (DirectLibraryInstallError, ValueError) as exc:
        logger.warning(
            "Plugin candidate rejected during manifest validation",
            extra={"upload_filename": filename, "error": str(exc)},
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    finally:
        try:
            if pending_id is not None:
                await finish_cleanup(asyncio.to_thread(store.discard, pending_id))
        finally:
            if not file.file.closed:
                await finish_cleanup(file.close())

    logger.info(
        "Plugin install candidate created",
        extra={
            "candidate_id": candidate.candidate_id,
            "upload_filename": filename,
            "archive_sha256": candidate.archive_sha256,
            "package_sha256": candidate.package_sha256,
            "bytes": total_bytes,
        },
    )
    return PluginInstallCandidateResponse(
        candidate_id=candidate.candidate_id,
        archive_sha256=candidate.archive_sha256,
        package_sha256=candidate.package_sha256,
        expires_at_ms=int(candidate.expires_at * 1000),
        manifest=_candidate_manifest_response(candidate.manifest),
    )


@plugins_install_router.delete("/install/candidates/{candidate_id}")
def discard_plugin_install_candidate(candidate_id: str) -> dict[str, str]:
    """Discard one unclaimed plugin install candidate."""

    store = get_plugin_install_candidate_store()
    try:
        store.get(candidate_id)
        store.discard(candidate_id)
    except PluginInstallCandidateNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=core_i18n.t(
                "plugins.errors.install_candidate_not_found",
                fallback="Plugin install candidate not found or expired",
            ),
        ) from exc
    except PluginInstallCandidateClaimedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=core_i18n.t(
                "plugins.errors.install_candidate_claimed",
                fallback="Plugin installation has already started",
            ),
        ) from exc
    return {"status": "ok", "candidate_id": candidate_id}


@plugins_install_router.post(
    "/install/candidates/{candidate_id}/jobs",
    response_model=PluginInstallJobSnapshot,
)
async def start_plugin_candidate_install_job(
    candidate_id: str,
    request: PluginInstallCandidateApprovalRequest,
):
    """Start one install job for the exact archive the user inspected."""

    try:
        return await plugin_install_jobs.start_candidate_install(
            candidate_id,
            expected_sha256=request.expected_sha256,
        )
    except PluginInstallJobCapacityError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=core_i18n.t(
                "plugins.errors.install_job_capacity",
                fallback="Too many plugin installations are already active",
            ),
        ) from exc
    except PluginInstallJobConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=core_i18n.t(
                "plugins.errors.install_job_conflict",
                fallback="This plugin already has an active installation",
            ),
        ) from exc
    except PluginInstallCandidateNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=core_i18n.t(
                "plugins.errors.install_candidate_not_found",
                fallback="Plugin install candidate not found or expired",
            ),
        ) from exc
    except PluginInstallCandidateClaimedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=core_i18n.t(
                "plugins.errors.install_candidate_claimed",
                fallback="Plugin installation has already started",
            ),
        ) from exc
    except PluginInstallCandidateDigestMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=core_i18n.t(
                "plugins.errors.install_candidate_mismatch",
                fallback="The approved plugin package no longer matches the inspected package",
            ),
        ) from exc


@plugins_install_router.post("/install/registry/plan", response_model=PluginInstallPlanResponse)
async def plan_plugin_registry_install(request: PluginInstallPlanRequest):
    """Inspect every package change before installation consent."""
    service = _plugin_install_service(_require_plugin_manager())
    try:
        plan = await service.plan_registry_install(request.plugin_id, update=request.update)
        return PluginInstallPlanResponse.model_validate(plan.to_dict())
    except (PluginRegistryEntryNotFound, PluginPackageNotInstalled) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": str(exc), "error_code": "PLUGIN_INSTALL_PLAN_BLOCKED"},
        ) from exc


@plugins_install_router.post("/install/registry", response_model=PluginPackageResponse)
async def install_plugin_from_registry(request: PluginInstallRequest):
    """Clone and install a plugin from the remote registry."""
    manager = _try_plugin_manager()
    install_service = _plugin_install_service(manager)

    try:
        logger.info(
            "Plugin registry install requested",
            extra={"plugin_id": request.plugin_id},
        )
        install_result = await install_service.install_from_registry(
            request.plugin_id,
            expected_fingerprint=request.plan_fingerprint,
        )
        logger.info(
            "Plugin registry install completed",
            extra={
                "plugin_id": request.plugin_id,
                "auto_installed_deps": install_result.extra_installed,
            },
        )
        return await run_plugin_lifecycle_operation(
            lambda: _serialize_package(install_result.target_state)
        )
    except PluginRegistryEntryNotFound as exc:
        logger.warning("Plugin registry entry not found", extra={"plugin_id": request.plugin_id})
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=core_i18n.t(
                "plugins.errors.not_found_in_registry", fallback="Plugin not found in registry"
            ),
        ) from exc
    except DirectLibraryInstallError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=core_i18n.t(
                "plugins.errors.library_not_directly_installable",
                fallback=str(exc),
            ),
        ) from exc
    except PluginInstallCapacityError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=core_i18n.t(
                "plugins.errors.install_job_capacity",
                fallback="Too many plugin installations are already active",
            ),
        ) from exc
    except PluginInstallConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=core_i18n.t(
                "plugins.errors.install_job_conflict",
                fallback="This plugin already has an active installation",
            ),
        ) from exc
    except PluginInstallApprovalMismatchError as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": str(exc), "error_code": "PLUGIN_INSTALL_PLAN_CHANGED"},
        ) from exc
    except PluginRegistrySnapshotMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": core_i18n.t(
                    "plugins.errors.registry_changed",
                    fallback="Marketplace information changed. Review it again before continuing.",
                ),
                "error_code": "PLUGIN_REGISTRY_CHANGED",
            },
        ) from exc
    except PluginDependencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=core_i18n.t(
                "plugins.errors.dependency_conflict",
                fallback=str(exc),
            ),
        ) from exc
    except (PluginPackageConflictError, PluginRegistrySourceConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=core_i18n.t(
                "plugins.errors.package_source_conflict",
                fallback=str(exc),
            ),
        ) from exc
    except PluginInstallWorkflowTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail={
                "message": core_i18n.t(
                    "plugins.errors.install_timeout",
                    fallback="Plugin installation took too long and was stopped",
                ),
                "error_code": "PLUGIN_INSTALL_TIMEOUT",
            },
        ) from exc
    except DependencyInstallResourceLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": core_i18n.t(
                    "plugins.errors.install_resource_limit",
                    fallback="Plugin installation exceeded the allowed resource limit",
                ),
                "error_code": "PLUGIN_INSTALL_RESOURCE_LIMIT",
            },
        ) from exc
    except ValueError as exc:
        logger.warning(
            "Plugin registry install rejected",
            extra={"plugin_id": request.plugin_id, "error": str(exc)},
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except PluginInstallRollbackError as exc:
        raise HTTPException(
            status_code=500,
            detail={"message": str(exc), "error_code": "PLUGIN_INSTALL_ROLLBACK_FAILED"},
        ) from exc
    except RuntimeError as exc:
        logger.exception(
            "Plugin registry install failed",
            extra={"plugin_id": request.plugin_id, "error": str(exc)},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        ) from exc
    except Exception as exc:
        logger.exception(
            "Plugin registry install failed unexpectedly",
            extra={"plugin_id": request.plugin_id, "error": str(exc)},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        ) from exc


@plugins_install_router.post("/install/registry/jobs", response_model=PluginInstallJobSnapshot)
async def start_plugin_registry_install_job(request: PluginInstallRequest):
    """Start a background plugin install job from the remote registry."""
    try:
        return await plugin_install_jobs.start_registry_install(
            request.plugin_id,
            expected_fingerprint=request.plan_fingerprint,
        )
    except PluginInstallJobCapacityError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=core_i18n.t(
                "plugins.errors.install_job_capacity",
                fallback="Too many plugin installations are already active",
            ),
        ) from exc
    except PluginInstallJobConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=core_i18n.t(
                "plugins.errors.install_job_conflict",
                fallback="This plugin already has an active installation",
            ),
        ) from exc
    except PluginInstallApprovalMismatchError as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": str(exc), "error_code": "PLUGIN_INSTALL_PLAN_CHANGED"},
        ) from exc
    except PluginRegistrySnapshotMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": core_i18n.t(
                    "plugins.errors.registry_changed",
                    fallback="Marketplace information changed. Review it again before continuing.",
                ),
                "error_code": "PLUGIN_REGISTRY_CHANGED",
            },
        ) from exc


@plugins_install_router.get("/install/jobs/{job_id}", response_model=PluginInstallJobSnapshot)
async def get_plugin_install_job(job_id: str):
    """Return current status, progress, and logs for a plugin install job."""
    return require_plugin_install_job(job_id)


@plugins_install_router.delete("/{plugin_id}", status_code=status.HTTP_200_OK)
async def uninstall_plugin(plugin_id: str):
    """Uninstall a user-installed plugin."""
    manager = _require_plugin_manager()
    install_service = _plugin_install_service(manager)
    try:
        await run_plugin_lifecycle_operation(lambda: install_service.uninstall(plugin_id))
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"status": "ok", "plugin_id": plugin_id}


__all__ = [
    "plan_plugin_registry_install",
    "create_plugin_install_candidate",
    "discard_plugin_install_candidate",
    "install_plugin_from_registry",
    "get_plugin_install_job",
    "plugins_install_router",
    "start_plugin_candidate_install_job",
    "start_plugin_registry_install_job",
    "uninstall_plugin",
]
