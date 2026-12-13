"""Two-layer privacy filter for source ingestion and cloud LLM egress."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from fnmatch import fnmatch
import ipaddress
import json
import re
from typing import Any, Literal
from urllib.parse import urlparse

from ..config import get_config, get_loader
from ..config.models import effective_service_base_url
from ..config.memory_models import PrivacyFilterSettings
from ..utils.log_redaction import MASKED_LOG_VALUE, is_sensitive_log_field, redact_log_text

PrivacyAction = Literal["allow", "local_only", "drop"]

_LOCAL_HOSTNAMES = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "::1",
        "0.0.0.0",
        "host.docker.internal",
    }
)

_URL_RE = re.compile(r"https?://[^\s\"'<>()\[\]{}]+", re.IGNORECASE)
_PATH_TOKEN_RE = re.compile(
    r"(?:~|/|[A-Za-z]:\\|\.{1,2}/)[A-Za-z0-9._/\\-]+"
    r"|\b[A-Za-z0-9._-]+\.(?:env|pem|p12|pfx|kdbx|key)\b"
    r"|\b\.env(?:\.[A-Za-z0-9._-]+)?\b"
    r"|\bid_(?:rsa|ed25519|ecdsa)\b",
    re.IGNORECASE,
)

# High-confidence cloud egress secret & PII patterns complementing log_redaction.py
_EXTRA_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-(?:live|test|ant|proj|or-v1)?[-_]?[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:pk_live|rk_live|whsec)_[A-Za-z0-9_-]{12,}\b"),
)
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_CN_ID_RE = re.compile(
    r"(?<!\d)[1-8]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
_US_SSN_RE = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")

_URL_METADATA_KEYS = (
    "url",
    "canonical_url",
    "page_url",
    "href",
    "link",
    "uri",
    "target_url",
    "referrer",
)
_DOMAIN_METADATA_KEYS = (
    "domain",
    "host",
    "hostname",
    "origin",
)
_PATH_METADATA_KEYS = (
    "path",
    "file_path",
    "filepath",
    "cwd",
    "working_directory",
    "directory",
    "target_path",
    "repo_path",
    "repository_path",
    "source_path",
    "absolute_path",
    "member_paths",
    "source_paths",
    "raw_payload_ref",
)
_TEXT_METADATA_KEYS = (
    "command",
    "cmd",
    "title",
    "page_title",
    "text",
    "body",
    "content",
    "value",
    "pinned_payload",
    "notes",
    "location",
    "track_name",
    "artist_name",
    "album_name",
    "representative_messages",
    "message",
    "summary",
)


@dataclass(frozen=True, slots=True)
class PrivacyDecision:
    """Result of evaluating privacy rules on an event or record."""

    action: PrivacyAction = "allow"
    matched_rule: str | None = None
    reason: str | None = None


def resolve_privacy_filter_settings(
    settings: PrivacyFilterSettings | None = None,
) -> PrivacyFilterSettings:
    """Resolve active PrivacyFilterSettings without triggering blocking config disk I/O."""
    if settings is not None:
        return settings
    try:
        loader = get_loader()
        cfg = getattr(loader, "_config", None) if loader is not None else None
        resolved = getattr(getattr(getattr(cfg, "agent", None), "memory", None), "privacy_filter", None)
        if isinstance(resolved, PrivacyFilterSettings):
            return resolved
    except Exception:
        pass
    return PrivacyFilterSettings()


def is_local_llm_endpoint(base_url: str | None) -> bool:
    """Classify a known endpoint for egress policy. An unknown host uses cloud rules."""
    raw_url = str(base_url or "").strip()
    if not raw_url:
        return False
    try:
        parsed = urlparse(raw_url if "://" in raw_url else f"http://{raw_url}")
        host = str(parsed.hostname or "").strip().lower()
    except ValueError:
        return False
    if host in _LOCAL_HOSTNAMES or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def is_active_chat_llm_local(config: Any | None = None) -> bool:
    """Inspect active core chat LLM configuration; fail closed (False = cloud) when unknown."""
    try:
        cfg = config if config is not None else get_config()
        llm_cfg = getattr(cfg, "llm", None)
        if llm_cfg is None:
            return False
        selections = getattr(llm_cfg, "selections", None) or {}
        providers = getattr(llm_cfg, "providers", None) or {}
        core_sel = selections.get("core")
        if core_sel is None:
            return False
        provider_id = getattr(core_sel, "provider_id", None)
        if not provider_id:
            return False
        provider_cfg = providers.get(provider_id)
        if provider_cfg is None:
            return False
        return is_local_llm_endpoint(effective_service_base_url(provider_cfg, provider_cfg.services.chat))
    except Exception:
        return False


def parse_event_metadata(raw: Any) -> dict[str, Any]:
    """Decode event metadata_json defensively into a dictionary."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = json.loads(raw)
            if isinstance(decoded, dict):
                return decoded
        except json.JSONDecodeError:
            return {}
    return {}


