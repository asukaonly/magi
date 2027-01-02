"""Choose provider output controls and validate the completed answer locally."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from jsonschema import Draft202012Validator
from referencing import Registry

from ..config.models import ThinkingDepth

if TYPE_CHECKING:
    from .provider_bridge.models import ProviderUsage


class InvalidStructuredOutput(ValueError):
    """A completed reply violated the requested contract. Keep billed usage only."""

    def __init__(self, usage: ProviderUsage | None, *, blank: bool = False) -> None:
        super().__init__("Model response does not match the requested JSON object")
        self.usage = usage
        self.blank = blank


def object_schema(**properties: dict[str, Any]) -> dict[str, Any]:
    """Build a closed object with every named property required."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _reject_constant(value: str) -> None:
    raise ValueError("Non-finite JSON number")


def _finite_float(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("Non-finite JSON number")
    return value


def parse_json_object(text: str) -> dict[str, Any]:
    """Read a single JSON object with finite numbers, including after domain repair."""
    value = json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float)
    if not isinstance(value, dict):
        raise ValueError("AI returned JSON that is not an object")
    return value


@dataclass(frozen=True, slots=True)
class JsonContract:
    """Explicitly allow domain repair of optional fields after local validation."""

    requested: dict[str, Any]
    accepted: dict[str, Any]


@dataclass(frozen=True, slots=True)
class JsonOutput:
    """Provider fields and local constraints derived from the same host-owned schema."""

    prompt: str
    options: dict[str, Any]
    validator: Draft202012Validator | None

    def validate(self, content: str, usage: ProviderUsage | None) -> None:
        """Reject invalid answers without including private values in exceptions or traces."""
        if not content or not content.strip():
            raise InvalidStructuredOutput(usage, blank=True)
        try:
            value = parse_json_object(content)
        except (TypeError, ValueError, RecursionError):
            raise InvalidStructuredOutput(usage) from None
        if self.validator is not None and not self.validator.is_valid(value):
            raise InvalidStructuredOutput(usage)


def _schema_supported(provider: str, model: str, *, messages_api: bool) -> bool:
    if messages_api:
        return model.startswith(("claude-sonnet-5-", "claude-opus-5-", "claude-fable-5-", "claude-haiku-5-",
                                 "claude-sonnet-4-6", "claude-opus-4-6", "claude-opus-4-7"))
    if provider == "openai":
        return model.startswith(("gpt-6", "gpt-5", "gpt-4.1", "gpt-4o", "o3", "o4-mini"))
    if provider == "kimi":
        return model.startswith(("kimi-k3.1", "kimi-k3.2"))
    if provider == "gemini":
        return model.startswith(("gemini-3.", "gemini-4-")) or model == "gemini-helium"
    if provider == "grok":
        return model in {"grok-4.7", "grok-4.3"}
    if provider == "dashscope":
        return model.startswith(("qwen4-max", "qwen3.7-plus", "qwen3.7-max", "qwen3.8-flash", "qwen3.8-max"))
    return False


def _object_supported(provider: str, model: str, depth: ThinkingDepth) -> bool:
    if provider == "minimax" or model.startswith("minimax-"):
        return model == "minimax-m4"
    if provider == "dashscope":
        if model.startswith(("glm-5.4", "glm-5.3", "kimi-k2.")):
            return False
        if model.startswith(("qwen3.5", "qwen3.6", "glm-5")):
            return depth is ThinkingDepth.NONE
    return True


def prepare_json_output(
    llm: Any, prompt: str, *, messages_api: bool, enabled: bool,
    schema: dict[str, Any] | JsonContract | None, depth: ThinkingDepth,
) -> JsonOutput | None:
    """Resolve the format before cache marking, dispatch and usage attribution."""
    if not enabled and schema is None:
        return None
    provider = str(getattr(llm, "provider_name", "")).lower()
    model = str(getattr(llm, "model_name", "")).lower()
    plugin = getattr(llm, "is_plugin_provider", False) is True
    validator = None
    options: dict[str, Any] = {}
    if schema is not None:
        if isinstance(schema, JsonContract):
            accepted = schema.accepted
            schema = schema.requested
            Draft202012Validator.check_schema(accepted)
        else:
            accepted = schema
        if schema.get("type") != "object" or accepted.get("type") != "object":
            raise ValueError("Structured output requires an object schema")
        Draft202012Validator.check_schema(schema)
        # A contract may reference local definitions but never load remote resources.
        validator = Draft202012Validator(accepted, registry=Registry())
        if not plugin and _schema_supported(provider, model, messages_api=messages_api):
            if messages_api:
                options = {"output_config": {"format": {"type": "json_schema", "schema": schema}}}
            else:
                options = {"response_format": {"type": "json_schema", "json_schema": {
                    "name": "result", "strict": True, "schema": schema,
                }}}
            return JsonOutput(prompt, options, validator)

    instruction = "Return exactly one JSON object with no Markdown or surrounding text."
    if schema is not None:
        instruction += " Follow this JSON Schema.\n" + json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    if not plugin and not messages_api and _object_supported(provider, model, depth):
        options["response_format"] = {"type": "json_object"}
    if schema is None and "json" in prompt.lower():
        return JsonOutput(prompt, options, validator)
    return JsonOutput(f"{prompt}\n\n{instruction}" if prompt else instruction, options, validator)
