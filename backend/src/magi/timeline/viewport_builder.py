"""Scale-aware timeline viewport assembly."""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from typing import Any

from magi.events.source_activity_snapshot import activity_snapshot_from_metadata
from magi.identity.defaults import CANONICAL_LOCAL_USER

from ..core.logger import get_logger
from ..memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ..memory.l2.experiences.authority import intersect_episode_members
from ..memory.personal_history import PersonalHistory
from .cluster_builder import TimelineClusterBuilder
from .context_bundle_builder import TimelineContextBundleBuilder
from .device_reads import readable_sources
from .presentation_text import display_text, readable_label
from .query_interpreter import TimelineQueryInterpretation, TimelineQueryInterpreter
from .state_band_builder import TimelineStateBandBuilder
from .viewport_clusters import TimelineClusterPresentationBuilder
from .viewport_experiences import TimelineExperienceLinker
from .viewport_i18n import normalize_locale, source_label, timeline_t
from .viewport_overview import TimelineOverviewBuilder
from .viewport_state_summary import TimelineStateSummaryBuilder
from .viewport_themes import ThemeCardBuilder
from .period_moments import latest_record_preview
from .period_review import TimelinePeriodReviewBuilder

logger = get_logger("magi.timeline.viewport_builder")
_CANONICAL_SELF_ENTITY_ID = f"user:{CANONICAL_LOCAL_USER}"

# Upper bound on raw L1 events pulled per viewport window. Previously
# hardcoded at 500, which silently truncated power-user days (screen-time
# source at 1 event / 30s = 2880/day). 5000 covers the realistic worst
# case for a single day and is still cheap to pull from sqlite + send to
# the frontend. When we hit the cap we log a warning so it's visible in
# ops — the viewport itself doesn't surface this to the UI yet.
EVENT_QUERY_LIMIT = 5000


@dataclass(frozen=True)
class ViewportSourceData:
    events: list[dict[str, Any]]
    summaries: list[dict[str, Any]]
    assertions: list[dict[str, Any]]
    snapshots: list[dict[str, Any]]
    episodes: list[dict[str, Any]]
    restricted: bool = False
    events_truncated: bool = False
    hybrid_matched_event_ids: frozenset[str] = field(default_factory=frozenset)
    episode_members: dict[str, set[str]] | None = None


@dataclass(frozen=True)
class ViewportDerivedData:
    state_bands: list[dict[str, Any]]
    state_markers: list[dict[str, Any]]
    state_transitions: list[dict[str, Any]]
    reflections: list[dict[str, Any]]
    clusters: list[dict[str, Any]]
    raw_events: list[dict[str, Any]]
    source_mix: list[dict[str, Any]]
    theme_cards: list[dict[str, Any]]
    overview: dict[str, Any]
    state_summary: dict[str, Any]
    place_hints: list[str]


@dataclass(frozen=True)
class ViewportStateData:
    state_bands: list[dict[str, Any]]
    state_markers: list[dict[str, Any]]
    state_transitions: list[dict[str, Any]]
    state_summary: dict[str, Any]


@dataclass(frozen=True)
class ViewportActivityData:
    reflections: list[dict[str, Any]]
    clusters: list[dict[str, Any]]
    raw_events: list[dict[str, Any]]
    source_mix: list[dict[str, Any]]
    theme_cards: list[dict[str, Any]]
    overview: dict[str, Any]


