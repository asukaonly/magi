"""Authenticated, bounded WAV transcription and model management."""

from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, Header, Path, Request
from fastapi.routing import APIRoute
from starlette.responses import JSONResponse
from magi_plugin_sdk.audio import MAX_AUDIO_BYTES, MAX_AUDIO_SECONDS

from ...speech.asr.contracts import (
    ASRError, ASRJob, ASRModel, ASRModels, ASRStatus, CHANNELS, REQUEST_ID_PATTERN, SAMPLE_RATE_HZ,
)
from ...speech.asr.service import get_asr_service


class ASRRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                _identity(request)
                return await handler(request)
            except ASRError as exc:
                return JSONResponse(
                    {"success": False, "error_code": exc.code, "message": exc.code},
                    status_code=exc.status,
                )

        return handle


asr_router = APIRouter(route_class=ASRRoute)


def _identity(request: Request) -> str:
    peer = request.headers.get("x-magi-client-id")
    if not peer:
        raise ASRError("client_auth_required", 401)
    epoch = request.headers.get("x-magi-data-epoch")
    if not epoch or epoch != os.environ.get("MAGI_DATA_EPOCH"):
        raise ASRError("runtime_changed", 409)
    return peer


RequestID = Annotated[str, Path(pattern=REQUEST_ID_PATTERN)]
Runtime = Annotated[str, Header(alias="x-magi-asr-runtime", min_length=1)]
Revision = Annotated[str, Header(alias="x-magi-asr-config", min_length=1)]
# ASRRoute authenticates this header before FastAPI parameter validation.
_EPOCH_HEADER = {
    "parameters": [{
        "in": "header", "name": "x-magi-data-epoch", "required": True,
        "schema": {"type": "string", "minLength": 1},
    }],
}


@asr_router.get("/status", response_model=ASRStatus, openapi_extra=_EPOCH_HEADER)
async def status() -> ASRStatus:
    return await get_asr_service().status()


@asr_router.post(
    "/transcriptions/{request_id}",
    response_model=ASRJob,
    status_code=202,
    openapi_extra={
        **_EPOCH_HEADER,
        # Keep streaming admission: FastAPI must not buffer an unbounded body.
        "requestBody": {
            "required": True,
            "content": {"audio/wav": {"schema": {
                "type": "string", "format": "binary", "maxLength": MAX_AUDIO_BYTES,
                "x-max-duration-seconds": MAX_AUDIO_SECONDS, "x-sample-rate-hz": SAMPLE_RATE_HZ,
                "x-channels": CHANNELS, "x-encoding": "pcm-s16le",
            }}},
        },
    },
)
async def transcribe(request_id: RequestID, request: Request, runtime: Runtime, config: Revision) -> ASRJob:
    service = get_asr_service()
    service.check_runtime(runtime)
    if request.headers.get("content-type", "").split(";", 1)[0] != "audio/wav":
        raise ASRError("invalid_audio", 415)
    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
            raise ASRError("audio_too_large", 413)
        audio.extend(chunk)
    return await service.submit(
        _identity(request), runtime, request_id, bytes(audio), config_revision=config,
    )


# Receipt reads and cancellation remain valid after a configuration change.
@asr_router.get("/transcriptions/{request_id}", response_model=ASRJob, openapi_extra=_EPOCH_HEADER)
async def get_transcription(request_id: RequestID, request: Request, runtime: Runtime, _config: Revision) -> ASRJob:
    return get_asr_service().get(_identity(request), runtime, request_id)


@asr_router.post("/transcriptions/{request_id}/cancel", response_model=ASRJob, openapi_extra=_EPOCH_HEADER)
async def cancel_transcription(request_id: RequestID, request: Request, runtime: Runtime, _config: Revision) -> ASRJob:
    return get_asr_service().cancel(_identity(request), runtime, request_id)


@asr_router.get("/models", response_model=ASRModels)
async def models() -> ASRModels:
    service = get_asr_service()
    return ASRModels(models=await service.models.snapshot(service.config().speech.asr.local_model_id))


@asr_router.post("/models/{model_id}/download", response_model=ASRModel)
async def download_model(model_id: str) -> ASRModel:
    service = get_asr_service()
    model = service.models.get(model_id)
    async with service.admission:
        if service.local_in_use(model_id):
            raise ASRError("model_in_use", 409)
        return await model.download(service.config().network.proxy_url())


@asr_router.post("/models/{model_id}/download/cancel", response_model=ASRModel)
async def cancel_download(model_id: str) -> ASRModel:
    return await get_asr_service().models.get(model_id).cancel()


@asr_router.delete("/models/{model_id}", response_model=ASRModel)
async def delete_model(model_id: str) -> ASRModel:
    service = get_asr_service()
    model = service.models.get(model_id)
    async with service.admission:
        settings = service.config().speech.asr
        if service.local_in_use(model_id) or (
            settings.enabled and settings.mode == "local" and settings.local_model_id == model_id
        ):
            raise ASRError("model_in_use", 409)
        if not service.local_in_use() and service.local.model_id == model_id:
            service.local.unload()
        return await model.delete()
