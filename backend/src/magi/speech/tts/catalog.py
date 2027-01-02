"""Small, explicit speech capability catalog shared by validation and settings."""

from urllib.parse import urlsplit

from magi.config.loader import get_llm_provider_registry_file
from magi.config.llm_registry import build_default_llm_provider_registry, load_llm_provider_registry
from magi.config.models import AppConfig, LLMProviderSettings

from .contracts import TTSModelChoice, TTSModelRetirement, VoiceInfo
from .models import MODEL_NAMES, REMOTE_VOICES, TTSModelStore, local_voices, MLX_MODELS, VOX_ID, NANO_ID, QWEN_ID, MOSS_ID


def endpoint(provider: LLMProviderSettings) -> str:
    service = provider.services.tts
    defaults = {"minimax": "https://api.minimax.io/v1", "dashscope": "https://dashscope.aliyuncs.com/api/v1"}
    return service.base_url or defaults.get(service.protocol) or provider.base_url or (
        "https://api.openai.com/v1" if provider.provider_type == "openai" else "")


def remote_voices(base_url: str, model: str) -> list[str]:
    """A compatible endpoint does not imply OpenAI's model or voice catalog."""
    if urlsplit(base_url).hostname != "api.openai.com":
        return []
    if model == "gpt-realtime-2.1-mini":
        return ["marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse"]
    if model == "gpt-4o-mini-tts":
        return list(REMOTE_VOICES)
    if model in {"tts-1", "tts-1-hd"}:
        return [voice for voice in REMOTE_VOICES if voice not in {"ballad", "verse", "marin", "cedar"}]
    return []


def provider_models(provider_id: str, provider: LLMProviderSettings) -> list[TTSModelChoice]:
    common = {"engine": "remote", "runtime": "remote", "provider_id": provider_id, "provider_name": provider.display_name or provider_id}
    protocol = provider.services.tts.protocol
    if protocol == "minimax":
        voices = [VoiceInfo(id="Chinese (Mandarin)_Lyrical_Voice", language="zh", name="Lyrical Voice"),
                  VoiceInfo(id="Chinese (Mandarin)_HK_Flight_Attendant", language="zh", name="HK Flight Attendant"),
                  VoiceInfo(id="English_Graceful_Lady", language="en", name="Graceful Lady")]
        return [TTSModelChoice(**common, model_id=model, name=model, voices=voices,
                              custom_voice=True, speed_min=0.5, speed_max=2,
                              emotions=["happy", "sad", "angry", "fearful", "disgusted", "surprised", "calm"])
                for model in ("speech-2.8-hd", "speech-2.8-turbo")]
    if protocol == "dashscope":
        current = [TTSModelChoice(**common, model_id=model, name=model,
                                 voices=[VoiceInfo(id="longanhuan_v3.1", language="zh", name="Anhuan")],
                                 custom_voice=True, instructions=True, speed_min=0.5, speed_max=2)
                   for model in ("qwen-audio-3.1-tts-flash", "qwen-audio-3.1-tts-plus")]
        return current + [TTSModelChoice(**common, model_id=model, name=model,
                              voices=[VoiceInfo(id="Cherry", language="zh", name="Cherry")],
                              custom_voice=True, instructions=model == "qwen3-tts-instruct-flash")
                for model in ("qwen3-tts-flash", "qwen3-tts-instruct-flash")]
    if protocol == "openai" and urlsplit(endpoint(provider)).hostname == "api.openai.com":
        retirement = TTSModelRetirement(shutdown_date="2027-01-06", replacement="gpt-realtime-2.1-mini")
        return [TTSModelChoice(**common, model_id=model, name=model,
                              voices=[VoiceInfo(id=voice, language="multilingual", name=voice.title())
                                      for voice in remote_voices(endpoint(provider), model)],
                              retirement=None if model == retirement.replacement else retirement,
                              speed_min=0.25, speed_max=1.5 if model == "gpt-realtime-2.1-mini" else 4,
                              instructions=model in {"gpt-4o-mini-tts", "gpt-realtime-2.1-mini"})
                for model in ("gpt-realtime-2.1-mini", "gpt-4o-mini-tts", "tts-1", "tts-1-hd")]
    # Only the basic WAV protocol is promised for user-supplied compatible endpoints.
    return [TTSModelChoice(**common, model_id="", name="", voices=[], custom_model=True,
                          custom_voice=True, speed_min=0.5, speed_max=2)]


def choices(config: AppConfig, models: TTSModelStore) -> list[TTSModelChoice]:
    result = [TTSModelChoice(engine="local", model_id=model_id, name=name,
                            voices=local_voices(model_id), **local_capabilities(model_id),
                            download_bytes=sum(item["size"] for item in models.get(model_id).manifest()["files"]),
                            status=models.get(model_id).snapshot())
              for model_id, name in MODEL_NAMES.items()]
    remote = [(key, provider) for key, provider in config.llm.providers.items()
              if provider.enabled and provider.services.tts.enabled]
    if remote:
        registry = load_llm_provider_registry(get_llm_provider_registry_file(), fallback=build_default_llm_provider_registry())
        presets = {provider.id: {model.id for model in provider.audio_generation_models
                                 if provider.recommended_models is None or model.id in provider.recommended_models}
                   for provider in registry.providers}
        selection = config.speech.tts
        for key, provider in remote:
            allowed = presets.get(provider.services.tts.protocol, set())
            result.extend(model for model in provider_models(key, provider)
                          if model.custom_model or model.model_id in allowed or
                          (key == selection.provider_id and model.model_id == selection.remote_model))
    return result


def local_capabilities(model_id: str) -> dict:
    if model_id not in MLX_MODELS:
        return {"speed_min": 0.5, "speed_max": 2}
    return {"runtime": "mlx", "recommended": model_id in {VOX_ID, NANO_ID},
            "experimental": model_id == NANO_ID, "seed": True,
            "voice_description": model_id in {VOX_ID, QWEN_ID},
            "reference_audio": "required" if model_id == NANO_ID else "optional" if model_id in {VOX_ID, MOSS_ID} else "none",
            "companion_model": model_id in {NANO_ID, MOSS_ID}}
