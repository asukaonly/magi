"""Reduce governed originals to typed inputs for monthly activity grouping."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import re
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from magi_plugin_sdk.storage_models.source_facets import declared_source_facets

from ...media.source_presentation import source_facts
from ...memory.l2.experiences.curation import digest
from ...memory.personal_history import Event
from ...memory.privacy_filter import redact_cloud_egress_text, should_exclude_event_from_llm
from ..passive import is_browser, sensitive_label
from ..period_moments import personal_record
from ..period_text import preview_text

MUSIC_SOURCES = frozenset({"netease_music", "music", "apple_music", "spotify", "qq_music"})
Kind = Literal["music", "genre", "project", "reading"]
Section = Literal["overview", "code", "reviews", "issues", "changes", "releases", "checks", "docs"]
Origin = Literal[
    "radio", "playlist", "search", "artist", "album", "manual", "liked", "local", "other"
]
Stream = tuple[str, str, str]

_REPOSITORIES = {"github.com", "gitlab.com", "gitee.com"}
_DOCS = {
    "developer.mozilla.org": "MDN",
    "docs.python.org": "Python",
    "doc.rust-lang.org": "Rust",
    "react.dev": "React",
    "vuejs.org": "Vue",
    "www.typescriptlang.org": "TypeScript",
}
_SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}")
_VERSION = re.compile(r"v?\d{1,4}\.\d{1,4}\.\d{1,4}")
_SECTIONS: dict[str, Section] = {
    "actions": "checks",
    "issues": "issues",
    "pull": "reviews",
    "pulls": "reviews",
    "releases": "releases",
    "tree": "code",
    "blob": "code",
    "commits": "changes",
    "commit": "changes",
    "tags": "releases",
}


@dataclass(frozen=True, slots=True)
class Observation:
    event_id: str
    timestamp: float
    day: date
    stream: Stream
    kind: Kind
    subject: str
    title: str
    object_id: str
    label: str
    origin: Origin = "other"
    genre: str | None = None
    section: Section | None = None
    album_key: str | None = None
    disc: int | None = None
    position: int | None = None
    artist_key: str = ""

    @property
    def queued(self) -> bool:
        return self.origin in ("radio", "playlist")


_MUSIC_ORIGINS: dict[str, Origin] = {
    "search": "search",
    "artist": "artist",
    "album": "album",
    "manual": "manual",
    "liked": "liked",
    "likeMusic": "liked",
    "local": "local",
}


def _origin(raw: object, typed: object) -> Origin:
    # Queue evidence wins if two different source fields disagree.
    for value in (raw, typed):
        if value in ("userfm", "fm", "radio", "autoplay", "queue", "personal_fm"):
            return "radio"
    for value in (raw, typed):
        if value in ("playlist", "myCreatePlaylist", "playlistHandoff"):
            return "playlist"
    for value in (typed, raw):
        if isinstance(value, str) and value in _MUSIC_ORIGINS:
            return _MUSIC_ORIGINS[value]
    return "other"


def single_navigation(provenance: dict[str, object], count: int | None) -> bool:
    """Do not count merged bursts, frames, redirects or reloads as independent visits."""
    if count not in (None, 1) or provenance.get("merged_visit_count", 1) != 1:
        return False
    return visible_navigation(provenance)


def visible_navigation(provenance: dict[str, object]) -> bool:
    """Reject automatic navigation without losing the title of a historical burst."""
    if provenance.get("navigation") in ("reload", "redirect", "subframe", "start"):
        return False
    raw = provenance.get("transition")
    if raw is None or raw == "":
        return True
    try:
        transition = int(str(raw))
    except ValueError:
        return False
    return not (transition & 0xC0000000) and transition & 0xFF not in {3, 4, 6, 8}


def _position(value: object) -> int | None:
    return value if type(value) is int and 0 < value < 10000 else None


def music_source(event: Event) -> bool:
    metadata = event.get("metadata_json")
    if not isinstance(metadata, dict):
        return event["source"] in MUSIC_SOURCES
    if event["source"] in MUSIC_SOURCES or metadata.get("source_domain") == "music":
        return True
    facets = metadata.get("source_facets")
    if isinstance(facets, dict):
        facets = [facets]
    return isinstance(facets, list) and any(
        isinstance(f, dict) and str(f.get("name", "")).startswith("music.") for f in facets
    )


def _plain(value: str | None) -> bool:
    return bool(
        value
        and value.isprintable()
        and len(value) <= 100
        and value.strip() == value
        and preview_text(value) == value
        and not sensitive_label(value)
        and not redact_cloud_egress_text(value)[1]
    )


def _site(url: str, domain: str) -> tuple[Kind, str, str, str, str, Section] | None:
    """Use a small set of known site structures. Never return page titles, paths or owners."""
    if not url.isprintable() or "\\" in url or sensitive_label(url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if (
        parts.scheme != "https"
        or not host
        or parts.netloc.lower() != host
        or host != domain.casefold()
        or parts.query
        or parts.fragment
    ):
        return None
    path = parts.path.strip("/").split("/")
    if any(p in {"", ".", ".."} for p in path):
        return None
    page_key = digest([host, path])
    if host in _DOCS:
        if len(path) < 2 or path[0] in {"login", "search", "account", "users"}:
            return None
        return "reading", host, _DOCS[host], page_key, "", "docs"
    if host not in _REPOSITORIES or len(path) < 2:
        return None
    owner, repo, *tail = path
    if not _SLUG.fullmatch(owner) or not _SLUG.fullmatch(repo) or not _plain(repo):
        return None
    if owner.casefold() in {
        "orgs",
        "users",
        "settings",
        "account",
        "login",
        "search",
        "notifications",
        "marketplace",
        "topics",
        "features",
        "explore",
    }:
        return None
    if tail and tail[0] not in _SECTIONS:
        return None
    version = ""
    if len(tail) == 3 and tail[:2] == ["releases", "tag"] and _VERSION.fullmatch(tail[2]):
        version = tail[2]
    section: Section = _SECTIONS[tail[0]] if tail else "overview"
    return (
        "project",
        digest([host, owner.casefold(), repo.casefold()]),
        repo,
        page_key,
        version,
        section,
    )


def observation(
    event: Event, zone: ZoneInfo, *, web: bool, local_read: bool = False
) -> Observation | None:
    """Drop restricted inputs before counting. Never send untyped plugin metadata to a selector."""
    metadata = event.get("metadata_json")
    if not isinstance(metadata, dict) or event.get("deleted_at") is not None:
        return None
    connection = metadata.get("source_connection_id")
    if not isinstance(connection, str) or not connection.strip():
        return None
    snapshot = metadata.get("activity_snapshot")
    if not isinstance(snapshot, dict) or not isinstance(prov := snapshot.get("provenance"), dict):
        return None
    if prov.get("source_connection_id", connection) != connection:
        return None
    browser = is_browser(event)
    if browser and not web:
        return None
    facts = source_facts(event)
    if not facts or browser != (facts.kind == "browser") or facts.kind == "photo":
        return None
    fields: dict[str, str] = {}
    for facet in declared_source_facets(event):
        name, value = facet.facet_name, facet.text_value
        if value and name in {
            "music.track_id",
            "music.artist_id",
            "music.album_id",
            "browser.url",
            "music.genre",
            "music.origin",
            "music.metadata_status",
            "browser.navigation",
            "browser.page_key",
        }:
            if fields.setdefault(name, value) != value:
                return None
    key, stamp, source = event["event_id"], event["timestamp"], event["source"]
    day = datetime.fromtimestamp(stamp, zone).date()
    if browser:
        if not single_navigation(prov, facts.visit_count):
            return None
        if fields.get("browser.navigation", prov.get("navigation")) != prov.get("navigation"):
            return None
        profile = prov.get("profile")
        url = prov.get("canonical_url")
        if not isinstance(profile, str) or not profile.strip() or not isinstance(url, str):
            return None
        if fields.get("browser.url", url) != url or not facts.domain:
            return None
        identity = _site(url, facts.domain)
        if not identity or (facts.title and sensitive_label(facts.title)):
            return None
        kind, subject, name, page, version, section = identity
        if exact := fields.get("browser.page_key"):
            if prov.get("page_key") != exact or not re.fullmatch("[a-f0-9]{64}", exact):
                return None
            page = digest([page, exact])
        observation = Observation(
            key,
            stamp,
            day,
            (source, connection, profile),
            kind,
            subject,
            name,
            page,
            version,
            section=section,
        )
    else:
        if (
            prov.get("metadata_status") == "missing"
            or fields.get("music.metadata_status") == "missing"
        ):
            return None
        track = fields.get("music.track_id")
        if not track or not facts.title or not _plain(facts.title):
            return None
        if (
            str(prov.get("track_id", track)) != track
            or prov.get("track_name", facts.title) != facts.title
        ):
            return None
        artist = facts.artist or ""
        if artist and (not _plain(artist) or prov.get("artist_name", artist) != artist):
            return None
        artist_id = fields.get("music.artist_id")
        if artist_id and str(prov.get("artist_id", artist_id)) != artist_id:
            return None
        subject = (
            digest(["artist", artist_id or artist.casefold()])
            if artist
            else digest(["track", track])
        )
        raw_origin = prov.get("play_source")
        typed_origin = fields.get("music.origin", prov.get("origin"))
        if typed_origin != prov.get("origin", typed_origin):
            return None
        genre = fields.get("music.genre")
        album_id = fields.get("music.album_id")
        if album_id and str(prov.get("album_id", "")) != album_id:
            return None
        observation = Observation(
            key,
            stamp,
            day,
            (source, connection, ""),
            "music",
            subject,
            artist or facts.title,
            track,
            facts.title,
            _origin(raw_origin, typed_origin),
            genre if _plain(genre) else None,
            album_key=digest(["album", album_id]) if album_id else None,
            disc=_position(prov.get("disc_number")),
            position=_position(prov.get("track_number")),
            artist_key=digest([source, connection, "artist", artist_id])
            if artist and artist_id
            else "",
        )
    # Aggregates are the same in both arms. A display-only original must not even
    # contribute an occurrence count, a date or a baseline to a model-eligible group.
    if not personal_record(event) or (
        not local_read and should_exclude_event_from_llm(event, is_local_provider=False)
    ):
        return None
    return observation