def is_excluded_from_llm(metadata_or_event: Mapping[str, Any] | None) -> bool:
    """Return True when a record is explicitly marked local-only / excluded from cloud LLM."""
    if not isinstance(metadata_or_event, Mapping):
        return False
    if _metadata_has_exclude_flag(metadata_or_event):
        return True
    nested = parse_event_metadata(metadata_or_event.get("metadata_json"))
    if nested and _metadata_has_exclude_flag(nested):
        return True
    nested_meta = parse_event_metadata(metadata_or_event.get("metadata"))
    if nested_meta and _metadata_has_exclude_flag(nested_meta):
        return True
    return False


def requires_local_device(metadata: Mapping[str, Any]) -> bool:
    """Restrictions from the original and its activity projection are cumulative."""
    for layer in (metadata, metadata.get("activity_snapshot")):
        if not isinstance(layer, Mapping):
            continue
        labels = layer.get("privacy_labels")
        if (
            layer.get("local_only") or layer.get("read_scope") == "local_only"
            or layer.get("allow_remote_read") is False
            or (isinstance(labels, (str, list, tuple, set)) and "local_only" in labels)
        ):
            return True
    return False


def _metadata_has_exclude_flag(meta: Mapping[str, Any]) -> bool:
    if requires_local_device(meta) or bool(meta.get("exclude_from_llm")):
        return True
    if str(meta.get("privacy_level") or "").strip().lower() == "private":
        return True
    privacy = meta.get("privacy")
    if isinstance(privacy, Mapping) and bool(privacy.get("exclude_from_llm")):
        return True
    return False


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    if len(set(digits)) == 1:
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        val = ord(ch) - 48
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def _redact_bank_cards(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"[ -]", "", raw)
        if _luhn_valid(digits):
            return "[REDACTED_CARD]"
        return raw

    return _CARD_CANDIDATE_RE.sub(_replace, text)


def redact_cloud_egress_text(text: str) -> tuple[str, bool]:
    """Deterministically redact secrets, tokens, payment cards, and ID numbers for cloud egress."""
    if not text:
        return text, False
    updated = redact_log_text(text)
    for pattern in _EXTRA_SECRET_PATTERNS:
        updated = pattern.sub(MASKED_LOG_VALUE, updated)
    updated = _redact_bank_cards(updated)
    updated = _CN_ID_RE.sub("[REDACTED_ID]", updated)
    updated = _US_SSN_RE.sub("[REDACTED_ID]", updated)
    return updated, updated != text


def redact_structured_for_cloud(value: Any) -> tuple[Any, bool]:
    """Recursively redact strings inside structured payloads before cloud LLM egress."""
    if isinstance(value, str):
        return redact_cloud_egress_text(value)
    if isinstance(value, list):
        changed = False
        out: list[Any] = []
        for item in value:
            redacted_item, item_changed = redact_structured_for_cloud(item)
            changed = changed or item_changed
            out.append(redacted_item)
        return out, changed
    if isinstance(value, tuple):
        changed = False
        out_items: list[Any] = []
        for item in value:
            redacted_item, item_changed = redact_structured_for_cloud(item)
            changed = changed or item_changed
            out_items.append(redacted_item)
        return tuple(out_items), changed
    if isinstance(value, dict):
        changed = False
        out_dict: dict[Any, Any] = {}
        for k, v in value.items():
            if isinstance(k, str) and is_sensitive_log_field(k) and v is not None:
                redacted_val, val_changed = MASKED_LOG_VALUE, v != MASKED_LOG_VALUE
            else:
                redacted_val, val_changed = redact_structured_for_cloud(v)
            changed = changed or val_changed
            out_dict[k] = redacted_val
        return out_dict, changed
    return value, False


def _source_fields(metadata: Mapping[str, Any]) -> Iterator[tuple[str, str]]:
    """Read the same structured fields before staging, after projection and on replay."""
    pending: list[tuple[str, Any]] = [("", metadata)]
    while pending:
        key, value = pending.pop()
        if isinstance(value, Mapping):
            # Facets store the field name separately, e.g. browser.domain.
            name, text = value.get("name"), value.get("text")
            if isinstance(name, str) and isinstance(text, str):
                yield name.rsplit(".", 1)[-1], text.strip()
            if _metadata_has_exclude_flag(value):
                yield "exclude_from_llm", "true"
            pending.extend((str(k), v) for k, v in value.items())
        elif isinstance(value, (list, tuple)):
            pending.extend((key, v) for v in value)
        elif isinstance(value, str) and value.strip():
            yield key, value.strip()


