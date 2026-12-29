"""Bounded, query-only expansion for broader memory recall."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from ...config.models import ThinkingDepth
from magi.llm.error_classifier import LLMErrorKind, classify_exception
from magi.llm.output_limit import OutputLimitReached

from .model_egress import prepare_model_prompt

logger = logging.getLogger(__name__)

ExpansionStatus = Literal[
    "success", "empty", "invalid_output", "output_limit", "timeout", "error", "skipped"
]


@dataclass(frozen=True, slots=True)
class ExpansionResult:
    """Only a validated, explicit empty list means the model had no variants."""

    status: ExpansionStatus
    queries: tuple[str, ...] = ()


class _ExpansionResponse(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    queries: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    ]


_DISCOVERY = """\
Find alternative search phrases for personal memories in conversations, photos,
browser titles, notes or calendars. The relevant detail may be incidental.
Use different concrete keywords or sub-concepts in each phrase. Prefer the
words someone might have recorded, including activity verbs and object names.
Keep names and constraints. Never guess the answer.

Examples:
"Where did I fix my bicycle?" -> {"queries":["bike repairs","bicycle workshop"]}
"刚刚在群里看到的那只猫是什么梗" -> {"queries":["群聊 猫 出处","猫 表情包"]}
"今日のミーティングで何を話した" -> {"queries":["会議 議事録","会議 決定事項"]}"""


def _system_prompt(limit: int, missing_field: str | None) -> str:
    if missing_field:
        strategy = (
            "First restate the question naturally. Then describe"
            if limit > 1 else "Describe"
        )
        example = '{"queries":["...","..."]}' if limit > 1 else '{"queries":["..."]}'
        return (
            f"Generate up to {limit} equivalent searches for evidence of the original {missing_field}. "
            f"Use the same language and script as the user. {strategy} "
            "the same activity as it might appear in a record, using different "
            "words for the objects and actions. Preserve the subject and constraints. "
            "Never guess the answer or add names, dates, numbers or locations. "
            f"Return only a JSON object {example}. Use an empty list only if "
            "no equivalent search is possible."
        )
    return (
        f'{_DISCOVERY}\nReturn only a JSON object with one key, "queries", containing up to '
        f"{limit} short, distinct search phrases in the original language and script. "
        'Never translate or repeat the question. If none are useful return {"queries":[]}.'
    )


def _parse_response(raw: str, query: str, limit: int) -> ExpansionResult:
    try:
        phrases = _ExpansionResponse.model_validate_json(raw).queries
    except ValidationError:
        return ExpansionResult("invalid_output")
    if not phrases:
        return ExpansionResult("empty")
    kept = _drop_cross_script_expansions(query, phrases)
    if not kept:
        return ExpansionResult("invalid_output")
    return ExpansionResult("success", tuple(kept[:limit]))


class QueryExpander:
    """Generate alternative query formulations via LLM for broader recall."""

    def __init__(
        self,
        llm_bridge: Any,
        *,
        timeout_seconds: float = 3.0,
        max_expansions: int = 2,
    ) -> None:
        self._bridge = llm_bridge
        self._timeout = timeout_seconds
        self._max_expansions = max(1, min(5, int(max_expansions)))

    async def expand(self, query: str, *, missing_field: str | None = None) -> ExpansionResult:
        """Make one optional expansion request without exposing candidate records."""
        if not self._bridge:
            return ExpansionResult("skipped")

        safe_query = prepare_model_prompt(self._bridge, query)
        if safe_query is None:
            return ExpansionResult("skipped")
        started = time.monotonic()
        try:
            prompt = _system_prompt(self._max_expansions, missing_field)
            if missing_field and _has_cjk(safe_query):
                prompt += (
                    "\nNever translate into English. Keep each phrase in the user's language. "
                    'Examples: "雨天在哪集合？" -> {"queries":["下雨时的集合地点"]}, '
                    '"集合場所は？" -> {"queries":["待ち合わせの場所"]}, '
                    '"어디에서 만날까?" -> {"queries":["약속 장소"]}.'
                )
            raw = await self._bridge.chat(
                system_prompt=prompt,
                messages=[{"role": "user", "content": safe_query}],
                max_tokens=256,
                temperature=0.2,
                thinking_depth=ThinkingDepth.NONE,
                json_mode=True,
                timeout_seconds=self._timeout,
                event_context={
                    "request_kind": "memory:hybrid_query_expansion",
                    "agent_id": "memory:hybrid_retrieval",
                },
            )
        except OutputLimitReached:
            result = ExpansionResult("output_limit")
        except Exception as exc:
            # Provider exceptions can contain the request or response body.
            timed_out = classify_exception(exc).kind == LLMErrorKind.TIMEOUT
            result = ExpansionResult("timeout" if timed_out else "error")
        else:
            result = _parse_response(raw, query, self._max_expansions)

        logger.log(
            logging.INFO if result.status in {"success", "empty"} else logging.WARNING,
            "Query expansion status=%s variants=%d elapsed_ms=%.1f",
            result.status,
            len(result.queries),
            (time.monotonic() - started) * 1000,
        )
        return result


def _has_cjk(text: str) -> bool:
    """True iff ``text`` contains any Han / Hiragana / Katakana / Hangul
    character. Used as a coarse "is this CJK content" signal.

    Block ranges:
      CJK Unified Ideographs       U+4E00..U+9FFF
      CJK Ext A                    U+3400..U+4DBF
      CJK Compatibility            U+F900..U+FAFF
      Hiragana                     U+3040..U+309F
      Katakana                     U+30A0..U+30FF
      Hangul Syllables             U+AC00..U+D7AF
    """
    for ch in text:
        cp = ord(ch)
        if (
            0x4E00 <= cp <= 0x9FFF
            or 0x3400 <= cp <= 0x4DBF
            or 0xF900 <= cp <= 0xFAFF
            or 0x3040 <= cp <= 0x309F
            or 0x30A0 <= cp <= 0x30FF
            or 0xAC00 <= cp <= 0xD7AF
        ):
            return True
    return False


def _drop_cross_script_expansions(query: str, expansions: list[str]) -> list[str]:
    """Drop expansions whose script class doesn't match the original.

    Specifically: if the original has any CJK character, drop expansions
    that contain ZERO CJK characters (treated as accidental translation
    into ASCII). Symmetric check for ASCII-origin queries.

    Conservative: a mixed expansion (some CJK + some Latin) is KEPT,
    because real queries about products / URLs / code names often mix
    scripts intentionally (e.g. "claude 截图 ocr"). We only filter the
    obvious all-translated-to-other-script case.
    """
    if not expansions:
        return expansions
    original_has_cjk = _has_cjk(query)
    kept: list[str] = []
    dropped: list[str] = []
    for expansion in expansions:
        expansion_has_cjk = _has_cjk(expansion)
        if original_has_cjk and not expansion_has_cjk:
            dropped.append(expansion)
            continue
        if (not original_has_cjk) and expansion_has_cjk:
            # ASCII-origin query expanded into CJK — symmetric reject.
            # User's English-language data won't be indexed under CJK
            # tokens; this would be a bad expansion the same way.
            dropped.append(expansion)
            continue
        kept.append(expansion)
    if dropped:
        logger.info(
            "Query expansion dropped cross-script entries kept=%d dropped=%d",
            len(kept),
            len(dropped),
        )
    return kept
