"""Validate a small, source-specific field allowlist. No raw payload is an excerpt."""

from __future__ import annotations

import re
from typing import Any
import unicodedata
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

from magi_plugin_sdk.storage_models.source_facets import declared_source_facets

from ...media.source_presentation import source_facts
from ...memory.l2.experiences.curation import digest
from ...memory.personal_history import Event
from ...memory.privacy_filter import redact_cloud_egress_text
from ..passive import sensitive_label
from ..period_text import moment_title, preview_text
from .material import Fact, Family
from .observations import observation, visible_navigation
from .selection import candidate

_UNSAFE = re.compile(
    r"@|://|\\|(?:^|[\s(])(?:~?/[^\s]|[A-Za-z]:/)|[?&]\w+=|"
    r"\b(?:cookie|token|bearer|secret|passwd|otp|inbox|password|sessionid)\b|"
    r"(?:\b[\w.-]+\.(?:com|net|org|io|cn|dev|app|me|co|ai)\b)|"
    r"(?:\d[ -]?){9,}|[a-z0-9_-]{36,}|收件箱|验证码|银行卡|密钥|登录|支付中心",
    re.IGNORECASE,
)
_INTERNAL = re.compile(
    r"(?:^|[/.])(?:localhost|local|internal|intranet|corp|private|mail|inbox|accounts?|login|oauth|"
    r"auth|profile|settings|billing|payments?|checkout|bank|signin|admin|webmail|sso|"
    r"messages|direct|orders|passwords?|myactivity|credentials)(?:[/.]|$)",
    re.I,
)
_PRIVATE_TITLE = re.compile(
    r"账单|账号|账户|收件|付款|支付|订单|财务|发票|薪资|工资|护照|病历|诊断|体检|住址|"
    r"身份证|医院|个人中心|私信|隐私|成人|裸聊|番号|色情|(?:\d+[号室栋层]|丁目)|"
    r"\b(?:banking|billing|receipt|invoices?|orders?|passport|account|vpn|payroll|"
    r"private messages?|appointment|credentials?|nsfw|explicit|porn|hentai|adult only)\b|"
    r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,20}\b|[a-z0-9_.-]+/[a-z0-9_.-]+",
    re.I,
)
_OPERATION = {
    "commit",
    "initial_commit",
    "merge_commit",
    "amend",
    "merge",
    "checkout",
    "pull",
    "rebase",
    "reset",
    "clone",
    "branch",
    "cherry-pick",
    "stash",
}


def _safe(value: object, limit: int = 180) -> bool:
    return bool(
        isinstance(value, str)
        and value
        and len(value) <= limit
        and value.isprintable()
        and not sensitive_label(value)
        and not _UNSAFE.search(unicodedata.normalize("NFKC", unquote(value)))
        and not redact_cloud_egress_text(value)[1]
        and preview_text(value, limit) == value
    )


def _facets(event: Event, names: set[str]) -> dict[str, str] | None:
    values: dict[str, str] = {}
    for facet in declared_source_facets(event):
        name, value = facet.facet_name, facet.text_value
        if name in names and (not value or values.setdefault(name, value) != value):
            return None
    return values


def _browser(event: Event, provenance: dict[str, Any], connection: str) -> Fact | None:
    facts = source_facts(event)
    if not facts or facts.kind != "browser" or not facts.title or not _safe(facts.title):
        return None
    if not moment_title(facts.title, event["source"]) or _PRIVATE_TITLE.search(
        unicodedata.normalize("NFKC", unquote(facts.title))
    ):
        return None
    values = _facets(
        event,
        {
            "browser.url",
            "browser.navigation",
            "browser.page_kind",
            "browser.page_key",
            "browser.route_start",
            "browser.route_end",
            "browser.search_term",
        },
    )
    if values is None:
        return None
    url = provenance.get("canonical_url")
    if (
        not isinstance(url, str)
        or not facts.domain
        or values.get("browser.url", url) != url
        or not url.isprintable()
        or "\\" in url
        or sensitive_label(url)
    ):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if (
        parts.scheme != "https"
        or not host
        or host != parts.netloc.lower()
        or host.removeprefix("www.") != facts.domain.casefold().removeprefix("www.")
        or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,24}", host)
        or _INTERNAL.search(host + unquote(parts.path))
    ):
        return None
    for name, value in values.items():
        if name != "browser.url" and provenance.get(name.split(".")[1]) != value:
            return None
    if not visible_navigation(provenance):
        return None
    count = provenance.get("merged_visit_count", facts.visit_count or 1)
    if type(count) is not int or count < 1 or facts.visit_count not in (None, count):
        return None
    if count > 1:
        return Fact("title", facts.title, origin="grouped")
    # Never manufacture a revisit from a title, a burst ID or an old canonical
    # URL which may have lost the page fragment.
    page = values.get("browser.page_key", "")
    profile = provenance.get("profile")
    key = ""
    if page and not re.fullmatch("[a-f0-9]{64}", page):
        return None
    if page and provenance.get("visit_id") and isinstance(profile, str) and profile.strip():
        key = digest([event["source"], connection, profile, page])
    # A title grant never grants arbitrary path/query text. Use the typed
    # context only when the visible title independently contains the labels.
    kind = values.get("browser.page_kind")
    if kind == "directions":
        start, end = values.get("browser.route_start"), values.get("browser.route_end")
        if (
            start
            and end
            and start != end
            and _safe(start, 96)
            and _safe(end, 96)
            and start in facts.title
            and end in facts.title
        ):
            return Fact("directions", facts.title, object_key=key)
    term = values.get("browser.search_term")
    if kind == "search" and term and _safe(term, 96) and term in facts.title:
        return Fact("search", facts.title, object_key=key)
    return Fact("title", facts.title, object_key=key)