def _privacy_inputs(
    content: str, metadata: Mapping[str, Any],
) -> tuple[list[str], list[str], list[str], list[str], bool]:
    urls: list[str] = []
    domains: list[str] = []
    paths: list[str] = []
    texts = [content] if content else []
    restricted = is_excluded_from_llm(metadata)
    for key, value in _source_fields(metadata):
        if key == "exclude_from_llm" and value == "true":
            restricted = True
        if key in _URL_METADATA_KEYS or key in _DOMAIN_METADATA_KEYS:
            urls.append(value)
        if key in _PATH_METADATA_KEYS:
            paths.append(value)
        if key in _TEXT_METADATA_KEYS or key in _URL_METADATA_KEYS or key in _PATH_METADATA_KEYS:
            texts.append(value)
    for text in texts:
        urls.extend(_URL_RE.findall(text))
        paths.extend(_PATH_TOKEN_RE.findall(text))
    for url in urls:
        try:
            host = urlparse(url if "://" in url else f"https://{url}").hostname
        except ValueError:
            # A malformed address cannot establish permission for cloud use.
            restricted = True
            continue
        if host:
            domains.append(host.rstrip(".").lower())
    return urls, domains, paths, texts, restricted


def _match_domain_or_url_pattern(
    pattern: str,
    *,
    urls: list[str],
    domains: list[str],
) -> bool:
    pat = str(pattern or "").strip().lower()
    if not pat:
        return False

    has_path_or_query = "/" in pat or "?" in pat or "=" in pat
    if not has_path_or_query:
        for host in domains:
            if "*" in pat or "?" in pat:
                if fnmatch(host, pat):
                    return True
            elif host == pat or host.endswith(f".{pat}"):
                return True
        return False

    # URL/path/query pattern
    for url in urls:
        lowered = url.lower()
        stripped = re.sub(r"^[a-z][a-z0-9+.-]*://", "", lowered)
        if "*" in pat or "?" in pat:
            if fnmatch(lowered, pat) or fnmatch(stripped, pat) or fnmatch(stripped, f"*{pat}*"):
                return True
        elif pat in lowered or pat in stripped:
            return True
    return False


def _match_path_pattern(pattern: str, *, paths: list[str]) -> bool:
    pat = str(pattern or "").strip().lower().replace("\\", "/")
    if not pat:
        return False
    for raw_path in paths:
        normalized = raw_path.strip().lower().replace("\\", "/")
        basename = normalized.rsplit("/", 1)[-1]
        if fnmatch(normalized, pat) or fnmatch(basename, pat):
            return True
        if "/" in pat and fnmatch(f"/{normalized.lstrip('/')}", pat):
            return True
    return False


def evaluate_source_privacy(
    *,
    source_name: str = "",
    content: str = "",
    metadata: Mapping[str, Any] | None = None,
    settings: PrivacyFilterSettings | None = None,
) -> PrivacyDecision:
    """Evaluate configured sensitive domain, file path, and secret rules."""
    _ = source_name
    cfg = resolve_privacy_filter_settings(settings)
    meta = dict(metadata or {})

    urls, domains, paths, texts, restricted = _privacy_inputs(content, meta)
    fallback = (
        PrivacyDecision(action="local_only", matched_rule="exclude_from_llm", reason="explicit_local_only")
        if restricted else PrivacyDecision()
    )
    if not cfg.enabled:
        return fallback

    action: PrivacyAction = "drop" if cfg.default_action == "drop" else "local_only"
    for pattern in cfg.blocked_domain_patterns:
        if _match_domain_or_url_pattern(pattern, urls=urls, domains=domains):
            return PrivacyDecision(
                action=action,
                matched_rule=pattern,
                reason="blocked_domain_pattern",
            )

    for pattern in cfg.blocked_path_patterns:
        if _match_path_pattern(pattern, paths=paths):
            return PrivacyDecision(
                action=action,
                matched_rule=pattern,
                reason="blocked_path_pattern",
            )

    for text in texts:
        _, changed = redact_cloud_egress_text(text)
        if changed:
            return PrivacyDecision(
                action=action,
                matched_rule="secret_or_pii",
                reason="sensitive_secret_detected",
            )

    return fallback


def should_exclude_event_from_llm(
    event: Mapping[str, Any],
    *,
    is_local_provider: bool,
    settings: PrivacyFilterSettings | None = None,
) -> bool:
    """Return True if an already-stored event must be omitted from the target LLM provider."""
    if is_local_provider:
        return False
    if is_excluded_from_llm(event):
        return True
    stored = parse_event_metadata(event.get("metadata_json"))
    projected = parse_event_metadata(event.get("metadata"))
    cfg = resolve_privacy_filter_settings(settings)
    decision = evaluate_source_privacy(
        source_name=str(event.get("source") or ""),
        content=str(event.get("content") or ""),
        metadata=stored or projected,
        settings=cfg,
    )
    if decision.action != "allow":
        return True
    # When both representations are present neither may override the other's restriction.
    if stored and projected and stored != projected:
        return evaluate_source_privacy(metadata=projected, settings=cfg).action != "allow"
    return False


__all__ = [
    "requires_local_device",
    "PrivacyAction",
    "PrivacyDecision",
    "evaluate_source_privacy",
    "is_active_chat_llm_local",
    "is_excluded_from_llm",
    "is_local_llm_endpoint",
    "parse_event_metadata",
    "redact_cloud_egress_text",
    "redact_structured_for_cloud",
    "resolve_privacy_filter_settings",
    "should_exclude_event_from_llm",
]