class TimelineViewportBuilder:
    """Assemble scale-aware viewport payloads from memory layers."""

    def __init__(
        self,
        *,
        l1_store: Any,
        l2_store: Any | None = None,
        l3_store: Any | None = None,
        l4_store: Any | None = None,
        entity_catalog: Any | None = None,
        location_resolver: Any | None = None,
        archive_search: Any | None = None,
    ) -> None:
        self._l1 = l1_store
        self._l2 = l2_store
        self._l3 = l3_store
        self._l4 = l4_store
        self._archives = archive_search
        # Prefer canonical entity names to summary sentences in theme chips.
        self._entity_catalog = entity_catalog
        # Optional LocationResolver. When wired, viewport responses include
        # ``place_hints`` (top labels for the period) which the Hero renders
        # as the "◦ 在 X" line. Without it we just omit the field.
        self._location_resolver = location_resolver
        self._state_band_builder = TimelineStateBandBuilder()
        self._state_summary_builder = TimelineStateSummaryBuilder()
        self._cluster_builder = TimelineClusterBuilder()
        self._cluster_presentation_builder = TimelineClusterPresentationBuilder()
        self._query_interpreter = TimelineQueryInterpreter()
        self._context_bundle_builder = TimelineContextBundleBuilder(
            l1_store=l1_store,
            l2_store=l2_store,
            l3_store=l3_store,
            l4_store=l4_store,
        )
        # Theme card assembly is split out to viewport_themes.py — see
        # that module for the priority order (entities → reflections →
        # cluster labels). Stateless across calls; constructed once with
        # the catalog reference.
        self._theme_card_builder = ThemeCardBuilder(entity_catalog=entity_catalog)
        self._overview_builder = TimelineOverviewBuilder()

    async def build_viewport(
        self,
        *,
        scale: str,
        start: float,
        end: float,
        query: str | None = None,
        timezone: str | None = None,
        focus: str = "self",
        locale: str = "en",
        history: PersonalHistory | None = None,
    ) -> dict[str, Any]:
        locale = normalize_locale(locale)
        interpreted_query = self._query_interpreter.interpret(query=query, start=start, end=end)
        restricted = history if history is not None and history.client_id != "local-owner" else None
        if scale in ('week', 'month'):
            return await TimelinePeriodReviewBuilder(l1_store=self._l1, l3_store=self._l3).build(
                scale=scale, query=interpreted_query, timezone=timezone, locale=locale,
                query_text=query, focus=focus, history=history,
            )
        sources = await self._load_viewport_sources(scale=scale, query=interpreted_query)
        if restricted:
            sources = await readable_sources(restricted, sources)
        sources = self._filter_viewport_sources(sources, interpreted_query)
        if scale == "day" and history is not None and sources.episodes and history.memory.l2 is not None:
            try:
                async with history.memory.memory_operation_guard():
                    members = await intersect_episode_members(
                        history,
                        episode_ids=[ep["episode_id"] for ep in sources.episodes if ep.get("episode_id")],
                        event_ids=[row["event_id"] for row in sources.events if row.get("event_id")],
                    )
                sources = replace(sources, episode_members=members)
            except Exception as exc:
                logger.warning("Episode membership unavailable; showing originals", error_type=type(exc).__name__)
                sources = replace(sources, episodes=[])
        derived = await self._derive_viewport_data(
            scale=scale,
            query=interpreted_query,
            sources=sources,
            locale=locale,
        )
        if scale == "day" and history is not None:
            try:
                linked = await TimelineExperienceLinker.decorate(
                    derived.clusters, history=history,
                    episode_members=sources.episode_members,
                    event_ids=[event["event_id"] for event in sources.events if event.get("event_id")],
                )
                derived = replace(derived, clusters=linked)
            except Exception as exc:
                logger.warning(
                    "Timeline experience decoration failed; rendering clusters without links",
                    error_type=type(exc).__name__,
                )
        response = self._build_viewport_response(
            scale=scale,
            query_text=query,
            timezone=timezone,
            focus=focus,
            locale=locale,
            query=interpreted_query,
            sources=sources,
            derived=derived,
        )

        if scale == "day" and history and not query and not sources.events and not derived.clusters:
            # Preview only the single latest authorized record and respect hidden activity.
            try:
                rows, _, partial = await history.page(end=time.time(), limit=1)
                if rows and not partial:
                    timestamp = float(rows[0]["timestamp"])
                    if not start <= timestamp < end:
                        response["latest_record_at"] = timestamp
                        if preview := await latest_record_preview(history, rows[0]):
                            response["latest_record_preview"] = preview
            except Exception as exc:
                logger.debug("Latest visible timeline day unavailable", error_type=type(exc).__name__)
        return response

    async def _load_viewport_sources(
        self,
        *,
        scale: str,
        query: TimelineQueryInterpretation,
    ) -> ViewportSourceData:
        window = {"start": query.start, "end": query.end}
        event_result, summaries, assertions, snapshots, episodes, hybrid_events = await asyncio.gather(
            self._load_events(**window),
            self._load_summaries(**window),
            self._load_assertions(**window),
            self._load_snapshots(**window),
            self._load_episodes(**window) if scale in ("day", "week") else asyncio.sleep(0, result=[]),
            self._search_events_hybrid(query) if query.has_filters and query.search_query else asyncio.sleep(0, result=[]),
        )
        events, events_truncated = event_result
        hybrid_matched_ids: set[str] = set()
        if hybrid_events:
            seen_ids = {str(ev.get("event_id") or "") for ev in events}
            for item in hybrid_events:
                eid = str(item.get("event_id") or "")
                if not eid:
                    continue
                hybrid_matched_ids.add(eid)
                if eid not in seen_ids:
                    events.append(item)
                    seen_ids.add(eid)
            events.sort(key=lambda item: float(item.get("timestamp") or 0.0), reverse=True)
        return ViewportSourceData(
            events=events,
            summaries=summaries,
            assertions=assertions,
            snapshots=snapshots,
            episodes=episodes,
            events_truncated=events_truncated,
            hybrid_matched_event_ids=frozenset(hybrid_matched_ids),
        )

    def _filter_viewport_sources(
        self,
        sources: ViewportSourceData,
        query: TimelineQueryInterpretation,
    ) -> ViewportSourceData:
        return ViewportSourceData(
            events=self._filter_events(
                sources.events,
                query,
                hybrid_matched_ids=sources.hybrid_matched_event_ids,
            ),
            restricted=sources.restricted, summaries=self._filter_summaries(sources.summaries, query),
            assertions=sources.assertions,
            snapshots=sources.snapshots,
            episodes=sources.episodes,
            events_truncated=sources.events_truncated,
            hybrid_matched_event_ids=sources.hybrid_matched_event_ids,
        )

    async def _derive_viewport_data(
        self,
        *,
        scale: str,
        query: TimelineQueryInterpretation,
        sources: ViewportSourceData,
        locale: str,
    ) -> ViewportDerivedData:
        state_data = self._derive_state_data(query=query, sources=sources, locale=locale)
        activity_data, place_hints = await asyncio.gather(
            self._derive_activity_data(
                scale=scale,
                query=query,
                sources=sources,
                state_markers=state_data.state_markers,
                locale=locale,
            ),
            asyncio.sleep(0, result=[]) if sources.restricted else self._resolve_place_hints(start=query.start, end=query.end),
        )
        return ViewportDerivedData(
            state_bands=state_data.state_bands,
            state_markers=state_data.state_markers,
            state_transitions=state_data.state_transitions,
            reflections=activity_data.reflections,
            clusters=activity_data.clusters,
            raw_events=activity_data.raw_events,
            source_mix=activity_data.source_mix,
            theme_cards=activity_data.theme_cards,
            overview=activity_data.overview,
            state_summary=state_data.state_summary,
            place_hints=place_hints,
        )

    def _derive_state_data(
        self,
        *,
        query: TimelineQueryInterpretation,
        sources: ViewportSourceData,
        locale: str,
    ) -> ViewportStateData:
        state_bands, state_markers = self._state_band_builder.build(
            start=query.start,
            end=query.end,
            summaries=sources.summaries,
            assertions=sources.assertions,
            snapshots=sources.snapshots,
            locale=locale,
        )
        state_transitions = self._build_state_transitions(sources.assertions)
        state_summary = self._state_summary_builder.build(
            state_bands=state_bands,
            state_markers=state_markers,
            state_transitions=state_transitions,
            locale=locale,
        )
        return ViewportStateData(
            state_bands=state_bands,
            state_markers=state_markers,
            state_transitions=state_transitions,
            state_summary=state_summary,
        )

    async def _derive_activity_data(
        self,
        *,
        scale: str,
        query: TimelineQueryInterpretation,
        sources: ViewportSourceData,
        state_markers: list[dict[str, Any]],
        locale: str,
    ) -> ViewportActivityData:
        reflections = self._build_reflections(
            summaries=sources.summaries,
            start=query.start,
            end=query.end,
            locale=locale,
        )
        clusters = self._build_clusters_for_viewport(
            scale=scale,
            sources=sources,
            query=query,
            locale=locale,
        )
        raw_events = self._build_raw_events_for_scale(scale, sources.events, locale=locale)
        source_mix = self._build_source_mix(
            events=sources.events,
            clusters=clusters,
            locale=locale,
        )
        theme_cards = await self._build_theme_cards(reflections, clusters, locale)
        overview = self._overview_builder.build(
            scale=scale,
            period_start=query.start,
            period_end=query.end,
            events=sources.events,
            summaries=[] if query.has_filters else sources.summaries,
            clusters=clusters,
            reflections=reflections,
            raw_events=raw_events,
            state_markers=state_markers,
            source_mix=source_mix,
            locale=locale,
        )
        return ViewportActivityData(
            reflections=reflections,
            clusters=clusters,
            raw_events=raw_events,
            source_mix=source_mix,
            theme_cards=theme_cards,
            overview=overview,
        )

    async def _build_theme_cards(
        self,
        reflections: list[dict[str, Any]],
        clusters: list[dict[str, Any]],
        locale: str,
    ) -> list[dict[str, Any]]:
        return await self._theme_card_builder.build(
            reflections=reflections,
            clusters=clusters,
            locale=locale,
        )

    def _build_clusters_for_viewport(
        self,
        *,
        scale: str,
        sources: ViewportSourceData,
        query: TimelineQueryInterpretation,
        locale: str,
    ) -> list[dict[str, Any]]:
        if scale == "hour":
            return []
        clusters = self._cluster_builder.build(
            sources.events,
            scale=scale,
            episodes=sources.episodes,
            episode_members=sources.episode_members,
        )
        return self._cluster_presentation_builder.prepare(
            clusters,
            events=sources.events,
            summaries=sources.summaries,
            start=query.start,
            end=query.end,
            locale=locale,
        )

    def _build_raw_events_for_scale(
        self,
        scale: str,
        events: list[dict[str, Any]],
        *,
        locale: str,
    ) -> list[dict[str, Any]]:
        if scale != "hour":
            return []
        return [self._to_raw_event(event, locale=locale) for event in events]

    def _build_viewport_response(
        self,
        *,
        scale: str,
        query_text: str | None,
        timezone: str | None,
        focus: str,
        locale: str,
        query: TimelineQueryInterpretation,
        sources: ViewportSourceData,
        derived: ViewportDerivedData,
    ) -> dict[str, Any]:
        return {
            "viewport": {
                "scale": scale,
                "start": float(query.start),
                "end": float(query.end),
                "focus": focus,
                "query": query_text,
                "timezone": timezone,
                "locale": locale,
            },
            "summary": {
                "cluster_count": len(derived.clusters),
                "event_count": len(sources.events),
                "events_truncated": bool(sources.events_truncated),
                "dominant_modes": [cluster["dominant_mode"] for cluster in derived.clusters[:3]],
            },
            "overview": derived.overview,
            "state_summary": derived.state_summary,
            "state_bands": derived.state_bands,
            "state_markers": derived.state_markers,
            "state_transitions": derived.state_transitions,
            "source_mix": derived.source_mix,
            "theme_cards": derived.theme_cards,
            "place_hints": derived.place_hints,
            "clusters": derived.clusters,
            "episodes": sources.episodes if scale in ("day", "week") else [],
            "reflections": derived.reflections if scale == "month" else [],
            "raw_events": derived.raw_events,
        }

    async def build_context_bundle(
        self, *, anchor: dict[str, Any], history: PersonalHistory | None = None,
    ) -> dict[str, Any]:
        return await self._context_bundle_builder.build(anchor=anchor, history=history)

    async def _load_events(self, *, start: float, end: float) -> tuple[list[dict[str, Any]], bool]:
        if self._l1 is None:
            return [], False
        events = list(
            await self._l1.query_events(
                start_time=start,
                end_time=end,
                limit=EVENT_QUERY_LIMIT,
                l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
            )
        )
        truncated = len(events) >= EVENT_QUERY_LIMIT
        if truncated:
            logger.warning(
                "Timeline viewport hit event-query limit; clusters and themes may be incomplete",
                limit=EVENT_QUERY_LIMIT,
                window_start=start,
                window_end=end,
                window_hours=round((end - start) / 3600, 1),
            )
        if self._archives is not None and not truncated:
            archived_events = await self._load_archived_l1_events(start=start, end=end)
            if archived_events:
                seen_ids = {str(ev.get("event_id") or "") for ev in events}
                for archived in archived_events:
                    if archived["event_id"] not in seen_ids:
                        events.append(archived)
                        seen_ids.add(archived["event_id"])
                events.sort(key=lambda item: float(item.get("timestamp") or 0.0), reverse=True)
        return events, truncated

    async def _search_events_hybrid(
        self,
        query: TimelineQueryInterpretation,
    ) -> list[dict[str, Any]]:
        """Run FTS5 BM25 + vector + cold-archive search for a timeline text query."""
        candidate_ids: list[str] = []
        seen_ids: set[str] = set()
        results: list[dict[str, Any]] = []

        if self._l1 is not None and query.search_query:
            if hasattr(self._l1, "bm25_search"):
                try:
                    bm25_hits = await self._l1.bm25_search(
                        query.search_query,
                        limit=100,
                        start_time=query.start,
                        end_time=query.end,
                        l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
                    )
                    for event_id, _score in bm25_hits or []:
                        eid = str(event_id)
                        if eid and eid not in seen_ids:
                            seen_ids.add(eid)
                            candidate_ids.append(eid)
                except Exception as exc:
                    logger.debug("Timeline FTS5 search skipped", error=str(exc))

            if hasattr(self._l1, "vector_search"):
                try:
                    vec_hits = await self._l1.vector_search(
                        query=query.search_query,
                        limit=50,
                    )
                    for hit in vec_hits or []:
                        eid = str(getattr(hit, "entity_id", "") or "").split("::", 1)[0]
                        if eid and eid not in seen_ids:
                            seen_ids.add(eid)
                            candidate_ids.append(eid)
                except Exception as exc:
                    logger.debug("Timeline vector search skipped", error=str(exc))

            if candidate_ids and hasattr(self._l1, "fetch_events"):
                try:
                    hydrated = await self._l1.fetch_events(
                        candidate_ids,
                        time_start=query.start,
                        time_end=query.end,
                        l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
                    )
                    results.extend(hydrated)
                except Exception as exc:
                    logger.debug("Timeline hybrid hydration skipped", error=str(exc))

        if self._archives is not None and query.search_query:
            try:
                archived = await self._archives.search(
                    query=query.search_query,
                    layer="l1",
                    start_time=query.start,
                    end_time=query.end,
                    limit=100,
                )
                present = {str(ev.get("event_id") or "") for ev in results}
                for item in archived.items:
                    if item.record_id in present:
                        continue
                    results.append(
                        {
                            "event_id": item.record_id,
                            "timestamp": float(item.occurred_at),
                            "source": item.source,
                            "event_type": item.event_type,
                            "content": item.content,
                            "metadata_json": {"archived": True},
                            "archived": True,
                        }
                    )
                    present.add(item.record_id)
            except Exception as exc:
                logger.debug("Timeline archive search skipped", error=str(exc))

        return results

    async def _load_archived_l1_events(self, *, start: float, end: float) -> list[dict[str, Any]]:
        if self._archives is None:
            return []
        try:
            result = await self._archives.search(
                query="",
                layer="l1",
                start_time=start,
                end_time=end,
                limit=100,
            )
        except Exception as exc:
            logger.debug("Cold archive L1 viewport read skipped", error=str(exc))
            return []
        return [
            {
                "event_id": item.record_id,
                "timestamp": float(item.occurred_at),
                "source": item.source,
                "event_type": item.event_type,
                "content": item.content,
                "metadata_json": {"archived": True},
                "archived": True,
            }
            for item in result.items
        ]

    async def _resolve_place_hints(
        self,
        *,
        start: float,
        end: float,
    ) -> list[str]:
        """Ask LocationResolver for top labels covering the window.

        Returns an empty list when no resolver is wired (testing / partial
        bootstrap) or when no source produced a usable answer. Callers
        consume index 0 as the primary chip; the full list is available
        for secondary chip rendering.
        """
        if self._location_resolver is None:
            return []
        try:
            resolved = await self._location_resolver.resolve_dominant(
                time_start=start,
                time_end=end,
            )
        except Exception:  # pragma: no cover — defensive
            return []
        labels = [label for label in (resolved.labels or []) if label]
        if not labels and resolved.primary_label:
            labels = [resolved.primary_label]
        return labels

    async def _load_summaries(
        self,
        *,
        start: float | None = None,
        end: float | None = None,
    ) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        if self._l3 is not None:
            try:
                summaries = list(
                    await self._l3.list_summaries(
                        limit=200,
                        start_time=start,
                        end_time=end,
                    )
                )
            except TypeError:
                summaries = list(await self._l3.list_summaries(limit=200))
        if self._archives is not None and start is not None and end is not None:
            try:
                archived = await self._archives.search(
                    query="",
                    layer="l3",
                    start_time=start,
                    end_time=end,
                    limit=50,
                )
            except Exception as exc:
                logger.debug("Cold archive L3 viewport read skipped", error=str(exc))
                archived = None
            if archived is not None and archived.items:
                seen_ids = {str(s.get("summary_id") or "") for s in summaries}
                for item in archived.items:
                    if item.record_id in seen_ids:
                        continue
                    summaries.append(
                        {
                            "summary_id": item.record_id,
                            "summary_type": item.event_type,
                            "summary_category": "archived",
                            "period_start": float(item.occurred_at),
                            "period_end": float(item.period_end or item.occurred_at),
                            "content": item.content,
                            "source_event_ids": list(item.evidence_event_ids),
                            "archived": True,
                        }
                    )
                    seen_ids.add(item.record_id)
        return summaries

    async def _load_assertions(
        self,
        *,
        start: float | None = None,
        end: float | None = None,
    ) -> list[dict[str, Any]]:
        if self._l2 is None or not hasattr(self._l2, "list_tom_assertions"):
            return []
        if start is not None and end is not None:
            clause = (
                "COALESCE(last_validated_at, updated_at, created_at) >= ? "
                "AND COALESCE(first_inferred_at, created_at, updated_at) <= ?",
                [float(start), float(end)],
            )
            try:
                return await self._l2.list_tom_assertions(
                    entity_id=_CANONICAL_SELF_ENTITY_ID,
                    temporal_clause=clause,
                    limit=200,
                )
            except TypeError:
                pass
        return await self._l2.list_tom_assertions(entity_id=_CANONICAL_SELF_ENTITY_ID, limit=200)

    async def _load_snapshots(
        self,
        *,
        start: float | None = None,
        end: float | None = None,
    ) -> list[dict[str, Any]]:
        if self._l2 is None or not hasattr(self._l2, "list_tom_snapshots"):
            return []
        if start is not None and end is not None:
            try:
                return await self._l2.list_tom_snapshots(
                    entity_id=_CANONICAL_SELF_ENTITY_ID,
                    start_time=start,
                    end_time=end,
                    limit=50,
                )
            except TypeError:
                pass
        return await self._l2.list_tom_snapshots(entity_id=_CANONICAL_SELF_ENTITY_ID, limit=50)

    async def _load_episodes(self, *, start: float, end: float) -> list[dict[str, Any]]:
        """Load durable L2 episodes that overlap the viewport window.

        Includes ``candidate`` status so freshly-formed episodes show up
        before the promotion pipeline has run — without this, week-scale
        viewports fall back to transient single-event clustering and report
        "0s" duration chips for every day. Mirrors the orchestrator's
        ``statuses=["active", "candidate"]`` filter.
        """
        if self._l2 is None or not hasattr(self._l2, "list_episodes"):
            return []
        episodes = await self._l2.list_episodes(
            statuses=["active", "candidate", "user_pinned"],
            time_start=start,
            time_end=end,
            limit=200,
        )
        # The generated zero-count placeholder says nothing about the visible
        # members. Leave the activity title to the authorized record projection.
        return [
            {**row, "summary": ""}
            if str(row.get("summary") or "").strip() == "持续 0 个事件的活动片段"
            else row
            for row in episodes
        ]

    def _build_state_transitions(self, assertions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Extract state transitions from superseded assertion chains."""
        transitions: list[dict[str, Any]] = []
        superseded = [
            a
            for a in assertions
            if str(a.get("status") or "") == "superseded" and a.get("superseded_by")
        ]
        active_by_id = {
            str(a.get("assertion_id")): a
            for a in assertions
            if str(a.get("status") or "") not in ("superseded", "archived", "expired")
        }
        for old in superseded:
            new_id = str(old.get("superseded_by") or "")
            new = active_by_id.get(new_id)
            transitions.append(
                {
                    "trait_name": str(old.get("trait_name") or ""),
                    "old_value": str(old.get("trait_value") or ""),
                    "new_value": str(new.get("trait_value") or "") if new else "",
                    "changed_at": float(old.get("superseded_at") or old.get("updated_at") or 0),
                    "old_assertion_id": str(old.get("assertion_id") or ""),
                    "new_assertion_id": new_id,
                }
            )
        transitions.sort(key=lambda t: t["changed_at"])
        return transitions

    def _build_source_mix(
        self,
        *,
        events: list[dict[str, Any]],
        clusters: list[dict[str, Any]],
        locale: str = "en",
    ) -> list[dict[str, Any]]:
        event_counts: Counter[str] = Counter(self._event_source_type(event) for event in events)
        duration_seconds: defaultdict[str, float] = defaultdict(float)
        for cluster in clusters:
            sources = [
                str(source) for source in cluster.get("source_types") or [] if str(source).strip()
            ]
            if not sources:
                continue
            share = float(cluster.get("duration_seconds") or 0.0) / max(1, len(sources))
            for source in sources:
                duration_seconds[source] += share

        source_types = set(event_counts) | set(duration_seconds)
        return [
            {
                "source_type": source_type,
                "label": source_label(source_type, locale),
                "event_count": int(event_counts.get(source_type, 0)),
                "duration_seconds": float(duration_seconds.get(source_type, 0.0)),
            }
            for source_type in sorted(
                source_types,
                key=lambda item: (
                    -event_counts.get(item, 0),
                    -duration_seconds.get(item, 0.0),
                    item,
                ),
            )
        ]

    def _build_reflections(
        self, *, summaries: list[dict[str, Any]], start: float, end: float, locale: str
    ) -> list[dict[str, Any]]:
        reflections: list[dict[str, Any]] = []
        for summary in summaries:
            period_start = float(summary.get("period_start") or 0.0)
            period_end = float(summary.get("period_end") or period_start)
            if period_end < start or period_start > end:
                continue
            reflections.append(
                {
                    "reflection_id": str(summary.get("summary_id")),
                    "time_start": period_start,
                    "time_end": period_end,
                    "title": self._reflection_title(summary, locale=locale),
                    "summary": str(summary.get("content") or ""),
                    "key_topics": list(summary.get("key_topics") or []),
                    "key_entities": list(summary.get("key_entities") or []),
                    "sentiment_summary": summary.get("sentiment_summary"),
                    "change_and_pattern": summary.get("change_and_pattern"),
                    "source_summary_ids": [str(summary.get("summary_id"))],
                    "source_event_ids": list(summary.get("source_event_ids") or []),
                }
            )
        return reflections

    def _reflection_title(self, summary: dict[str, Any], *, locale: str) -> str:
        topics = summary.get("key_topics") or []
        if topics:
            return ", ".join(str(t) for t in topics[:3]).title()
        content = str(summary.get("content") or "")
        if content:
            first_sentence = content.split(".")[0].strip()
            if first_sentence and len(first_sentence) <= 60:
                return first_sentence
        category = str(summary.get("summary_category") or "window")
        return timeline_t(
            "theme.reflection_title",
            locale,
            fallback="{category} Reflection",
            category=category.title(),
        )

    def _to_raw_event(self, event: dict[str, Any], *, locale: str) -> dict[str, Any]:
        metadata = self._event_metadata(event)
        activity_snapshot = activity_snapshot_from_metadata(metadata)
        source = str(activity_snapshot.get("source_type") or event.get("source") or "memory")
        title = readable_label(display_text(activity_snapshot.get("title"), source))
        summary = display_text(activity_snapshot.get("summary") or event.get("content"), source)
        return {
            "event_id": str(event.get("event_id")),
            "timestamp": float(event.get("timestamp") or 0.0),
            "title": title or summary or source_label(source, locale),
            "summary": summary,
            "source_type": source,
            "source_item_id": str(
                activity_snapshot.get("source_item_id")
                or event.get("source_item_id")
                or event.get("idempotency_key")
                or ""
            ),
        }

    def _event_source_type(self, event: dict[str, Any]) -> str:
        metadata = self._event_metadata(event)
        activity_snapshot = activity_snapshot_from_metadata(metadata)
        return str(activity_snapshot.get("source_type") or event.get("source") or "memory")

    def _filter_events(
        self,
        events: list[dict[str, Any]],
        interpretation: TimelineQueryInterpretation,
        *,
        hybrid_matched_ids: frozenset[str] = frozenset(),
    ) -> list[dict[str, Any]]:
        if not interpretation.has_filters:
            return events
        # Apply mood hints on raw L1 events only when mood is the sole semantic filter;
        # otherwise mood hints filter L3/state bands so raw music/browsing events are not dropped.
        apply_mood_on_events = bool(
            interpretation.mood_hints
            and not interpretation.activity_hints
            and not interpretation.residual_terms
        )
        matched: list[dict[str, Any]] = []
        for event in events:
            eid = str(event.get("event_id") or "")
            if eid and eid in hybrid_matched_ids:
                matched.append(event)
                continue
            if self._matches_text(
                self._event_search_text(event),
                interpretation,
                apply_mood=apply_mood_on_events,
            ):
                matched.append(event)
        return matched

    def _filter_summaries(
        self,
        summaries: list[dict[str, Any]],
        interpretation: TimelineQueryInterpretation,
    ) -> list[dict[str, Any]]:
        if not interpretation.has_filters:
            return summaries
        return [
            summary
            for summary in summaries
            if self._matches_text(
                self._summary_search_text(summary),
                interpretation,
                apply_mood=True,
            )
        ]

    def _matches_text(
        self,
        text: str,
        interpretation: TimelineQueryInterpretation,
        *,
        apply_mood: bool = True,
    ) -> bool:
        haystack = text.lower()

        if apply_mood:
            for hint in interpretation.mood_hints:
                if not any(alias in haystack for alias in self._query_interpreter.expand_hint(hint)):
                    return False

        for hint in interpretation.activity_hints:
            if not any(alias in haystack for alias in self._query_interpreter.expand_hint(hint)):
                return False

        for term in interpretation.residual_terms:
            if term not in haystack:
                return False

        return True

    @staticmethod
    def _event_search_text(event: dict[str, Any]) -> str:
        metadata = TimelineViewportBuilder._event_metadata(event)
        activity_snapshot = activity_snapshot_from_metadata(metadata)
        parts: list[str] = [
            str(event.get("source") or ""),
            str(event.get("content") or ""),
            str(activity_snapshot.get("title") or ""),
            str(activity_snapshot.get("summary") or ""),
            " ".join(str(tag) for tag in activity_snapshot.get("tags", []) if str(tag).strip()),
        ]
        for entity in activity_snapshot.get("entities", []):
            if isinstance(entity, dict):
                parts.extend([str(entity.get("label") or ""), str(entity.get("id") or "")])
        return " ".join(part for part in parts if part).lower()

    @staticmethod
    def _event_metadata(event: dict[str, Any]) -> dict[str, Any]:
        metadata = event.get("metadata")
        if isinstance(metadata, dict):
            return metadata
        metadata_json = event.get("metadata_json")
        if isinstance(metadata_json, dict):
            return metadata_json
        return {}

    @staticmethod
    def _summary_search_text(summary: dict[str, Any]) -> str:
        parts: list[str] = [
            str(summary.get("content") or ""),
            " ".join(str(topic) for topic in summary.get("key_topics", []) if str(topic).strip()),
            json.dumps(summary.get("sentiment_summary") or {}, ensure_ascii=False),
            json.dumps(summary.get("change_and_pattern") or {}, ensure_ascii=False),
        ]
        for entity in summary.get("key_entities", []):
            if isinstance(entity, dict):
                parts.extend([str(entity.get("entity_id") or ""), str(entity.get("label") or "")])
            else:
                parts.append(str(entity))
        return " ".join(part for part in parts if part).lower()
