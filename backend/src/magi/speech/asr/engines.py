"""Managed local recognizers and OpenAI file-transcription adapters."""

from __future__ import annotations

import io
import json
import wave
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx

from ...config.models import AppConfig, effective_service_api_key, effective_service_base_url
from .catalog import CATALOG
from .contracts import ASRError, TranscriptResult

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


def _bounded_segments(samples: NDArray[np.float32]) -> Iterator[NDArray[np.float32]]:
    """Keep autoregressive inputs bounded and split near a quiet audio frame.

    Whisper's native decoder truncates inputs at about 30 seconds. Use at most
    25 seconds per call, choosing a quiet 20 ms frame in the final five seconds.
    Slices are contiguous so every sample is covered exactly once. The same
    bound keeps Qwen's audio prompt and generated text within its KV budget.
    """
    import numpy as np

    limit, search, frame = 25 * 16000, 5 * 16000, 320
    offset = 0
    while len(samples) - offset > limit:
        start = offset + limit - search
        energy = np.mean(samples[start : offset + limit].reshape(-1, frame) ** 2, axis=1)
        # Prefer the latest quiet frame when energies tie.
        quiet = len(energy) - 1 - int(np.argmin(energy[::-1]))
        end = start + quiet * frame + frame // 2
        yield samples[offset:end]
        offset = end
    if offset < len(samples):
        yield samples[offset:]


@dataclass(frozen=True)
class ASROptions:
    mode: str
    model: str
    language: str
    endpoint: str = ""
    api_key: str = field(default="", repr=False)
    provider_name: str | None = None
    timeout: int = 90
    proxy_url: str | None = field(default=None, repr=False)


def resolve_options(config: AppConfig) -> ASROptions:
    settings = config.speech.asr
    if not settings.enabled:
        raise ASRError("asr_disabled", 409)
    if settings.mode == "local":
        if settings.local_model_id not in CATALOG:
            raise ASRError("unknown_model", 422)
        if settings.language != "auto":
            raise ASRError("language_unsupported", 422)
        return ASROptions("local", settings.local_model_id, "auto")
    provider = config.llm.providers.get(settings.provider_id)
    if provider is None or not provider.enabled or not provider.services.asr.enabled:
        raise ASRError("provider_not_configured", 409)
    service = provider.services.asr
    endpoint = effective_service_base_url(provider, service).rstrip("/")
    if not endpoint and provider.provider_type.value == "openai":
        endpoint = "https://api.openai.com/v1"
    url = urlsplit(endpoint)
    if (
        url.scheme not in {"https", "http"}
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ASRError("provider_not_configured", 409)
    if not service.model or not service.model.strip():
        raise ASRError("provider_not_configured", 409)
    return ASROptions(
        "remote",
        service.model.strip(),
        settings.language,
        endpoint + "/audio/transcriptions",
        effective_service_api_key(provider, service),
        provider.display_name,
        service.timeout,
        config.network.proxy_url(),
    )


class LocalASREngine:
    """One recognizer, called serially by its owning service."""

    def __init__(self) -> None:
        self.recognizer = None
        self.model_id: str | None = None

    def unload(self) -> None:
        self.recognizer = None
        self.model_id = None

    def transcribe(self, audio: bytes, directory: Path, options: ASROptions) -> TranscriptResult:
        import numpy as np

        try:
            import sherpa_onnx
        except ImportError as exc:
            raise ASRError("runtime_unavailable", 503) from exc
        if self.model_id != options.model:
            self.unload()
        if self.recognizer is None:
            model = CATALOG[options.model]
            if model.family == "sense_voice":
                self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(directory / model.model_file),
                    tokens=str(directory / "tokens.txt"),
                    num_threads=2,
                    language="auto",
                    use_itn=True,
                    provider="cpu",
                )
            elif model.family == "qwen3_asr":
                self.recognizer = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
                    conv_frontend=str(directory / "conv_frontend.onnx"),
                    encoder=str(directory / model.model_file),
                    decoder=str(directory / "decoder.int8.onnx"),
                    tokenizer=str(directory / "tokenizer"),
                    num_threads=2,
                    max_total_len=1024,
                    max_new_tokens=512,
                    provider="cpu",
                )
            elif model.family == "whisper":
                self.recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
                    encoder=str(directory / model.model_file),
                    decoder=str(directory / "turbo-decoder.int8.onnx"),
                    tokens=str(directory / "turbo-tokens.txt"),
                    language="",
                    task="transcribe",
                    num_threads=2,
                    provider="cpu",
                )
            elif model.family == "paraformer":
                self.recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
                    paraformer=str(directory / model.model_file),
                    tokens=str(directory / "tokens.txt"),
                    num_threads=2,
                    sample_rate=16000,
                    feature_dim=80,
                    decoding_method="greedy_search",
                    debug=False,
                    provider="cpu",
                )
            else:
                raise ASRError("unknown_model", 422)
            self.model_id = options.model
        with wave.open(io.BytesIO(audio), "rb") as source:
            samples = (
                np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").astype(
                    np.float32
                )
                / 32768
            )
        if not np.any(samples):
            return TranscriptResult(text="", no_speech=True, engine="local", model=options.model)
        segments = (
            _bounded_segments(samples)
            if CATALOG[options.model].family in {"qwen3_asr", "whisper"}
            else (samples,)
        )
        texts = []
        for segment in segments:
            if not np.any(segment):
                continue
            stream = self.recognizer.create_stream()
            stream.accept_waveform(16000, segment)
            self.recognizer.decode_stream(stream)
            text = stream.result.text.strip()
            if text:
                texts.append(text)
        text = " ".join(texts)
        return TranscriptResult(text=text, no_speech=not text, engine="local", model=options.model)


async def remote_transcribe(audio: bytes, options: ASROptions) -> TranscriptResult:
    headers = {"Authorization": f"Bearer {options.api_key}"} if options.api_key else {}
    fields = {"model": options.model, "response_format": "json"}
    if options.language != "auto":
        fields["language"] = options.language
    try:
        # No redirects or retries: neither credentials nor paid requests are replayed.
        async with httpx.AsyncClient(
            timeout=options.timeout,
            follow_redirects=False,
            proxy=options.proxy_url,
            trust_env=False,
        ) as client:
            async with client.stream(
                "POST",
                options.endpoint,
                headers=headers,
                data=fields,
                files={"file": ("recording.wav", audio, "audio/wav")},
            ) as response:
                if response.status_code in (401, 403):
                    raise ASRError("provider_auth_failed", 502)
                if response.status_code == 429:
                    raise ASRError("provider_busy", 503)
                if response.status_code >= 300:
                    raise ASRError("provider_rejected", 502)
                body = bytearray()
                async for chunk in response.aiter_bytes(8192):
                    body.extend(chunk)
                    if len(body) > 128 * 1024:
                        raise ASRError("provider_invalid_response", 502)
        value = json.loads(body)
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("text"), str)
            or len(value["text"]) > 16000
        ):
            raise ASRError("provider_invalid_response", 502)
        text = value["text"].strip()
        language = value.get("language")
        if language is not None and (not isinstance(language, str) or len(language) > 128):
            raise ASRError("provider_invalid_response", 502)
        return TranscriptResult(
            text=text, language=language, no_speech=not text, engine="remote", model=options.model
        )
    except httpx.TimeoutException as exc:
        raise ASRError("provider_timeout", 504) from exc
    except httpx.HTTPError as exc:
        raise ASRError("provider_unavailable", 502) from exc
    except (ValueError, UnicodeError) as exc:
        raise ASRError("provider_invalid_response", 502) from exc
