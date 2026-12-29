"""Timeline service facade over memory-backed viewport and context bundles."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Any, Optional
from urllib.parse import unquote

from magi.events.source_activity_snapshot import activity_snapshot_from_metadata

from .. import i18n as core_i18n
from ..identity import CANONICAL_LOCAL_USER
from ..media.objects import SourceImageReader
from .assets import TimelineAssets
from ..memory.manual_entries.asset_ports import ImageAssetRepository, asset_io
from ..memory.personal_history import PersonalHistory
from ..memory.sealed_originals import seal_state
from .contracts import TimelineEvent
from .device_reads import readable_episodes
from .cover_preferences import (
    TIMELINE_COVER_ASSET_SOURCES,
    TimelineCoverAssetSource,
    TimelineCoverPreference, TimelineCoverRepository,
)
from .insight_pipeline import TimelineInsightPipeline
from .viewport_builder import TimelineViewportBuilder

_WEEKDAY_LABELS_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_WEEKDAY_LABELS_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _resolve_timezone(timezone_name: Optional[str]):
    if timezone_name:
        try:
            from zoneinfo import ZoneInfo

            return ZoneInfo(timezone_name)
        except Exception:
            pass
    return None


def _synthesize_standout_title(
    time_start: float,
    time_end: float,
    *,
    locale: Optional[str] = None,
    timezone_name: Optional[str] = None,
) -> str:
    """Build a localized fallback title from time + duration metadata.

    Used when an episode has no slice_narrative, user_label, or label.
    Format: "周日 14:00 · 3h" (zh-CN) or "Sun 14:00 · 3h" (en).
    """
    from datetime import datetime

    tz = _resolve_timezone(timezone_name)
    dt = datetime.fromtimestamp(time_start, tz=tz)
    effective_lang = core_i18n.get_effective_language(locale)
    is_zh = effective_lang.lower().startswith("zh")
    weekday = (_WEEKDAY_LABELS_ZH if is_zh else _WEEKDAY_LABELS_EN)[dt.weekday()]
    hh_mm = dt.strftime("%H:%M")

    duration_seconds = max(0.0, time_end - time_start)
    if duration_seconds >= 3600:
        hours = duration_seconds / 3600.0
        duration_label = f"{hours:.0f}h" if hours >= 2 else f"{hours:.1f}h"
    elif duration_seconds >= 60:
        minutes = int(duration_seconds // 60)
        duration_label = f"{minutes}m"
    else:
        duration_label = core_i18n.t(
            "timeline.standout_brief_duration",
            language=effective_lang,
            fallback="<1m",
        )

    return f"{weekday} {hh_mm} · {duration_label}"


class TimelineService:
    """Provides timeline-oriented operations over unified memory."""

    def __init__(
        self, unified_memory, *, location_resolver=None, manual_entry_asset_store: ImageAssetRepository | None = None,
        cover_repository: TimelineCoverRepository | None = None,
        source_objects: SourceImageReader | None = None,
        read_batch: Callable[[], AbstractContextManager[None]] = nullcontext,
    ) -> None:
        self._unified_memory = unified_memory
        self._manual_entry_asset_store = manual_entry_asset_store
        self._read_batch = read_batch
        self._cover_store = cover_repository
        self._assets = TimelineAssets(
            uploads=manual_entry_asset_store, references=getattr(unified_memory, "asset_references", None),
            covers=cover_repository, sources=source_objects,
        )
        self._insight_pipeline = TimelineInsightPipeline(unified_memory)
        self._viewport_builder = TimelineViewportBuilder(
            l1_store=getattr(unified_memory, "l1", None),
            l2_store=getattr(unified_memory, "l2", None),
            l3_store=getattr(unified_memory, "l3", None),
            l4_store=getattr(unified_memory, "l4", None),
            entity_catalog=getattr(unified_memory, "l2_entity_catalog", None),
            location_resolver=location_resolver,
            archive_search=getattr(unified_memory, "archives", None),
        )

    def _history(self, client_id: str) -> PersonalHistory:
        return PersonalHistory(self._unified_memory, user_id=CANONICAL_LOCAL_USER, client_id=client_id)

    async def _restricted(self, client_id: str) -> bool:
        return client_id != "local-owner" or (await seal_state(self._unified_memory))[1]

    async def upsert_event(
        self,
        event: TimelineEvent,
        *,
        relation_candidates: Optional[list[dict]] = None,
        allowed_edge_whitelist: Optional[list[str]] = None,
    ) -> str:
        # Source outputs are already persisted into L1 by SourceIngestionGateway.
        # Re-ingesting them here would create a second derived memory record and
        # enqueue duplicate L2 work for the same source item.
        event.processing_status["stored"] = True
        if relation_candidates:
            persisted = await self._insight_pipeline.process_event(
                event,
                relation_candidates,
                allowed_edge_whitelist or [],
            )
            event.processing_status["analyzed"] = True
            event.processing_status["persisted_relations"] = len(persisted)
        return event.event_id

    async def get_viewport(
        self,
        *,
        scale: str,
        start: float,
        end: float,
        query: str | None = None,
        timezone: str | None = None,
        focus: str = "self",
        locale: str = "en",
        client_id: str = "local-owner",
    ) -> dict:
        with self._read_batch():
            viewport, preference = await asyncio.gather(
                self._viewport_builder.build_viewport(
                    scale=scale,
                    start=start,
                    end=end,
                    query=query,
                    timezone=timezone,
                    focus=focus,
                    locale=locale,
                    history=self._history(client_id),
                ),
                self._get_cover_preference(scale=scale, start=start, end=end),
            )
        candidates = self._cover_candidates_from_viewport(viewport)
        if preference and preference.source == "current_period" and await self._restricted(client_id):
            if preference.asset_ref not in {item["asset_ref"] for item in candidates}:
                preference = None
        viewport["cover"] = self._cover_state_from_preference(candidates=candidates, preference=preference)
        return viewport

    async def set_cover_preference(
        self,
        *,
        scale: str,
        start: float,
        end: float,
        mode: str,
        asset_ref: str | None = None,
        source: TimelineCoverAssetSource = "current_period",
        locale: str = "en",
        client_id: str = "local-owner",
    ) -> dict[str, Any]:
        if self._cover_store is None:
            raise RuntimeError("Timeline cover preferences are unavailable")
        if source not in TIMELINE_COVER_ASSET_SOURCES:
            raise ValueError(f"Unsupported timeline cover source: {source}")

        viewport = await self._viewport_builder.build_viewport(
            scale=scale,
            start=start,
            end=end,
            query=None,
            timezone=None,
            focus="self",
            locale=locale,
            history=self._history(client_id),
        )
        candidates = self._cover_candidates_from_viewport(viewport)

        if mode == "auto":
            await self._cover_store.clear_preference(
                scale=scale, period_start=start, period_end=end
            )
            return self._cover_state_from_preference(candidates=candidates, preference=None)

        if mode == "asset":
            normalized_asset_ref = (asset_ref or "").strip()
            if not normalized_asset_ref:
                raise ValueError("asset_ref is required")
            if source == "current_period":
                candidate_refs = {str(item.get("asset_ref") or "") for item in candidates}
                if normalized_asset_ref not in candidate_refs:
                    raise ValueError("asset_ref is not available in the current timeline period")
            elif (
                self._manual_entry_asset_store is None
                or not await asset_io(self._manual_entry_asset_store.has_asset, normalized_asset_ref)
            ):
                raise ValueError("asset_ref is not an available custom upload")
            preference = await self._cover_store.set_preference(
                scale=scale,
                period_start=start,
                period_end=end,
                mode="asset",
                asset_ref=normalized_asset_ref,
                source=source or "current_period",
            )
            return self._cover_state_from_preference(candidates=candidates, preference=preference)

        if mode == "hidden":
            preference = await self._cover_store.set_preference(
                scale=scale,
                period_start=start,
                period_end=end,
                mode="hidden",
            )
            return self._cover_state_from_preference(candidates=candidates, preference=preference)

        raise ValueError(f"Unsupported timeline cover mode: {mode}")

    async def list_standout(
        self,
        *,
        period_start: Optional[float],
        period_end: Optional[float],
        limit: int = 50,
        locale: Optional[str] = None,
        timezone: Optional[str] = None,
        client_id: str = "local-owner",
    ) -> list[dict]:
        """List standout episodes — Magi-curated + user-pinned — for the sidebar.

        Returns serializable dicts shaped for the GET /timeline/standout payload.
        """
        from datetime import datetime

        store = getattr(self._unified_memory, "l2", None)
        if store is None:
            return []

        rows = await store.list_standout_episodes(
            period_start=period_start,
            period_end=period_end,
            limit=limit,
        )
        if await self._restricted(client_id):
            rows = await readable_episodes(self._history(client_id), rows)
        tz = _resolve_timezone(timezone)
        items: list[dict] = []
        for r in rows:
            ts = float(r.get("time_start") or 0.0)
            te = float(r.get("time_end") or ts)
            # Title fallback chain:
            #   slice_narrative (LLM-written sentence, available after diary scheduler runs)
            #   → user_label (manual)
            #   → label (rule-based, usually empty)
            #   → localized synthetic title derived from time + duration
            title = (
                str(r.get("slice_narrative") or "").strip()
                or str(r.get("user_label") or "").strip()
                or str(r.get("label") or "").strip()
                or _synthesize_standout_title(ts, te, locale=locale, timezone_name=timezone)
            )
            items.append(
                {
                    "episode_id": r["episode_id"],
                    "scale": "day",
                    "start": ts,
                    "end": te,
                    "title": title,
                    "date": datetime.fromtimestamp(ts, tz=tz).strftime("%Y-%m-%d"),
                    "source": "user" if r.get("user_pinned") else "magi",
                    "score": float(r.get("standout_score") or 0.0),
                }
            )
        return items

    async def list_mood_calendar(self, *, month: str, client_id: str = "local-owner") -> dict:
        """Sidebar mood calendar payload for a YYYY-MM month.

        Days with no daily_mood_aggregate row are omitted; the frontend
        renders empty cells for missing dates.
        """
        from calendar import monthrange

        try:
            year, mo = (int(p) for p in month.split("-", 1))
            last_day = monthrange(year, mo)[1]
        except (ValueError, OverflowError):
            return {"month": month, "days": [], "error": "invalid_month"}

        store = getattr(self._unified_memory, "daily_mood", None)
        if store is None:
            return {"month": month, "days": []}

        start_date = f"{year:04d}-{mo:02d}-01"
        end_date = f"{year:04d}-{mo:02d}-{last_day:02d}"
        rows = await store.list_aggregates(start_date=start_date, end_date=end_date)
        if await self._restricted(client_id):
            visible = await self._history(client_id).derivatives(
                [{"row": row, "source_event_ids": row.source_event_ids} for row in rows]
            )
            rows = [item["row"] for item in visible]

        return {
            "month": month,
            "days": [
                {
                    "date": r.day_local_date,
                    "dominant_valence": r.dominant_valence,
                    "volatility": r.volatility_score,
                    "event_count": r.event_count,
                    "sparkline": r.state_curve_compact,
                }
                for r in rows
            ],
        }

    async def serve_asset(self, *, asset_ref: str, client_id: str = "local-owner") -> Optional[tuple[bytes, str]]:
        """Return only bytes from a currently authorized owner."""
        return await self._assets.read(unquote(asset_ref), self._history(client_id))

    async def _get_cover_preference(
        self, *, scale: str, start: float, end: float
    ) -> TimelineCoverPreference | None:
        if self._cover_store is None:
            return None
        return await self._cover_store.get_preference(scale=scale, period_start=start, period_end=end)

    @staticmethod
    def _cover_state_from_preference(
        *, candidates: list[dict[str, Any]], preference: TimelineCoverPreference | None
    ) -> dict[str, Any]:
        if preference is not None:
            mode = preference.mode
            if mode == "hidden":
                return {
                    "mode": "hidden",
                    "asset_ref": None,
                    "source": "hidden",
                    "candidates": candidates,
                }
            if mode == "asset":
                asset_ref = preference.asset_ref
                source = preference.source
                if asset_ref:
                    candidate_refs = {str(item.get("asset_ref") or "") for item in candidates}
                    if asset_ref not in candidate_refs:
                        candidates = [
                            {
                                "asset_ref": asset_ref,
                                "source": source,
                                "label": "",
                                "cluster_id": None,
                                "episode_id": None,
                            },
                            *candidates,
                        ]
                return {
                    "mode": "asset",
                    "asset_ref": asset_ref,
                    "source": source,
                    "candidates": candidates,
                }

        auto_asset_ref = candidates[0]["asset_ref"] if candidates else None
        return {
            "mode": "auto",
            "asset_ref": auto_asset_ref,
            "source": "auto",
            "candidates": candidates,
        }

    @staticmethod
    def _cover_candidates_from_viewport(viewport: dict[str, Any]) -> list[dict[str, Any]]:
        clusters = list(viewport.get("clusters") or [])
        ranked = sorted(
            clusters,
            key=lambda cluster: (
                0 if cluster.get("user_pinned") else 1,
                -(float(cluster.get("time_end") or 0.0) - float(cluster.get("time_start") or 0.0)),
            ),
        )
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for cluster in ranked:
            refs: list[str] = []
            representative_ref = str(cluster.get("representative_asset_ref") or "").strip()
            if representative_ref:
                refs.append(representative_ref)
            media_refs = cluster.get("media_refs") or []
            if isinstance(media_refs, list):
                refs.extend(str(ref).strip() for ref in media_refs if str(ref or "").strip())

            label = str(
                cluster.get("slice_narrative")
                or cluster.get("summary")
                or cluster.get("label")
                or ""
            ).strip()
            for ref in refs:
                if ref in seen:
                    continue
                seen.add(ref)
                candidates.append(
                    {
                        "asset_ref": ref,
                        "source": "current_period",
                        "label": label,
                        "cluster_id": str(cluster.get("block_id") or ""),
                        "episode_id": str(cluster.get("episode_id") or "") or None,
                    }
                )
        return candidates

    async def _context_history(self, client_id: str) -> PersonalHistory | None:
        """Resolve retained evidence with the same device policy as the calendar."""
        if getattr(self._unified_memory, "archives", None) is None and not await self._restricted(client_id):
            return None
        return self._history(client_id)

    async def get_event_context_bundle(self, event_ids: list[str], *, client_id: str = "local-owner") -> dict:
        """Read the exact visible members selected in a transient timeline group."""
        return await self._viewport_builder.build_context_bundle(anchor={
            "anchor_id": "selection", "anchor_type": "cluster", "title": "", "summary": "",
            "source_event_ids": list(dict.fromkeys(event_ids)),
        }, history=await self._context_history(client_id))

    async def get_context_bundle(self, anchor_id: str, *, client_id: str = "local-owner") -> Optional[dict]:
        if getattr(self._unified_memory, "l1", None) is None:
            return None
        history = await self._context_history(client_id)
        if history:
            originals = await history.originals([anchor_id], include_archived=True)
            event = originals[0] if originals else None
            if event is None and not anchor_id.startswith("episode:"):
                return None
        else:
            event = await self._unified_memory.l1.get_user_visible_event(anchor_id)
        if event is not None:
            payload = self._event_to_timeline_payload(event)
            anchor = {
                "anchor_id": anchor_id,
                "anchor_type": "event",
                "title": payload["title"],
                "summary": payload["summary"],
                "representative_event_ids": [anchor_id],
            }
            return await self._viewport_builder.build_context_bundle(anchor=anchor, history=history)

        if anchor_id.startswith("episode:"):
            episode_id = anchor_id.split(":", 1)[1]
            anchor = {
                "anchor_id": anchor_id,
                "anchor_type": "episode",
                "title": episode_id.replace("_", " ").replace("-", " ").title(),
                "summary": "",
                "episode_id": episode_id,
            }
            bundle = await self._viewport_builder.build_context_bundle(anchor=anchor, history=history)
            return bundle if not history or bundle["l1_events"] else None

        anchor = {
            "anchor_id": anchor_id,
            "anchor_type": "cluster",
            "title": anchor_id.replace(":", " ").title(),
            "summary": "",
            "representative_event_ids": [],
        }
        return await self._viewport_builder.build_context_bundle(anchor=anchor, history=history)

    @staticmethod
    def _event_to_timeline_payload(event: dict) -> dict:
        metadata = TimelineService._event_metadata(event)
        activity_snapshot = activity_snapshot_from_metadata(metadata)
        occurred_at = float(event.get("timestamp") or event.get("created_at") or 0.0)
        return {
            "event_id": str(event["event_id"]),
            "source_type": str(
                activity_snapshot.get("source_type") or event.get("source") or "memory"
            ),
            "source_item_id": str(
                activity_snapshot.get("source_item_id")
                or event.get("source_item_id")
                or event.get("idempotency_key")
                or ""
            ),
            "occurred_at": occurred_at,
            "captured_at": float(event.get("created_at") or occurred_at),
            "title": str(
                activity_snapshot.get("title")
                or event.get("event_type")
                or core_i18n.t("timeline.raw_event.memory_title", fallback="Memory Event")
            ),
            "summary": str(activity_snapshot.get("summary") or event.get("content") or ""),
            "retention_mode": str(
                activity_snapshot.get("retention_mode")
                or event.get("retention_class")
                or "compressible"
            ),
            "raw_payload_ref": activity_snapshot.get("raw_payload_ref")
            or metadata.get("raw_payload_ref"),
            "content_blocks": activity_snapshot.get("content_blocks")
            or [{"kind": "text", "value": str(event.get("content") or "")}],
            "entities": activity_snapshot.get("entities") or [],
            "tags": activity_snapshot.get("tags") or [],
            "privacy_labels": activity_snapshot.get("privacy_labels") or [],
            "processing_status": activity_snapshot.get("processing_status") or {},
            "provenance": activity_snapshot.get("provenance") or metadata,
        }

    @staticmethod
    def _event_metadata(event: dict[str, Any]) -> dict[str, Any]:
        metadata = event.get("metadata")
        if isinstance(metadata, dict):
            return metadata
        metadata_json = event.get("metadata_json")
        if isinstance(metadata_json, dict):
            return metadata_json
        return {}
