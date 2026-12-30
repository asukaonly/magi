"""Unified discovery index for runtime tool and skill recommendations."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .registry_index import skill_tool_name

if TYPE_CHECKING:
    from magi.tools.registry import ToolRegistry


_DISCOVERY_SYNONYMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("日程", ("calendar", "schedule")),
    ("日历", ("calendar", "schedule")),
    ("会议", ("meeting", "calendar")),
    ("空档", ("availability", "free", "busy", "slot")),
    ("空闲", ("availability", "free", "busy", "slot")),
    ("档期", ("availability", "schedule", "slot")),
    ("可用时间", ("availability", "free", "busy", "slot")),
    ("安排", ("schedule", "planning")),
    ("照片", ("photo", "image", "picture")),
    ("图片", ("image", "photo", "picture")),
    ("天气", ("weather", "forecast")),
    ("网页", ("web", "fetch", "browser")),
    ("搜索", ("search",)),
    ("代码", ("code",)),
    ("文件", ("file",)),
    ("附件", ("attachment", "uploaded", "file", "chat")),
    ("上传", ("uploaded", "attachment", "file")),
    ("发给我", ("attach", "send", "delivery")),
    ("之前", ("memory", "history", "prior", "previous")),
    ("以前", ("memory", "history", "prior", "previous")),
    ("说过", ("memory", "conversation", "said", "recall")),
    ("聊过", ("memory", "conversation", "history", "recall")),
    ("记得", ("memory", "remember", "recall")),
    ("记忆", ("memory", "remember", "recall")),
    ("历史", ("history", "memory", "prior")),
)
_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+", re.IGNORECASE)
_METADATA_SEARCH_KEYS = (
    "task_intents",
    "domains",
    "operations",
    "query_shapes",
    "tool_hint",
)


@dataclass(slots=True)
class ToolDiscoveryCandidate:
    """One searchable tool or skill candidate."""

    name: str
    kind: str
    source: str
    description: str
    category: str = ""
    tags: tuple[str, ...] = ()
    argument_hint: str = ""
    parameters: tuple[dict[str, Any], ...] = ()
    examples: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def runtime_name(self) -> str:
        return skill_tool_name(self.name) if self.kind == "skill" else self.name

    @property
    def search_terms(self) -> list[str]:
        """Index author-provided vocabulary literally, separate from expanded descriptions."""
        terms = self.metadata.get("search_terms")
        if isinstance(terms, list):
            terms = " ".join(str(item) for item in terms)
        return _literal_tokens(terms) if isinstance(terms, str) else []

    @property
    def search_text(self) -> str:
        """Describe the capability once, excluding its separately scored name and vocabulary."""
        metadata_parts: list[str] = []
        for key in _METADATA_SEARCH_KEYS:
            value = self.metadata.get(key)
            if isinstance(value, list):
                metadata_parts.extend(str(item) for item in value)
            elif isinstance(value, str):
                metadata_parts.append(value)
        parameter_parts: list[str] = []
        for parameter in self.parameters:
            parameter_parts.extend(
                [
                    str(parameter.get("name") or ""),
                    str(parameter.get("description") or ""),
                    str(parameter.get("type") or ""),
                ]
            )
        example_parts = [_compact_search_value(example) for example in self.examples[:3]]
        return " ".join(
            [
                self.kind,
                self.source,
                self.description,
                self.category,
                self.argument_hint,
                " ".join(self.tags),
                " ".join(parameter_parts),
                " ".join(metadata_parts),
                " ".join(example_parts),
            ]
        )

    def recommendation(self, score: float) -> dict[str, Any]:
        """Expose only the selected candidate and its score to the registry."""
        return {
            "name": self.runtime_name,
            "type": self.kind,
            "source": self.source,
            "reason": self.description or f"{self.kind.title()} metadata matched the requested capability.",
            "score": round(score, 3),
            "category": self.category or self.kind,
        }


class ToolDiscoveryIndex:
    """Searchable index spanning registered tools and skills."""

    def __init__(self, candidates: list[ToolDiscoveryCandidate]) -> None:
        self._candidates = list(candidates)

    @classmethod
    def from_registry(
        cls,
        registry: ToolRegistry,
        *,
        enabled_features: list[str] | None = None,
    ) -> "ToolDiscoveryIndex":
        candidates: list[ToolDiscoveryCandidate] = []
        for tool_name in registry.list_tools(enabled_features=enabled_features):
            info = registry.get_tool_info(tool_name) or {}
            candidates.append(
                ToolDiscoveryCandidate(
                    name=str(info.get("name") or tool_name),
                    kind="tool",
                    source=_infer_tool_source(
                        name=str(info.get("name") or tool_name),
                        category=str(info.get("category") or ""),
                        metadata=dict(info.get("metadata") or {}),
                    ),
                    description=str(info.get("description") or ""),
                    category=str(info.get("category") or ""),
                    tags=tuple(str(tag) for tag in (info.get("tags") or [])),
                    parameters=_searchable_parameters(info),
                    examples=_normalize_examples(info.get("examples")),
                    metadata=dict(info.get("metadata") or {}),
                )
            )

        for skill_name in registry.get_skill_names():
            metadata = registry.get_skill_metadata(skill_name)
            if metadata is None:
                continue
            candidates.append(
                ToolDiscoveryCandidate(
                    name=skill_name,
                    kind="skill",
                    source="skill",
                    description=str(metadata.description or ""),
                    category=str(metadata.category or "skill"),
                    tags=tuple(str(tag) for tag in (metadata.tags or [])),
                    argument_hint=str(metadata.argument_hint or ""),
                    metadata={
                        "domains": [str(metadata.category or "skill")],
                        "tool_hint": str(metadata.context or ""),
                    },
                )
            )
        return cls(candidates)

    def search(
        self,
        *,
        query: str,
        limit: int,
        include_names: set[str] | None = None,
        excluded_names: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        query_text = str(query or "").strip()
        if not query_text or limit <= 0:
            return []
        excluded = excluded_names or set()
        eligible = [
            candidate for candidate in self._candidates
            if candidate.runtime_name not in excluded
            and (include_names is None or candidate.runtime_name in include_names)
        ]
        # Exact resolution follows the same visibility rules even for single-character names.
        exact = [candidate for candidate in eligible if query_text in (candidate.name, candidate.runtime_name)]
        if exact:
            return [candidate.recommendation(1.0) for candidate in exact[:limit]]

        literal = _literal_tokens(query_text)
        expanded = tokenize_discovery_text(query_text)
        names = [_literal_tokens(candidate.name) for candidate in eligible]
        terms = [candidate.search_terms for candidate in eligible]
        documents = [
            tokenize_discovery_text(candidate.search_text, include_english_aliases=False)
            for candidate in eligible
        ]
        name_stats = _build_bm25_stats(names)
        term_stats = _build_bm25_stats(terms)
        document_stats = _build_bm25_stats(documents)

        scored: list[tuple[float, ToolDiscoveryCandidate]] = []
        for i, candidate in enumerate(eligible):
            score = (
                _bm25_score(literal, names[i], name_stats)
                + _bm25_score(literal, terms[i], term_stats)
                + _bm25_score(expanded, documents[i], document_stats)
            )
            if score <= 0:
                continue
            scored.append((score, candidate))

        scored.sort(key=lambda row: row[0], reverse=True)
        return [candidate.recommendation(score) for score, candidate in scored[:limit]]


@dataclass(frozen=True, slots=True)
class _BM25Stats:
    avg_doc_length: float
    doc_frequency: dict[str, int]
    doc_count: int


def _build_bm25_stats(documents: list[list[str]]) -> _BM25Stats:
    doc_frequency: dict[str, int] = {}
    for document in documents:
        for token in set(document):
            doc_frequency[token] = doc_frequency.get(token, 0) + 1
    # Only populated fields have a length. Missing translations must not
    # make the average vocabulary shorter as unrelated tools register.
    lengths = [len(document) for document in documents if document]
    avg_doc_length = sum(lengths) / max(len(lengths), 1)
    return _BM25Stats(
        avg_doc_length=avg_doc_length,
        doc_frequency=doc_frequency,
        doc_count=len(documents),
    )


def _bm25_score(
    query_tokens: list[str],
    document_tokens: list[str],
    stats: _BM25Stats,
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> float:
    if not query_tokens or not document_tokens or stats.doc_count <= 0:
        return 0.0
    term_frequency: dict[str, int] = {}
    for token in document_tokens:
        term_frequency[token] = term_frequency.get(token, 0) + 1

    score = 0.0
    doc_length = len(document_tokens)
    for token in query_tokens:
        df = stats.doc_frequency.get(token, 0)
        tf = term_frequency.get(token, 0)
        if df <= 0 or tf <= 0:
            continue
        idf = math.log(1 + (stats.doc_count - df + 0.5) / (df + 0.5))
        norm = tf * (k1 + 1) / (
            tf + k1 * (1 - b + b * doc_length / max(stats.avg_doc_length, 1.0))
        )
        score += idf * norm
    return score


def expand_discovery_text(text: str) -> str:
    return _expand_discovery_text(text, include_english_aliases=True)


def _expand_discovery_text(text: str, *, include_english_aliases: bool) -> str:
    lowered = str(text or "").lower()
    aliases: list[str] = []
    if include_english_aliases:
        for token, expansions in _ENGLISH_DISCOVERY_SYNONYMS.items():
            if token in lowered:
                aliases.extend(expansions)
    for marker, expansions in _DISCOVERY_SYNONYMS:
        if marker in lowered:
            aliases.extend(expansions)
    if not aliases:
        return lowered
    return " ".join([lowered, *aliases])


def tokenize_discovery_text(text: str, *, include_english_aliases: bool = True) -> list[str]:
    return _literal_tokens(_expand_discovery_text(text, include_english_aliases=include_english_aliases))


def _literal_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for match in _TOKEN_RE.findall(text):
        token = match.lower().strip()
        if len(token) > 1:
            tokens.append(token)
        # Unsegmented Han text needs overlapping words for BM25. Apply the
        # same analyzer to user queries, skill text and tool metadata.
        if len(token) > 2 and not token.isascii():
            tokens.extend(token[i:i + 2] for i in range(len(token) - 1))
    return tokens


_ENGLISH_DISCOVERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "previously": ("memory", "history", "prior", "recall"),
    "previous": ("memory", "history", "prior", "recall"),
    "earlier": ("memory", "history", "prior", "recall"),
    "before": ("memory", "history", "prior", "recall"),
    "said": ("memory", "conversation", "recall"),
    "remember": ("memory", "recall", "history"),
    "uploaded": ("attachment", "file", "chat"),
    "upload": ("attachment", "file", "chat"),
    "attach": ("attachment", "delivery", "send"),
    "photo": ("image", "picture"),
    "photos": ("image", "picture"),
}


def _searchable_parameters(info: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """Index property names and descriptions without changing the model contract."""
    schema = info.get("input_schema")
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if isinstance(properties, dict):
        return tuple(
            {"name": name, "description": spec.get("description"), "type": spec.get("type")}
            for name, spec in properties.items() if isinstance(spec, dict)
        )
    return tuple(item for item in info.get("parameters") or [] if isinstance(item, dict))


def _normalize_examples(value: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, list):
        return ()
    examples: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, dict):
            examples.append(dict(item))
    return tuple(examples)


def _compact_search_value(value: Any, *, max_chars: int = 500) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value)[:max_chars]
    if isinstance(value, dict):
        parts: list[str] = []
        for key, item in value.items():
            parts.append(str(key))
            parts.append(_compact_search_value(item, max_chars=max_chars // 2))
        return " ".join(parts)[:max_chars]
    if isinstance(value, list):
        return " ".join(_compact_search_value(item, max_chars=max_chars // 2) for item in value)[
            :max_chars
        ]
    return str(value)[:max_chars]


def _infer_tool_source(*, name: str, category: str, metadata: dict[str, Any]) -> str:
    normalized_category = str(category or "").strip().lower()
    if normalized_category == "mcp" or str(name or "").startswith("mcp__"):
        return "mcp"
    if metadata.get("mcp_server_id"):
        return "mcp"
    if normalized_category == "external":
        return "external"
    return "builtin"


__all__ = [
    "ToolDiscoveryCandidate",
    "ToolDiscoveryIndex",
    "expand_discovery_text",
    "tokenize_discovery_text",
]