def _track(event: Event, zone: ZoneInfo, provenance: dict[str, Any]) -> Fact | None:
    row = observation(event, zone, web=False, local_read=True)
    facts = source_facts(event)
    if not row or not facts or facts.kind != "music" or not _safe(row.label, 100):
        return None
    artist, album = facts.artist or "", facts.album or ""
    if (artist and not _safe(artist, 100)) or (album and not _safe(album, 100)):
        return None
    if album and provenance.get("album_name", album) != album:
        return None
    origin = row.origin
    if origin == "other" and provenance.get("origin") in ("playlist", "manual", "liked", "local"):
        origin = provenance["origin"]
    return Fact(
        "track",
        row.label,
        artist,
        object_key=digest([row.stream, row.object_id]),
        album=album,
        disc=row.disc,
        position=row.position,
        origin=origin,
        weak=origin in ("radio", "playlist"),
    )


def _git(event: Event, provenance: dict[str, Any], connection: str) -> Fact | None:
    kind, name = provenance.get("operation_kind"), provenance.get("repo_name")
    if (
        not isinstance(kind, str)
        or kind not in _OPERATION
        or not isinstance(name, str)
        or not _safe(name, 80)
        or "/" in name
        or provenance.get("sensitive_redacted")
    ):
        return None
    values = _facets(event, {"git.repository_key", "git.operation", "git.target_commit"})
    if (
        not values
        or values.get("git.operation") != kind
        or not re.fullmatch("[a-f0-9]{64}", values.get("git.repository_key", ""))
    ):
        return None
    messages = provenance.get("representative_messages")
    subject = ""
    if (
        kind in ("commit", "initial_commit", "merge_commit", "amend")
        and isinstance(messages, list)
        and len(messages) == 1
        and _safe(messages[0])
    ):
        subject = messages[0].partition(": ")[2]
    return Fact(
        "operation",
        name,
        subject,
        origin=kind,
        object_key=digest([connection, values["git.repository_key"]]),
    )


def _message_links(event: Event, owner: str) -> tuple[str, str]:
    """Keep explicit reply identities scoped. No inference from temporal adjacency."""
    data = event["metadata_json"].get("history_import")
    if not isinstance(data, dict):
        return "", ""
    scope = (owner, event.get("session_id"), data.get("source_id"), data.get("file_fingerprint"))
    if not all(isinstance(field, str) and field.strip() for field in scope):
        return "", ""

    def key(value: object) -> str:
        return digest([*scope, value]) if isinstance(value, str) and value.strip() else ""

    return key(data.get("message_key")), key(data.get("parent_message_key"))


def material_fact(event: Event, family: Family, zone: ZoneInfo, owner: str) -> Fact | None:
    """Only project personal records that already passed visibility and omission checks."""
    metadata = event["metadata_json"]
    if family in ("notes", "chat"):
        pick = candidate(
            event,
            owner=owner,
            zone=zone,
            include_chat=family == "chat",
            saved=False,
            experience_id=None,
            include_lookups=True,
        )
        if not pick or pick.photo_connection or not _safe(pick.text):
            return None
        if family == "notes":
            return Fact("note", pick.text)
        message, reply = _message_links(event, owner)
        return Fact("words", pick.text, message_key=message, reply_to=reply)
    snapshot = metadata.get("activity_snapshot")
    provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
    connection = metadata.get("source_connection_id")
    if (
        not isinstance(provenance, dict)
        or not isinstance(connection, str)
        or not connection.strip()
        or provenance.get("source_connection_id", connection) != connection
    ):
        return None
    if family == "browser":
        return _browser(event, provenance, connection)
    if family == "music":
        return _track(event, zone, provenance)
    return _git(event, provenance, connection)
