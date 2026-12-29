"""Persistence and aggregation for LLM usage metrics."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite

from ..core.logger import get_logger
from ..core.operation_barrier import AsyncOperationBarrier
from ..core.sqlite import sqlite_connection_async
from ..utils.runtime import get_runtime_paths
from .usage_cost_report import UsageExchangeRates, attach_display_costs

logger = get_logger(__name__)

_llm_usage_store: "LLMUsageStore | None" = None

_SUMMARY_TOTALS_SQL = """
SELECT
    COUNT(*) AS total_calls,
    SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) AS successful_calls,
    SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) AS failed_calls,
    SUM(CASE WHEN usage_available = 1 THEN 1 ELSE 0 END) AS calls_with_usage,
    SUM(CASE WHEN cost_usd IS NULL OR cost_currency IS NULL THEN 1 ELSE 0 END) AS unpriced_calls,
    COUNT(*) FILTER (WHERE (cost_usd IS NULL OR cost_currency IS NULL)
        AND success = 0 AND usage_available = 0) AS unpriced_failed_without_usage,
    COUNT(*) FILTER (WHERE (cost_usd IS NULL OR cost_currency IS NULL)
        AND success = 1 AND usage_available = 0) AS unpriced_success_without_usage,
    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
    COALESCE(SUM(total_tokens), 0) AS total_tokens,
    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
    COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
    COALESCE(SUM(cache_write_1h_tokens), 0) AS cache_write_1h_tokens,
    CASE
        WHEN COALESCE(SUM(prompt_tokens), 0) > 0
        THEN ROUND(COALESCE(SUM(cache_read_tokens), 0) * 100.0 / SUM(prompt_tokens), 2)
        ELSE 0
    END AS cache_hit_rate,
    COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
    COALESCE(AVG(CASE WHEN ttft_ms > 0 THEN ttft_ms END), 0) AS avg_ttft_ms,
    COALESCE(SUM(CASE WHEN cost_currency = 'USD' THEN cost_usd END), 0) AS total_cost_usd
FROM llm_usage
WHERE created_at >= ?
"""

_SUMMARY_PROVIDERS_SQL = """
SELECT
    provider,
    COUNT(*) AS calls,
    SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) AS successful_calls,
    SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) AS failed_calls,
    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
    COALESCE(SUM(total_tokens), 0) AS total_tokens,
    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
    COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
    COALESCE(SUM(cache_write_1h_tokens), 0) AS cache_write_1h_tokens,
    CASE
        WHEN COALESCE(SUM(prompt_tokens), 0) > 0
        THEN ROUND(COALESCE(SUM(cache_read_tokens), 0) * 100.0 / SUM(prompt_tokens), 2)
        ELSE 0
    END AS cache_hit_rate,
    COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
    COALESCE(AVG(CASE WHEN ttft_ms > 0 THEN ttft_ms END), 0) AS avg_ttft_ms,
    CASE WHEN COUNT(DISTINCT cost_currency) = 1 THEN SUM(cost_usd) END AS cost_usd,
    CASE WHEN COUNT(DISTINCT cost_currency) = 1 THEN MAX(cost_currency) END AS cost_currency
FROM llm_usage
WHERE created_at >= ?
GROUP BY provider
ORDER BY total_tokens DESC, calls DESC
"""

_SUMMARY_MODELS_SQL = """
SELECT
    provider,
    model,
    COUNT(*) AS calls,
    SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) AS successful_calls,
    SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) AS failed_calls,
    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
    COALESCE(SUM(total_tokens), 0) AS total_tokens,
    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
    COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
    COALESCE(SUM(cache_write_1h_tokens), 0) AS cache_write_1h_tokens,
    CASE
        WHEN COALESCE(SUM(prompt_tokens), 0) > 0
        THEN ROUND(COALESCE(SUM(cache_read_tokens), 0) * 100.0 / SUM(prompt_tokens), 2)
        ELSE 0
    END AS cache_hit_rate,
    COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
    COALESCE(AVG(CASE WHEN ttft_ms > 0 THEN ttft_ms END), 0) AS avg_ttft_ms,
    CASE WHEN COUNT(DISTINCT cost_currency) = 1 THEN SUM(cost_usd) END AS cost_usd,
    CASE WHEN COUNT(DISTINCT cost_currency) = 1 THEN MAX(cost_currency) END AS cost_currency
