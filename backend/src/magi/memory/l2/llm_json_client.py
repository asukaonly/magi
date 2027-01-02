"""JSON-mode LLM client helpers for L2 prompt services."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Optional, Protocol, cast

from ...config.models import ThinkingDepth
from ...core.logger import get_logger
from ...core.model_priority import LLMRequestPriority
from ...llm import (
    LLMProviderBridge,
    LLMScenario,
    ModelContextProfile,
    ProviderResponse,
    ScenarioLLMPool,
)
from ...llm.background_budget import BackgroundBudgetExceededError, get_background_llm_budget_guard
from ...llm.error_classifier import ClassifiedError, classify_exception, is_rate_limit_exception
from ...llm.provider_bridge import ModelDispatchRejected
from ...llm.structured_output import InvalidStructuredOutput, JsonContract
from .model_egress import RecipientSnapshot, bound_recipient
from .pipeline.model_window import ProjectionDispatchContended, check_projection_dispatch

logger = get_logger("magi.memory.l2.llm_service")
_JSON_OUTPUT_LIMIT = 32_768
_RATE_LIMIT_BACKOFF_SECONDS = (1.0, 2.0, 4.0)
_JSON_FORMAT_RETRY_SUFFIX = """

## Output correction
Your previous response was not a valid JSON object. Return exactly one valid JSON object that matches the requested schema. Do not use Markdown fences, prose, comments, or trailing text.
"""


class L2LLMJsonError(RuntimeError):
    """Base error for L2 JSON-mode model calls."""

    retryable = False


class L2LLMUnavailableError(L2LLMJsonError):
    """Raised when an L2 model call has no configured adapter."""


class L2LLMBudgetExceededError(BackgroundBudgetExceededError, L2LLMJsonError):
    """Raised when a background L2 model call is deferred by the daily token budget."""

    retryable = True


class L2LLMCallError(L2LLMJsonError):
    """Raised when the provider call fails after transport retries."""

    def __init__(
        self,
        *,
        request_kind: str,
        classification: ClassifiedError,
        cause_type: str,
        request_id: str,
    ) -> None:
        self.retryable = classification.retryable
        self.error_kind = classification.kind
        self.status_code = classification.status_code
        self.cause_type = cause_type
        self.request_id = request_id
        # Persist actionable diagnostics without copying provider payloads or credentials.
        super().__init__(
            f"L2 LLM call failed for {request_kind} "
            f"(kind={classification.kind.value}, status={classification.status_code}, "
            f"cause={cause_type}, retryable={self.retryable}, request_id={request_id})"
        )


class L2InvalidJsonResponseError(L2LLMJsonError):
    """Raised when the provider repeatedly returns an invalid JSON object."""

    def __init__(self, message: str, *, issues: list[str] | None = None) -> None:
        super().__init__(message)
        self.issues = list(issues or [])


@dataclass(slots=True)
class _L2JsonCall:
    system_prompt: str
    prompt: str
    request_kind: str
    turn_id: str | None
    session_id: str | None
    scenario: LLMScenario
    thinking_depth: ThinkingDepth | None
    priority: LLMRequestPriority
    output_limit: int | None = None
    json_schema: dict[str, Any] | JsonContract | None = None
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    before_dispatch: Callable[[], Awaitable[None]] | None = None


@dataclass(slots=True)
class _L2JsonTarget:
    adapter: Any
    provider_bridge: LLMProviderBridge

    @property
    def max_output_tokens(self) -> int:
        """Apply the extraction budget to the model bound to this request."""
        profile: ModelContextProfile | None = getattr(self.adapter, "model_context", None)
        capacity: int | None = profile.max_output_tokens if profile is not None else None
        return min(_JSON_OUTPUT_LIMIT, capacity) if capacity is not None else _JSON_OUTPUT_LIMIT


class _L2LLMJsonClientHostProtocol(Protocol):
    _scenario_llm_pool: ScenarioLLMPool | None


class L2LLMJsonClientMixin:
    """Shared JSON-mode LLM execution and retry helpers."""

    async def _generate_json(
        self,
        *,
        system_prompt: str,
        prompt: str,
        request_kind: str,
        turn_id: str | None = None,
        session_id: str | None = None,
        log_context: dict[str, Any] | None = None,
        scenario: LLMScenario = LLMScenario.AUXILIARY,
        thinking_depth: ThinkingDepth | None = ThinkingDepth.NONE,
        priority: LLMRequestPriority | str | int | None = None,
        json_schema: dict[str, Any] | JsonContract | None = None,
        required_fields: dict[str, type] | None = None,
        contract_normalizer: Callable[[dict[str, Any]], list[str]] | None = None,
        contract_validator: Callable[[dict[str, Any]], list[str]] | None = None,
        source_records: Sequence[Mapping[str, Any]] = (),
        check_sources: Callable[[], Awaitable[None]] | None = None,
        output_limit: int | None = None,
    ) -> dict[str, Any]:
        if output_limit is not None and output_limit < 1:
            raise ValueError("Invalid JSON response budget")
        call = _L2JsonCall(
            system_prompt=system_prompt,
            prompt=prompt,
            request_kind=request_kind,
            turn_id=turn_id,
            session_id=session_id,
            scenario=scenario,
            thinking_depth=thinking_depth,
            output_limit=output_limit,
            json_schema=json_schema,
            priority=(
                LLMRequestPriority.coerce(priority)
                if priority is not None
                else LLMRequestPriority.LOW
            ),
        )
        budget = await get_background_llm_budget_guard().check(call.request_kind)
        if not budget.allowed:
            raise L2LLMBudgetExceededError(budget)
        target = self._get_json_target(call)
        if target is None:
            raise L2LLMUnavailableError(
                f"No L2 LLM adapter is available for {call.request_kind}"
            )
        recipient = bound_recipient(self)
        snapshot = (
            recipient.snapshot if recipient and recipient.target and recipient.target[0] is target.adapter
            else RecipientSnapshot.capture(target.adapter)
        )

        async def before_dispatch() -> None:
            try:
                await check_projection_dispatch()
                if check_sources is not None:
                    await check_sources()
                snapshot.check(target.adapter, self._get_adapter(scenario=scenario))
                # A separate reviewer still receives a draft derived from the bound sources.
                if recipient and recipient.target and snapshot is not recipient.snapshot:
                    recipient.snapshot.check(recipient.target[0], self._get_adapter(scenario=recipient.scenario))
            except Exception as exc:
                raise ModelDispatchRejected("Projection dispatch rejected") from exc

        call.before_dispatch = before_dispatch
        policy = snapshot.policy
        safe_prompt = policy.prepare_text(call.prompt)
        if recipient and recipient.policy.is_local and not policy.is_local:
            # A local draft can repeat any source field, including a restricted alias or credential.
            if any(policy.prepare_record(row) != row for row in source_records):
                safe_prompt = None
        if safe_prompt is None:
            return {key: value_type() for key, value_type in (required_fields or {}).items()}
        call.prompt = safe_prompt
        context = self._json_log_context(call, target=target, log_context=log_context)
        started_at = time.perf_counter()
        validation_issues: list[str] = []
        try:
            response = await self._call_json_with_retries(
                call=call,
                target=target,
                context=context,
                started_at=started_at,
            )
            completion_context = self._log_json_completion(context, response, started_at)
            return self._parse_json_response(
                response.content,
                completion_context,
                required_fields=required_fields,
                contract_normalizer=contract_normalizer,
                contract_validator=contract_validator,
            )
        except L2InvalidJsonResponseError as exc:
            validation_issues = exc.issues
            logger.info("L2 LLM JSON format retry scheduled", **context)

        correction_suffix = _JSON_FORMAT_RETRY_SUFFIX
        if validation_issues:
            correction_suffix += "\nValidation problems:\n" + "\n".join(
                f"- {issue}" for issue in validation_issues[:20]
            )
        retry_call = replace(
            call,
            prompt=f"{call.prompt}\n\n{correction_suffix}",
        )
        safe_retry = policy.prepare_text(retry_call.prompt)
        if safe_retry is None:
            return {key: value_type() for key, value_type in (required_fields or {}).items()}
        retry_call.prompt = safe_retry
        retry_context = dict(context)
        retry_context.update(
            {
                "json_format_retry": True,
                "system_prompt_char_count": len(retry_call.system_prompt),
                "prompt_char_count": len(retry_call.prompt),
            }
        )
        retry_started_at = time.perf_counter()
        retry_response = await self._call_json_with_retries(
            call=retry_call,
            target=target,
            context=retry_context,
            started_at=retry_started_at,
        )
        retry_completion_context = self._log_json_completion(
            retry_context,
            retry_response,
            retry_started_at,
        )
        return self._parse_json_response(
            retry_response.content,
            retry_completion_context,
            required_fields=required_fields,
            contract_normalizer=contract_normalizer,
            contract_validator=contract_validator,
        )

    def _get_json_target(self, call: _L2JsonCall) -> _L2JsonTarget | None:
        recipient = bound_recipient(self)
        llm_target = (
            recipient.target if recipient and recipient.scenario == call.scenario
            else self._get_llm_target(scenario=call.scenario)
        )
        if llm_target is None:
            logger.warning(
                "L2 LLM call skipped: no adapter available",
                request_kind=call.request_kind,
                scenario=call.scenario.value,
            )
            return None
        adapter, provider_bridge = llm_target
        return _L2JsonTarget(adapter=adapter, provider_bridge=provider_bridge)

    def _json_log_context(
        self,
        call: _L2JsonCall,
        *,
        target: _L2JsonTarget,
        log_context: dict[str, Any] | None,
    ) -> dict[str, Any]:
        provider = str(getattr(target.adapter, "provider_name", "unknown") or "unknown")
        model = str(getattr(target.adapter, "model_name", "unknown") or "unknown")
        context = dict(log_context or {})
        context.update(
            {
                "request_kind": call.request_kind,
                "request_id": call.request_id,
                "provider": provider,
                "model": model,
                "requested_thinking_depth": call.thinking_depth.value if call.thinking_depth is not None else None,
                "json_mode": True,
                "prompt_char_count": len(call.prompt),
                "system_prompt_char_count": len(call.system_prompt),
            }
        )
        return context

    async def _call_json_with_retries(
        self,
        *,
        call: _L2JsonCall,
        target: _L2JsonTarget,
        context: dict[str, Any],
        started_at: float,
    ) -> ProviderResponse:
        max_output_tokens = target.max_output_tokens
        if call.output_limit is not None:
            max_output_tokens = min(max_output_tokens, call.output_limit)
        attempt_index = 0
        while True:
            try:
                return await self._call_json_once(
                    call=call,
                    provider_bridge=target.provider_bridge,
                    max_output_tokens=max_output_tokens,
                )
            except InvalidStructuredOutput as exc:
                raise L2InvalidJsonResponseError("L2 response does not match its JSON contract") from exc
            except ModelDispatchRejected as exc:
                # No transport attempt was made. Preserve projection recovery semantics.
                if isinstance(exc.__cause__, ProjectionDispatchContended):
                    # Keep the exact request (including repairs) and its retry budget.
                    await exc.__cause__.wait_until_available()
                    continue
                if exc.__cause__ is not None:
                    raise exc.__cause__ from None
                raise
            except BackgroundBudgetExceededError as exc:
                raise L2LLMBudgetExceededError(exc.decision) from exc
            except Exception as exc:
                if await self._handle_json_call_failure(
                    exc=exc,
                    attempt_index=attempt_index,
                    context=context,
                    started_at=started_at,
                ):
                    attempt_index += 1
                    continue
                raise L2LLMCallError(
                    request_kind=call.request_kind,
                    classification=classify_exception(exc),
                    cause_type=type(exc).__name__,
                    request_id=call.request_id,
                ) from exc

    async def _call_json_once(
        self,
        *,
        call: _L2JsonCall,
        provider_bridge: LLMProviderBridge,
        max_output_tokens: int,
    ) -> ProviderResponse:
        return await provider_bridge.chat_response(
            system_prompt=call.system_prompt,
            messages=[{"role": "user", "content": call.prompt}],
            max_tokens=max_output_tokens,
            temperature=0.0,
            json_mode=True,
            json_schema=call.json_schema,
            thinking_depth=call.thinking_depth,
            # L2 extraction system prompts are constants (dynamic entities
            # ride in the user message) — cache them (marker vendors).
            cache_system=True,
            event_context={
                "request_kind": call.request_kind,
                "request_id": call.request_id,
                "turn_id": call.turn_id,
                "session_id": call.session_id,
                "agent_id": "memory:l2",
            },
            priority=call.priority,
            before_dispatch=call.before_dispatch,
        )

    async def _handle_json_call_failure(
        self,
        *,
        exc: Exception,
        attempt_index: int,
        context: dict[str, Any],
        started_at: float,
    ) -> bool:
        failure_context = self._json_failure_context(
            exc=exc,
            attempt_index=attempt_index,
            context=context,
            started_at=started_at,
        )
        if self._is_rate_limit_error(exc) and attempt_index < len(_RATE_LIMIT_BACKOFF_SECONDS):
            backoff_seconds = _RATE_LIMIT_BACKOFF_SECONDS[attempt_index]
            failure_context["backoff_seconds"] = backoff_seconds
            logger.warning("L2 LLM rate limited", **failure_context)
            logger.info("L2 LLM retry scheduled", **failure_context)
            await asyncio.sleep(backoff_seconds)
            return True
        logger.warning("L2 LLM call failed", **failure_context)
        return False

    def _json_failure_context(
        self,
        *,
        exc: Exception,
        attempt_index: int,
        context: dict[str, Any],
        started_at: float,
    ) -> dict[str, Any]:
        failure_context = dict(context)
        failure_context["duration_ms"] = round((time.perf_counter() - started_at) * 1000.0, 2)
        classification = classify_exception(exc)
        failure_context.update(
            error_kind=classification.kind.value,
            status_code=classification.status_code,
            error_type=type(exc).__name__,
            retryable=classification.retryable,
        )
        failure_context["attempt_index"] = attempt_index + 1
        return failure_context

    def _log_json_completion(
        self,
        context: dict[str, Any],
        response: ProviderResponse,
        started_at: float,
    ) -> dict[str, Any]:
        completion_context = dict(context)
        completion_context.update(self._usage_log_fields(response))
        completion_context["duration_ms"] = round(
            (time.perf_counter() - started_at) * 1000.0,
            2,
        )
        logger.info("L2 LLM call completed", **completion_context)
        return completion_context

    def _parse_json_response(
        self,
        raw: str,
        completion_context: dict[str, Any],
        *,
        required_fields: dict[str, type] | None = None,
        contract_normalizer: Callable[[dict[str, Any]], list[str]] | None = None,
        contract_validator: Callable[[dict[str, Any]], list[str]] | None = None,
    ) -> dict[str, Any]:
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            invalid_context = dict(completion_context)
            invalid_context["response_char_count"] = len(raw or "")
            logger.warning("L2 LLM returned invalid JSON", **invalid_context)
            raise L2InvalidJsonResponseError("L2 LLM response is not valid JSON") from exc
        if not isinstance(parsed, dict):
            invalid_context = dict(completion_context)
            invalid_context["response_char_count"] = len(raw or "")
            invalid_context["response_json_type"] = type(parsed).__name__
            logger.warning("L2 LLM returned non-object JSON", **invalid_context)
            raise L2InvalidJsonResponseError("L2 LLM response is not a JSON object")
        normalizations = contract_normalizer(parsed) if contract_normalizer is not None else []
        if normalizations:
            normalized_context = dict(completion_context)
            normalized_context["contract_normalizations"] = normalizations
            logger.info("L2 LLM JSON contract normalized", **normalized_context)
        self._validate_json_contract(
            parsed,
            completion_context=completion_context,
            required_fields=required_fields,
            contract_validator=contract_validator,
        )
        return cast(dict[str, Any], parsed)

    @staticmethod
    def _validate_json_contract(
        parsed: dict[str, Any],
        *,
        completion_context: dict[str, Any],
        required_fields: dict[str, type] | None,
        contract_validator: Callable[[dict[str, Any]], list[str]] | None,
    ) -> None:
        required = required_fields or {}
        missing_fields = [field for field in required if field not in parsed]
        invalid_fields = [
            field
            for field, expected_type in required.items()
            if field in parsed and not isinstance(parsed[field], expected_type)
        ]
        contract_issues = contract_validator(parsed) if contract_validator is not None else []
        if not missing_fields and not invalid_fields and not contract_issues:
            return
        invalid_context = dict(completion_context)
        invalid_context["missing_fields"] = missing_fields
        invalid_context["invalid_field_types"] = invalid_fields
        invalid_context["contract_issues"] = contract_issues
        logger.warning("L2 LLM returned invalid JSON contract", **invalid_context)
        issues = [f"missing field: {field}" for field in missing_fields]
        issues.extend(f"invalid field type: {field}" for field in invalid_fields)
        issues.extend(contract_issues)
        raise L2InvalidJsonResponseError(
            "L2 LLM response does not match the JSON contract",
            issues=issues,
        )

    def _is_rate_limit_error(self, exc: Exception) -> bool:
        return bool(is_rate_limit_exception(exc))

    def _get_adapter(self, scenario: LLMScenario = LLMScenario.AUXILIARY) -> Optional[Any]:
        host = self._llm_json_client_host()
        if host._scenario_llm_pool is None:
            logger.warning("L2 LLM adapter unavailable: scenario_llm_pool is None")
            return None
        try:
            return host._scenario_llm_pool.get(scenario)
        except Exception as exc:
            logger.warning("L2 LLM adapter unavailable", error=str(exc), scenario=scenario.value)
            return None

    def _get_llm_target(
        self, *, scenario: LLMScenario = LLMScenario.AUXILIARY
    ) -> Optional[tuple[Any, LLMProviderBridge]]:
        adapter = self._get_adapter(scenario=scenario)
        if adapter is None:
            return None
        return adapter, LLMProviderBridge(adapter)

    def _usage_log_fields(self, response: ProviderResponse) -> dict[str, Any]:
        usage = response.usage
        if usage is None:
            return {
                "usage_available": False,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            }
        return {
            "usage_available": True,
            "prompt_tokens": int(usage.prompt_tokens or 0),
            "completion_tokens": int(usage.completion_tokens or 0),
            "total_tokens": int(usage.total_tokens or 0),
        }

    def _llm_json_client_host(self) -> _L2LLMJsonClientHostProtocol:
        return cast(_L2LLMJsonClientHostProtocol, self)


__all__ = [
    "L2InvalidJsonResponseError",
    "L2LLMCallError",
    "L2LLMJsonClientMixin",
    "L2LLMJsonError",
    "L2LLMUnavailableError",
]
