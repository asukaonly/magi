"""Privacy boundary for unsolicited timeline previews, independent of explicit history reads."""

from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import unquote

from ..memory.history_objects import is_page
from ..memory.privacy_filter import evaluate_source_privacy

WEB_SOURCES = frozenset(
    {
        "browser",
        "browser_history",
        "chrome_history",
        "edge_history",
        "firefox_history",
        "safari_history",
        "brave_history",
        "arc_history",
    }
)

# This is additional defense for calendar labels. The album never promotes a raw
# browser title, even when the source applied no labels and no pattern matches.
_SENSITIVE = re.compile(
    r"porn|nsfw|xvideos|xnxx|onlyfans|xxx|成人(?:内容|视频|网站)|色情|情色|成人视频|裸聊|"
    r"密码|验证码|私密|无痕|隐私浏览|病历|诊断报告|银行账户|支付密码|"
    r"\b(?:incognito|private browsing|inprivate|passwords?|passcodes?|one.time.code|"
    r"medical records?|bank statements?|adult videos?|explicit content)\b",
    re.I,
)


def sensitive_label(value: str) -> bool:
    """Recognize obvious private labels before shortening or replacing link text."""
    text = unicodedata.normalize("NFKC", unquote(value)).casefold()
    return bool(_SENSITIVE.search("".join(ch for ch in text if ch.isprintable())))


def is_browser(event: dict[str, Any]) -> bool:
    source = str(event.get("source", "")).casefold().replace("-", "_")
    if source in WEB_SOURCES or source.endswith("_history") or is_page(event):
        return True
    metadata = event.get("metadata_json") or event.get("metadata") or {}
    if not isinstance(metadata, dict):
        return False
    snapshot = metadata.get("activity_snapshot") or {}
    provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
    if (
        isinstance(provenance, dict)
        and (
            provenance.get("browser")
            or (provenance.get("canonical_url") and provenance.get("visit_id"))
        )
        and source not in {"manual_entry", "note", "chat", "history_import"}
    ):
        return True
    facets = metadata.get("source_facets")
    if isinstance(facets, dict):
        facets = [facets]
    return metadata.get("source_domain") == "browser" or (
        isinstance(facets, list)
        and any(
            isinstance(f, dict) and str(f.get("name", "")).startswith("browser.") for f in facets
        )
    )


def private_preview(event: dict[str, Any]) -> bool:
    """Apply explicit restrictions even to local, saved and experience originals."""
    web = is_browser(event)
    for metadata in (event.get("metadata_json") or {}, event.get("metadata") or {}):
        if not isinstance(metadata, dict):
            return True
        snapshot = metadata.get("activity_snapshot") or {}
        if not isinstance(snapshot, dict):
            return True
        provenance = snapshot.get("provenance") or {}
        for layer in (event, metadata, snapshot, provenance):
            if not isinstance(layer, dict):
                return True
            if (
                layer.get("confidential_hint")
                or layer.get("privacy_labels")
                or layer.get("privacy_level") in ("private", "sensitive", "confidential")
                or layer.get("is_private")
                or layer.get("incognito")
            ):
                return True
            if web and any(
                isinstance(value := layer.get(field), str) and sensitive_label(value)
                for field in ("title", "summary", "content", "domain", "url", "canonical_url")
            ):
                return True
        if web:
            decision = evaluate_source_privacy(content=event.get("content", ""), metadata=metadata)
            # Device-local history may still be read on that device. Model eligibility
            # is stricter and is checked separately on each original.
            if decision.action != "allow" and decision.reason != "explicit_local_only":
                return True
    return False