FROM llm_usage
WHERE created_at >= ?
GROUP BY provider, model
ORDER BY total_tokens DESC, calls DESC
LIMIT ?
"""

_SUMMARY_REQUEST_KINDS_SQL = """
SELECT
    request_kind,
    COUNT(*) AS calls,
    SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) AS successful_calls,
    SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) AS failed_calls,
    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
    COALESCE(SUM(total_tokens), 0) AS total_tokens,
    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
    COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
    COALESCE(SUM(cache_write_1h_tokens), 0) AS cache_write_1h_tokens,
    CASE
        WHEN COALESCE(SUM(prompt_tokens), 0) > 0
        THEN ROUND(COALESCE(SUM(cache_read_tokens), 0) * 100.0 / SUM(prompt_tokens), 2)
        ELSE 0
    END AS cache_hit_rate,
    COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
    COALESCE(AVG(CASE WHEN ttft_ms > 0 THEN ttft_ms END), 0) AS avg_ttft_ms,
    CASE WHEN COUNT(DISTINCT cost_currency) = 1 THEN SUM(cost_usd) END AS cost_usd,
    CASE WHEN COUNT(DISTINCT cost_currency) = 1 THEN MAX(cost_currency) END AS cost_currency
FROM llm_usage
WHERE created_at >= ?
GROUP BY request_kind
ORDER BY total_tokens DESC, calls DESC
"""

_SUMMARY_COST_BY_CURRENCY_SQL = """
SELECT cost_currency AS currency, COALESCE(SUM(cost_usd), 0) AS amount
FROM llm_usage
WHERE created_at >= ? AND cost_currency IS NOT NULL
GROUP BY cost_currency
ORDER BY amount DESC
"""

_INSERT_CACHE_OBSERVATION_SQL = """
INSERT INTO llm_cache_observations (
    request_id,
    provider,
    model,
    request_kind,
    session_id,
    turn_id,
    agent_id,
    cache_strategy,
    cache_eligible,
    system_head_hash,
    system_head_chars,
    dynamic_context_hash,
    dynamic_context_chars,
    tools_hash,
    tool_count,
    tool_names_json,
    system_head_reused,
    tools_reused,
    predicted_miss_reasons_json,
    cache_fields_seen,
    cache_read_tokens,
    cache_write_tokens,
    cache_write_1h_tokens,
    created_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


@dataclass(slots=True)
class _CacheObservationContext:
    created_at: float
    provider: str
    model: str
    request_kind: str
    session_id: Any
    system_head_hash: str
    tools_hash: str


@dataclass(slots=True)
class _CacheObservationReuse:
    system_head_reused: bool | None
    tools_reused: bool | None
    miss_reasons: list[str]


class LLMUsageStore:
    """Record and query LLM usage statistics."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        runtime_paths = get_runtime_paths()
        self._db_path = Path(db_path or runtime_paths.llm_usage_db_path)
        self._user_content_barrier = AsyncOperationBarrier()
        self._exchange_rates = UsageExchangeRates(self._db_path)

    async def initialize(self) -> None:
        """Ensure parent directory exists; schema is alembic-managed."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)

    async def start(self) -> None:
        """Initialize storage. Subscription is wired by LLMUsageSubscriberModule."""
        await self.initialize()

    async def stop(self) -> None:
        """No-op. Subscription lifecycle is owned by LLMUsageSubscriberModule."""
        return

    @asynccontextmanager
    async def user_content_operation(self) -> AsyncIterator[None]:
        """Join the shared boundary used by writes, retention, and full clear."""
        async with self._user_content_barrier.operation():
            yield

    async def clear_user_content(self) -> int:
        """Erase raw usage, cache diagnostics, and retained usage rollups."""
        await self.initialize()
        async with self._user_content_barrier.exclusive():
            async with sqlite_connection_async(
                str(self._db_path),
                profile="mixed",
            ) as db:
                await db.execute("PRAGMA secure_delete=ON")
                await db.execute("BEGIN IMMEDIATE")
                try:
                    deleted = 0
                    for table_name in (
                        "usage_exchange_rates",
                        "llm_cache_observations",
                        "llm_usage_rollups",
                        "llm_usage",
                    ):
                        cursor = await db.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                            (table_name,),
                        )
                        if await cursor.fetchone() is None:
                            continue
                        cursor = await db.execute(f"SELECT COUNT(*) FROM {table_name}")
                        row = await cursor.fetchone()
                        deleted += int(row[0] or 0)
                        await db.execute(f"DELETE FROM {table_name}")
                    await db.commit()
                except BaseException:
                    await db.rollback()
                    raise
                await db.execute("VACUUM")
                await db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return deleted

    async def record_call(self, payload: dict[str, Any]) -> None:
        """Persist a single normalized LLM usage event payload."""
        async with self.user_content_operation():
            await self.initialize()
            async with sqlite_connection_async(str(self._db_path), profile="mixed") as db:
                await db.execute(
                    """
                    INSERT INTO llm_usage (
                        request_id, provider, model, request_kind,
                        prompt_tokens, completion_tokens, total_tokens,
                        cache_read_tokens, cache_write_tokens, cache_write_1h_tokens,
                        usage_available, latency_ms, ttft_ms, cost_usd, cost_currency,
                        success, error, correlation_id, session_id, turn_id, agent_id, created_at,
                        root_kind, root_id, branch_id, dispatch_id, decision_id, attempt
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(dispatch_id) WHERE dispatch_id IS NOT NULL DO NOTHING
                    """,
                    (
                        str(payload.get("request_id") or ""),
                        str(payload.get("provider") or "unknown"),
                        str(payload.get("model") or "unknown"),
                        str(payload.get("request_kind") or "unknown"),
                        int(payload.get("prompt_tokens") or 0),
                        int(payload.get("completion_tokens") or 0),
                        int(payload.get("total_tokens") or 0),
                        int(payload.get("cache_read_tokens") or 0),
                        int(payload.get("cache_write_tokens") or 0),
                        int(payload.get("cache_write_1h_tokens") or 0),
                        1 if payload.get("usage_available") else 0,
                        int(payload.get("latency_ms") or 0),
                        int(payload.get("ttft_ms") or 0),
                        # cost_usd holds the amount in cost_currency (historically USD-only);
                        # NULL currency is the "no pricing data" sentinel.
                        float(payload.get("cost_usd") or 0),
                        payload.get("cost_currency"),
                        1 if payload.get("success", True) else 0,
                        payload.get("error"),
                        payload.get("correlation_id"),
                        payload.get("session_id"),
                        payload.get("turn_id"),
                        payload.get("agent_id"),
                        float(payload.get("created_at") or time.time()),
                        payload.get("root_kind"), payload.get("root_id"), payload.get("branch_id"),
                        payload.get("dispatch_id"), payload.get("decision_id"), payload.get("attempt"),
                    ),
                )
                await db.commit()
        try:
            from .background_budget import get_background_llm_budget_guard

            get_background_llm_budget_guard().invalidate()
        except Exception:
            pass

    async def get_task_usage(self, *, root_kind: str, root_id: str) -> dict[str, Any]:
        """Report observed provider activity separately from the root reservation ledger."""
        async with self.user_content_operation():
            async with sqlite_connection_async(str(self._db_path), profile="readonly") as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    """
                    WITH ledger AS (
                        SELECT * FROM llm_usage WHERE root_kind = ? AND root_id = ? AND dispatch_id IS NOT NULL
                    )
                    SELECT branch_id, request_kind, provider, model, cost_currency,
                           (SELECT count(DISTINCT decision_id) FROM ledger) AS root_decisions,
                           count(*) AS dispatches, count(DISTINCT decision_id) AS decisions,
                           count(*) FILTER (WHERE attempt > 1) AS retries,
                           count(*) FILTER (WHERE decision_id IS NULL) AS auxiliary,
                           count(*) FILTER (WHERE usage_available = 0) AS unmetered,
                           sum(CASE WHEN usage_available THEN total_tokens ELSE 0 END) AS known_tokens,
                           sum(cost_usd) FILTER (WHERE usage_available AND cost_currency IS NOT NULL) AS known_cost
                    FROM ledger
                    GROUP BY branch_id, request_kind, provider, model, cost_currency
                    ORDER BY branch_id, request_kind, provider, model, cost_currency
                    """, (root_kind, root_id),
                ) as cursor:
                    groups = [dict(row) for row in await cursor.fetchall()]
        observed_decisions = 0
        for group in groups:
            observed_decisions = group.pop("root_decisions")
        return {
            "groups": groups,
            "observed_decisions": observed_decisions,
            **{key: sum(row[key] for row in groups)
               for key in ("dispatches", "retries", "auxiliary", "unmetered", "known_tokens")},
        }

    async def get_tokens_since(
        self,
        *,
        since_ts: float,
        until_ts: float | None = None,
        request_kind_prefixes: tuple[str, ...] | list[str] = (),
    ) -> int | None:
        """Return known token usage or None for an unmetered success within ``[since_ts, until_ts)`` matching optional prefixes."""
        await self.initialize()
        clauses = ["created_at >= ?"]
        params: list[Any] = [float(since_ts)]
        if until_ts is not None:
            clauses.append("created_at < ?")
            params.append(float(until_ts))
        prefixes = [str(p).strip().lower() for p in request_kind_prefixes if str(p).strip()]
        if prefixes:
            like_clauses = " OR ".join("instr(lower(request_kind), ?) = 1" for _ in prefixes)
            clauses.append(f"({like_clauses})")
            params.extend(prefixes)
        sql = f"""
            SELECT COALESCE(SUM(total_tokens), 0),
                   COUNT(*) FILTER (WHERE success = 1 AND usage_available = 0)
            FROM llm_usage WHERE {' AND '.join(clauses)}
        """
        async with sqlite_connection_async(str(self._db_path), profile="mixed") as db:
            async with db.execute(sql, tuple(params)) as cursor:
                row = await cursor.fetchone()
        return int(row[0]) if row and not row[1] else None

    async def record_cache_observation(self, payload: dict[str, Any]) -> None:
        """Persist lightweight prompt-cache diagnostics for one LLM call."""
        async with self.user_content_operation():
            await self.initialize()
            context = self._cache_observation_context(payload)
            async with sqlite_connection_async(str(self._db_path), profile="mixed") as db:
                db.row_factory = aiosqlite.Row
                previous = await self._fetch_previous_cache_observation(
                    db,
                    provider=context.provider,
                    model=context.model,
                    request_kind=context.request_kind,
                    session_id=context.session_id,
                    created_at=context.created_at,
                )
                reuse = self._cache_observation_reuse(payload, context, previous)
                await self._insert_cache_observation(db, payload, context, reuse)
                await db.commit()

    def _cache_observation_context(
        self,
        payload: dict[str, Any],
    ) -> _CacheObservationContext:
        return _CacheObservationContext(
            created_at=float(payload.get("created_at") or time.time()),
            provider=str(payload.get("provider") or "unknown"),
            model=str(payload.get("model") or "unknown"),
            request_kind=str(payload.get("request_kind") or "unknown"),
            session_id=payload.get("session_id"),
            system_head_hash=str(payload.get("system_head_hash") or ""),
            tools_hash=str(payload.get("tools_hash") or ""),
        )

    def _cache_observation_reuse(
        self,
        payload: dict[str, Any],
        context: _CacheObservationContext,
        previous: aiosqlite.Row | None,
    ) -> _CacheObservationReuse:
        system_head_reused: bool | None = None
        tools_reused: bool | None = None
        miss_reasons: list[str] = []
        if previous is None:
            miss_reasons.append("first_observed_call")
        else:
            system_head_reused = str(previous["system_head_hash"] or "") == context.system_head_hash
            tools_reused = str(previous["tools_hash"] or "") == context.tools_hash
            if not system_head_reused:
                miss_reasons.append("system_head_changed")
            if not tools_reused:
                miss_reasons.append("tools_changed")
            if not miss_reasons:
                miss_reasons.append("prefix_stable")
        if not bool(payload.get("cache_eligible")):
            miss_reasons = ["cache_not_eligible"]
        return _CacheObservationReuse(
            system_head_reused=system_head_reused,
            tools_reused=tools_reused,
            miss_reasons=miss_reasons,
        )

    async def _insert_cache_observation(
        self,
        db: aiosqlite.Connection,
        payload: dict[str, Any],
        context: _CacheObservationContext,
        reuse: _CacheObservationReuse,
    ) -> None:
        await db.execute(
            _INSERT_CACHE_OBSERVATION_SQL,
            self._cache_observation_insert_values(payload, context, reuse),
        )

    def _cache_observation_insert_values(
        self,
        payload: dict[str, Any],
        context: _CacheObservationContext,
        reuse: _CacheObservationReuse,
    ) -> tuple[Any, ...]:
        return (
            str(payload.get("request_id") or ""),
            context.provider,
            context.model,
            context.request_kind,
            context.session_id,
            payload.get("turn_id"),
            payload.get("agent_id"),
            str(payload.get("cache_strategy") or "none"),
            1 if payload.get("cache_eligible") else 0,
            context.system_head_hash,
            int(payload.get("system_head_chars") or 0),
            str(payload.get("dynamic_context_hash") or ""),
            int(payload.get("dynamic_context_chars") or 0),
            context.tools_hash,
            int(payload.get("tool_count") or 0),
            json.dumps(list(payload.get("tool_names") or []), ensure_ascii=False),
            self._bool_to_nullable_int(reuse.system_head_reused),
            self._bool_to_nullable_int(reuse.tools_reused),
            json.dumps(reuse.miss_reasons, ensure_ascii=False),
            1 if payload.get("cache_fields_seen") else 0,
            int(payload.get("cache_read_tokens") or 0),
            int(payload.get("cache_write_tokens") or 0),
            int(payload.get("cache_write_1h_tokens") or 0),
            context.created_at,
        )

    async def list_cache_observations(
        self,
        *,
        days: int = 7,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return recent prompt-cache diagnostic rows."""
        cutoff = time.time() - (days * 86400)
        await self.initialize()
        async with sqlite_connection_async(str(self._db_path), profile="mixed") as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT *
                FROM llm_cache_observations
                WHERE created_at >= ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (cutoff, max(1, int(limit))),
            )
            rows = await cursor.fetchall()
        return [self._cache_observation_row_to_dict(row) for row in rows]

    async def get_runtime_metrics(self, *, since: float) -> dict[str, Any]:
        """Read recent execution quality without exposing storage details."""
        async with self.user_content_operation():
            async with sqlite_connection_async(str(self._db_path), profile="readonly") as db:
                cursor = await db.execute(
                    "SELECT AVG(CASE WHEN ttft_ms > 0 THEN ttft_ms END), "
                    "SUM(CASE WHEN request_kind='chat' THEN 1 ELSE 0 END), "
                    "SUM(CASE WHEN request_kind='chat' AND success=1 THEN 1 ELSE 0 END) "
                    "FROM llm_usage WHERE created_at >= ?", (since,),
                )
                row = await cursor.fetchone()
        avg, calls, successes = row
        return {
            "avg_ttft_ms": round(float(avg), 1) if avg is not None else None,
            "ttft_available": avg is not None,
            "core_model_success_rate": round(float(successes) / int(calls) * 100, 1) if calls else None,
            "core_model_success_rate_available": bool(calls),
        }

    async def get_summary(self, days: int = 7, model_limit: int = 8, *, include_estimates: bool = False) -> dict[str, Any]:
        """Return a consistent snapshot and keep rate updates inside the full-clear boundary."""
        async with self.user_content_operation():
            return await self._read_summary(days, model_limit, include_estimates)

    async def _read_summary(self, days: int, model_limit: int, include_estimates: bool) -> dict[str, Any]:
        cutoff = time.time() - (days * 86400)
        await self.initialize()
        async with sqlite_connection_async(str(self._db_path), profile="mixed") as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN")
            totals = await self._fetch_summary_totals(db, cutoff)
            providers = await self._fetch_grouped_usage(db, _SUMMARY_PROVIDERS_SQL, (cutoff,), ("provider",))
            models = await self._fetch_grouped_usage(db, _SUMMARY_MODELS_SQL, (cutoff, model_limit), ("provider", "model"))
            request_kinds = await self._fetch_grouped_usage(
                db, _SUMMARY_REQUEST_KINDS_SQL, (cutoff,), ("request_kind",)
            )
            cost_by_currency = await self._fetch_cost_by_currency(db, cutoff)

            if include_estimates:
                charges = await db.execute_fetchall("""
                    SELECT date(created_at, 'unixepoch', 'localtime') AS day, provider, model, request_kind,
                           cost_currency AS currency, SUM(cost_usd) AS amount
                    FROM llm_usage WHERE created_at >= ? AND cost_usd IS NOT NULL AND cost_currency IS NOT NULL
                    GROUP BY day, provider, model, request_kind, cost_currency
                """, (cutoff,))

        summary = self._build_summary_response(
            days=days,
            totals=totals,
            providers=providers,
            models=models,
            request_kinds=request_kinds,
            cost_by_currency=cost_by_currency,
        )

        if include_estimates:
            attach_display_costs(summary, charges, await self._exchange_rates.get(charges))
        return summary

    async def _fetch_summary_totals(
        self,
        db: aiosqlite.Connection,
        cutoff: float,
    ) -> aiosqlite.Row:
        cursor = await db.execute(_SUMMARY_TOTALS_SQL, (cutoff,))
        return await cursor.fetchone()

    async def _fetch_cost_by_currency(
        self,
        db: aiosqlite.Connection,
        cutoff: float,
    ) -> list[dict[str, Any]]:
        cursor = await db.execute(_SUMMARY_COST_BY_CURRENCY_SQL, (cutoff,))
        rows = await cursor.fetchall()
        return [
            {"currency": str(row["currency"]), "amount": round(float(row["amount"] or 0), 4)}
            for row in rows
        ]

    @staticmethod
    def _build_summary_response(
        *,
        days: int,
        totals: aiosqlite.Row,
        providers: list[dict[str, Any]],
        models: list[dict[str, Any]],
        request_kinds: list[dict[str, Any]],
        cost_by_currency: list[dict[str, Any]],
    ) -> dict[str, Any]:
        total_calls = int(totals["total_calls"] or 0)
        successful_calls = int(totals["successful_calls"] or 0)
        failed_calls = int(totals["failed_calls"] or 0)
        avg_ttft_ms = float(totals["avg_ttft_ms"] or 0)
        return {
            "window_days": days,
            "totals": {
                "total_calls": total_calls,
                "successful_calls": successful_calls,
                "failed_calls": (
                    failed_calls if failed_calls >= 0 else max(total_calls - successful_calls, 0)
                ),
                "calls_with_usage": int(totals["calls_with_usage"] or 0),
                "unpriced_calls": int(totals["unpriced_calls"] or 0),
                "unpriced_failed_without_usage": int(totals["unpriced_failed_without_usage"]),
                "unpriced_success_without_usage": int(totals["unpriced_success_without_usage"]),
                "prompt_tokens": int(totals["prompt_tokens"] or 0),
                "completion_tokens": int(totals["completion_tokens"] or 0),
                "total_tokens": int(totals["total_tokens"] or 0),
                "cache_read_tokens": int(totals["cache_read_tokens"] or 0),
                "cache_write_tokens": int(totals["cache_write_tokens"] or 0),
                "cache_write_1h_tokens": int(totals["cache_write_1h_tokens"] or 0),
                "cache_hit_rate": round(float(totals["cache_hit_rate"] or 0), 2),
                "avg_latency_ms": round(float(totals["avg_latency_ms"] or 0), 2),
                "avg_ttft_ms": round(avg_ttft_ms, 2) if avg_ttft_ms > 0 else None,
                "total_cost_usd": round(float(totals["total_cost_usd"] or 0), 4),
                "cost_by_currency": cost_by_currency,
            },
            "providers": providers,
            "models": models,
            "request_kinds": request_kinds,
        }

    async def get_timeseries(self, days: int = 7) -> list[dict[str, Any]]:
        """Return daily token usage trend for the requested window."""
        cutoff = time.time() - (days * 86400)
        await self.initialize()
        async with sqlite_connection_async(str(self._db_path), profile="mixed") as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT
                    strftime('%Y-%m-%d', datetime(created_at, 'unixepoch', 'localtime')) AS day,
                    COUNT(*) AS calls,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                    COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                    COALESCE(SUM(cache_write_1h_tokens), 0) AS cache_write_1h_tokens,
                    CASE
                        WHEN COALESCE(SUM(prompt_tokens), 0) > 0
                        THEN ROUND(COALESCE(SUM(cache_read_tokens), 0) * 100.0 / SUM(prompt_tokens), 2)
                        ELSE 0
                    END AS cache_hit_rate,
                    SUM(CASE WHEN cost_currency = 'USD' THEN cost_usd END) AS cost_usd
                FROM llm_usage
                WHERE created_at >= ?
                GROUP BY day
                ORDER BY day ASC
                """,
                (cutoff,),
            )
            rows = [dict(row) for row in await cursor.fetchall()]
            await self._attach_currency_costs(db, rows, cutoff, ("day",))

        return [
            {
                "day": str(row["day"]),
                "calls": int(row["calls"] or 0),
                "prompt_tokens": int(row["prompt_tokens"] or 0),
                "completion_tokens": int(row["completion_tokens"] or 0),
                "total_tokens": int(row["total_tokens"] or 0),
                "cache_read_tokens": int(row["cache_read_tokens"] or 0),
                "cache_write_tokens": int(row["cache_write_tokens"] or 0),
                "cache_write_1h_tokens": int(row["cache_write_1h_tokens"] or 0),
                "cache_hit_rate": round(float(row["cache_hit_rate"] or 0), 2),
                "cost_usd": round(float(row["cost_usd"]), 4) if row["cost_usd"] is not None else None,
                "cost_by_currency": row["cost_by_currency"],
            }
            for row in rows
        ]

    async def _fetch_grouped_usage(
        self,
        db: aiosqlite.Connection,
        query: str,
        params: tuple[Any, ...],
        group_columns: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
        result = [dict(row) for row in rows]
        await self._attach_currency_costs(db, result, params[0], group_columns)
        return result

    @staticmethod
    async def _attach_currency_costs(
        db: aiosqlite.Connection,
        rows: list[dict[str, Any]],
        cutoff: float,
        group_columns: tuple[str, ...],
    ) -> None:
        columns = ", ".join(group_columns)
        cursor = await db.execute(
            f"""
            SELECT {columns}, cost_currency AS currency, SUM(cost_usd) AS amount
            FROM (
                SELECT *, strftime('%Y-%m-%d', datetime(created_at, 'unixepoch', 'localtime')) AS day
                FROM llm_usage WHERE created_at >= ?
            )
            WHERE cost_currency IS NOT NULL AND cost_usd IS NOT NULL
            GROUP BY {columns}, cost_currency
            ORDER BY cost_currency
            """,
            (cutoff,),
        )
        costs: dict[tuple, list[dict[str, Any]]] = {}
        for item in await cursor.fetchall():
            key = tuple(item[column] for column in group_columns)
            costs.setdefault(key, []).append({
                "currency": item["currency"], "amount": round(float(item["amount"]), 4),
            })
        for row in rows:
            row["cost_by_currency"] = costs.get(tuple(row[column] for column in group_columns), [])

    async def _fetch_previous_cache_observation(
        self,
        db: aiosqlite.Connection,
        *,
        provider: str,
        model: str,
        request_kind: str,
        session_id: Any,
        created_at: float,
    ) -> aiosqlite.Row | None:
        if not session_id:
            return None
        cursor = await db.execute(
            """
            SELECT system_head_hash, tools_hash
            FROM llm_cache_observations
            WHERE session_id = ?
              AND provider = ?
              AND model = ?
              AND request_kind = ?
              AND created_at <= ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (session_id, provider, model, request_kind, created_at),
        )
        return await cursor.fetchone()

    @staticmethod
    def _bool_to_nullable_int(value: bool | None) -> int | None:
        if value is None:
            return None
        return 1 if value else 0

    @classmethod
    def _cache_observation_row_to_dict(cls, row: aiosqlite.Row) -> dict[str, Any]:
        data = {key: row[key] for key in row.keys()}
        data["cache_eligible"] = bool(data.get("cache_eligible"))
        data["cache_fields_seen"] = bool(data.get("cache_fields_seen"))
        data["system_head_reused"] = cls._nullable_int_to_bool(data.get("system_head_reused"))
        data["tools_reused"] = cls._nullable_int_to_bool(data.get("tools_reused"))
        data["tool_names"] = cls._loads_json_list(data.pop("tool_names_json", "[]"))
        data["predicted_miss_reasons"] = cls._loads_json_list(
            data.pop("predicted_miss_reasons_json", "[]")
        )
        return data

    @staticmethod
    def _nullable_int_to_bool(value: Any) -> bool | None:
        if value is None:
            return None
        return bool(value)

    @staticmethod
    def _loads_json_list(value: Any) -> list[Any]:
        try:
            parsed = json.loads(str(value or "[]"))
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []


def get_llm_usage_store() -> LLMUsageStore:
    """Get the shared LLM usage store instance."""
    global _llm_usage_store
    if _llm_usage_store is None:
        _llm_usage_store = LLMUsageStore()
    return _llm_usage_store


def set_llm_usage_store(store: LLMUsageStore | None) -> None:
    """Set the shared LLM usage store instance."""
    global _llm_usage_store
    _llm_usage_store = store
