"""
Postprocessing helpers for function-calling loop.

This module keeps tool-result context shaping out of executor orchestration logic.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Dict, cast

from ...asset_refs import normalize_asset_ref_list, normalize_asset_ref_payload
from ....memory.evidence.released import released_records
from ....memory.tool_context_formatter import compact_memory_tool_data
from ....memory.tool_context_historical import pack_historical_recall
from ..tool_context_formatters import (
    ToolContextFormatterRegistry,
)
from ..web_tool_rendering import render_web_result
from ..action_binding import ActionReceipt
from ..local_tool_rendering import ObservedPage, render_local_result
from ..tool_output_text import clip_text
from magi.utils.tool_result_metadata import TOOL_RESULT_METADATA_KEY, ToolResultMetadata


def has_reviewed_recall(tool_name: str, data: Any) -> bool:
    """Require the governed formatter for all reviewed memory observations."""
    recall = data.get("recall") if tool_name == "memory_query" and isinstance(data, dict) else None
    hints = recall.get("answering_hints") if isinstance(recall, dict) else None
    return isinstance(hints, dict) and ("fact_guidance" in hints or hints.get("dialogue_target") == "reply")


def _observed_receipt(receipt: ActionReceipt, content: str | ObservedPage) -> ActionReceipt:
    if not isinstance(content, ObservedPage) or not receipt.offset <= content.end <= receipt.range_end:
        return replace(receipt, confirmed=False)
    return replace(
        receipt, range_end=content.end, complete=receipt.complete and content.complete,
    )


@dataclass(frozen=True, slots=True)
class ToolObservation:
    """Model message with private receipts limited to the actual observation."""

    message: dict[str, Any]
    receipts: tuple[ActionReceipt, ...]
    released_records: tuple[str, ...] = ()


class FunctionCallingPostprocessor:
    """Build compact tool payloads for function-calling contexts."""

    def __init__(
        self,
        max_items: int = 40,
        max_text_chars: int = 2000,
        max_payload_chars: int = 24_000,
        formatter_registry: ToolContextFormatterRegistry | None = None,
    ) -> None:
        self.max_items = max_items
        self.max_text_chars = max_text_chars
        self.max_payload_chars = max(512, max_payload_chars)
        self._formatter_registry = formatter_registry or ToolContextFormatterRegistry.build_default(
            max_items=max_items,
            max_text_chars=max_text_chars,
            memory_formatter=self._compact_memory_query_data,
        )

    def project_tool_result(self, tool_name: str, result: Any, *, evidence_ref: str) -> ToolObservation:
        """Separate model observation text from replayable execution status."""
        success = bool(getattr(result, "success", False))
        data = getattr(result, "data", None)
        content: str | ObservedPage | None = None
        model_text = getattr(result, "model_text", None)
        if success and isinstance(model_text, str) and model_text.strip() and not has_reviewed_recall(tool_name, data):
            content = clip_text(model_text, self.max_payload_chars)
        if content is None and isinstance(data, dict):
            content = render_local_result(
                tool_name, data, success=success, error_code=getattr(result, "error_code", None),
                max_items=self.max_items, max_text_chars=self.max_text_chars,
                max_chars=self.max_payload_chars,
            )
        if content is None and success and isinstance(data, dict):
            content = render_web_result(
                tool_name, data, max_items=self.max_items,
                max_text_chars=self.max_text_chars, max_chars=self.max_payload_chars,
            )
        released: tuple[str, ...] = ()
        if content is None:
            payload, selected = self._prepare_payload(tool_name, result)
            if success and selected:
                released = released_records(selected["findings"], self.max_text_chars)
            payload = {key: value for key, value in payload.items() if value is not None}
            content = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        metadata = ToolResultMetadata(
            success=success,
            summary=self._tool_status_summary(result),
            evidence_ref=evidence_ref,
        )
        receipts = tuple(
            _observed_receipt(receipt, content) if receipt.kind == "file" else receipt
            for receipt in result.action_receipts
        )
        return ToolObservation({
            "role": "tool",
            "tool_call_id": result.tool_call_id,
            "content": content.text if isinstance(content, ObservedPage) else content,
            TOOL_RESULT_METADATA_KEY: metadata.to_dict(),
        }, receipts, released)

    @staticmethod
    def _tool_status_summary(result: Any) -> str:
        data = getattr(result, "data", None)
        if not getattr(result, "success", False):
            detail = f"{getattr(result, 'error_code', '') or ''}: {getattr(result, 'error', '') or ''}"
        elif isinstance(data, dict):
            if "return_code" in data:
                detail = f"exit={data['return_code']} | {str(data.get('stdout') or '')[-200:]}"
            elif isinstance(data.get("results"), list):
                detail = f"results={len(data['results'])}"
            elif "match_count" in data:
                detail = f"matches={data['match_count']}"
            else:
                detail = str(data.get("result_preview") or data.get("summary") or data.get("status") or "")
        else:
            detail = ""
        return " ".join(detail.split())[:320]

    def build_tool_message_payload(self, tool_name: str, result: Any) -> Dict[str, Any]:
        """Build compact tool result payload for the next LLM turn."""
        payload, _ = self._prepare_payload(tool_name, result)
        return payload

    def reviewed_memory_citations(self, result: Any) -> dict[str, Any]:
        """Use the same packing limits for chat citations as for the model observation."""
        if not result.success:
            return {}
        _, selected = self._prepare_payload("memory_query", result)
        return selected

    def _prepare_payload(self, tool_name: str, result: Any) -> tuple[Dict[str, Any], dict[str, list[Any]]]:
        error_code = getattr(result, "error_code", None)
        payload: dict[str, Any] = {
            "success": bool(getattr(result, "success", False)),
            "data": None,
            "error": self._bound_context_text(getattr(result, "error", None)),
            "error_code": error_code,
        }
        if tool_name == "memory_query":
            payload["context_role"] = "personal_recall_result"
        data = getattr(result, "data", None)
        selected: dict[str, list[Any]] = {}
        if tool_name == "memory_query" and isinstance(data, dict) and isinstance(data.get("recall"), dict):
            envelope = {**payload, "data": {"recall": ""}}
            rendered, selected = pack_historical_recall(
                data["recall"], max_items=self.max_items, max_text_chars=self.max_text_chars,
                max_encoded_chars=max(0, self.max_payload_chars - self._serialized_length(envelope)),
            )
            payload["data"] = {"recall": rendered}
        else:
            payload["data"] = self._compact_tool_data_for_context(tool_name=tool_name, data=data)
        bounded = self._enforce_total_payload_limit(payload)
        return bounded, selected if bounded is payload else {}

    def _compact_tool_data_for_context(self, tool_name: str, data: Any) -> Any:
        """Trim large tool payloads before injecting back into model context."""
        if isinstance(data, dict):
            compactor = self._formatter_registry.get(tool_name)
            if compactor is not None:
                return self._sanitize_structured_tool_data(compactor(data))
            data = self._sanitize_structured_tool_data(data)

        compacted, _ = self._compact_generic_value(data)
        return compacted

    def _compact_generic_value(
        self,
        value: Any,
        *,
        depth: int = 0,
        max_items: int | None = None,
        max_text_chars: int | None = None,
        max_depth: int = 8,
    ) -> tuple[Any, bool]:
        """Bound unregistered tool output without relying on tool-specific schemas."""
        item_limit = self.max_items if max_items is None else max(1, max_items)
        text_limit = self.max_text_chars if max_text_chars is None else max(1, max_text_chars)
        if depth >= max_depth:
            return "...[truncated]", True
        if isinstance(value, str):
            if len(value) <= text_limit:
                return value, False
            return value[:text_limit].rstrip() + "...[truncated]", True
        if isinstance(value, list):
            selected = value[:item_limit]
            compacted_items: list[Any] = []
            truncated = len(selected) < len(value)
            for item in selected:
                compacted, item_truncated = self._compact_generic_value(
                    item,
                    depth=depth + 1,
                    max_items=item_limit,
                    max_text_chars=text_limit,
                    max_depth=max_depth,
                )
                compacted_items.append(compacted)
                truncated = truncated or item_truncated
            return compacted_items, truncated
        if isinstance(value, dict):
            selected_items = list(value.items())[:item_limit]
            compacted_dict: dict[str, Any] = {}
            truncated = len(selected_items) < len(value)
            for key, item in selected_items:
                compacted, item_truncated = self._compact_generic_value(
                    item,
                    depth=depth + 1,
                    max_items=item_limit,
                    max_text_chars=text_limit,
                    max_depth=max_depth,
                )
                compacted_dict[str(key)] = compacted
                truncated = truncated or item_truncated
            if truncated:
                compacted_dict["__context_truncated__"] = True
            return compacted_dict, truncated
        return value, False

    def _bound_context_text(self, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        text_limit = min(
            self.max_text_chars,
            max(64, self.max_payload_chars // 4),
        )
        if len(value) <= text_limit:
            return value
        return value[:text_limit].rstrip() + "...[truncated]"

    def _enforce_total_payload_limit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self._serialized_length(payload) <= self.max_payload_chars:
            return payload

        source_data = payload.get("data")
        if (
            payload.get("context_role") == "personal_recall_result"
            and isinstance(source_data, dict) and "recall" in source_data
        ):
            # A replayed observation has already lost its structured findings.
            # Clipping the rendered text could leave a verdict without evidence.
            return {
                "success": payload.get("success") is True,
                "context_role": "personal_recall_result",
                "data": {"recall": (
                    "[Memory Recall] delivery=unavailable. Evidence exceeded the current context budget. "
                    "Do not infer facts or absence. Repeat a narrower lookup if possible."
                )},
            }
        stages = (
            (20, 1_000, 7),
            (10, 500, 6),
            (5, 240, 5),
            (2, 120, 4),
            (1, 80, 3),
        )
        for item_limit, text_limit, depth_limit in stages:
            compacted_data, _ = self._compact_generic_value(
                source_data,
                max_items=min(self.max_items, item_limit),
                max_text_chars=min(self.max_text_chars, text_limit),
                max_depth=depth_limit,
            )
            candidate = dict(payload)
            candidate["data"] = compacted_data
            if self._serialized_length(candidate) <= self.max_payload_chars:
                return candidate

        fallback = dict(payload)
        fallback["data"] = {"__context_truncated__": True}
        if self._serialized_length(fallback) <= self.max_payload_chars:
            return fallback

        fallback.pop("recovery_guidance", None)
        fallback["error"] = self._truncate_to_length(fallback.get("error"), 64)
        return fallback

    def compact_tool_message_content(self, content: Any) -> tuple[Any, bool]:
        """Bound an existing tool message before it is reused in a model request."""
        if not isinstance(content, str) or len(content) <= self.max_payload_chars:
            return content, False
        try:
            payload = json.loads(content)
        except (TypeError, ValueError):
            return self._truncate_to_length(content, self.max_payload_chars), True

        if isinstance(payload, dict):
            if "error" in payload:
                payload["error"] = self._bound_context_text(payload.get("error"))
            compacted = self._enforce_total_payload_limit(payload)
        else:
            compacted, _ = self._compact_generic_value(
                payload,
                max_items=2,
                max_text_chars=120,
                max_depth=4,
            )
        rendered = json.dumps(compacted, ensure_ascii=False)
        if len(rendered) > self.max_payload_chars:
            rendered = json.dumps({"__context_truncated__": True}, ensure_ascii=False)
        return rendered, rendered != content

    @staticmethod
    def _serialized_length(value: Any) -> int:
        return len(json.dumps(value, ensure_ascii=False, default=str))

    @staticmethod
    def _truncate_to_length(value: Any, max_chars: int) -> Any:
        if not isinstance(value, str) or len(value) <= max_chars:
            return value
        marker = "...[truncated]"
        keep = max(0, max_chars - len(marker))
        return value[:keep].rstrip() + marker

    def _sanitize_structured_tool_data(self, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        sanitized = normalize_asset_ref_payload(data)
        for key in ("attachments", "chat_attachments"):
            value = sanitized.get(key)
            if isinstance(value, list):
                sanitized[key] = [
                    self._sanitize_attachment_item(item)
                    for item in value
                    if isinstance(item, dict)
                ]

        asset_refs = sanitized.get("asset_refs")
        if isinstance(asset_refs, list):
            sanitized["asset_refs"] = [
                self._sanitize_asset_ref_item(item)
                for item in normalize_asset_ref_list(asset_refs)
                if isinstance(item, dict)
            ]

        assistant_payload = sanitized.get("assistant_payload")
        if isinstance(assistant_payload, dict):
            sanitized["assistant_payload"] = self._sanitize_structured_tool_data(assistant_payload)
        return sanitized

    @staticmethod
    def _sanitize_attachment_item(item: Dict[str, Any]) -> Dict[str, Any]:
        allowed_keys = ("attachment_id", "kind", "original_name", "mime_type", "size_bytes")
        return {
            key: item[key]
            for key in allowed_keys
            if key in item and item[key] is not None
        }

    @staticmethod
    def _sanitize_asset_ref_item(item: Dict[str, Any]) -> Dict[str, Any]:
        allowed_keys = (
            "asset_ref_id",
            "attachment_id",
            "event_id",
            "source_type",
            "source_item_id",
            "original_name",
            "display_name",
            "capture_time",
            "captured_at",
            "occurred_at",
            "kind",
            "resolver_tool",
            "resolution_state",
        )
        sanitized = {
            key: item[key]
            for key in allowed_keys
            if key in item and item[key] is not None
        }
        attributes = item.get("attributes")
        if isinstance(attributes, dict) and attributes:
            sanitized["attributes"] = dict(attributes)
        return sanitized

    def _compact_memory_query_data(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return cast(
            Dict[str, Any],
            compact_memory_tool_data(
                data,
                max_items=self.max_items,
                max_text_chars=self.max_text_chars,
            ),
        )
