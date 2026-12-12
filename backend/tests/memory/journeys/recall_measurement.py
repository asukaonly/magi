"""Observe the production retrieval stages during a single sequential replay."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from functools import wraps
from inspect import signature
from typing import Any

import pytest

from magi.awareness.retrieval import service as retrieval
from magi.memory.hybrid_retrieval.heuristic_reranker import HeuristicRetrievalReranker
from magi.memory.hybrid_retrieval.l1_execution import L1ExecutionMixin
from magi.memory.hybrid_retrieval.result_fusion import ResultFusion


class StageCapture:
    """Collect event IDs only, preserving each candidate path's actual order."""

    stages = ("vector", "bm25", "rrf", "pool", "heuristic", "rerank", "budget", "projection")

    def __init__(self) -> None:
        self._orders: dict[str, list[list[str]]] = defaultdict(list)

    def clear(self) -> None:
        self._orders.clear()

    def ranks(self, event_id: str) -> dict[str, int | None]:
        """Report the best rank across parallel plans, never a concatenated rank."""
        return {
            stage: min((order.index(event_id) + 1 for order in self._orders[stage] if event_id in order), default=None)
            for stage in self.stages
        }

    def counts(self) -> dict[str, list[int]]:
        return {stage: [len(order) for order in self._orders[stage]] for stage in self.stages}

    def _record(self, stage: str, rows: Iterable[dict[str, Any]]) -> None:
        self._orders[stage].append([row["event_id"] for row in rows])

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Record stage outputs without replacing any search or scoring decisions."""
        hydrate = L1ExecutionMixin._hydrate_and_rerank
        params = signature(hydrate)
        heuristic = HeuristicRetrievalReranker.rerank
        fusion = ResultFusion.apply
        project = retrieval.project_historical_recall

        @wraps(hydrate)
        async def observe_l1(*args: Any, **kwargs: Any) -> Any:
            bound = params.bind(*args, **kwargs).arguments
            paths = bound["path_debug"]["paths"]
            for name in ("vector", "bm25"):
                self._orders[name].append(list(paths[name]))
            self._orders["rrf"].append([key for key, _ in bound["fused"]])
            self._orders["pool"].append(list(bound["top_ids"]))
            rows = await hydrate(*args, **kwargs)
            self._record("rerank", rows)
            return rows

        @wraps(heuristic)
        async def observe_heuristic(*args: Any, **kwargs: Any) -> Any:
            rows = await heuristic(*args, **kwargs)
            if kwargs["layer"] == "L1":
                self._record("heuristic", rows)
            return rows

        @wraps(fusion)
        def observe_budget(*args: Any, **kwargs: Any) -> Any:
            result = fusion(*args, **kwargs)
            self._record("budget", result.l1_events)
            return result

        @wraps(project)
        def observe_projection(*args: Any, **kwargs: Any) -> Any:
            result = project(*args, **kwargs)
            self._orders["projection"].append([item["memory_ref"] for item in result.findings])
            return result

        monkeypatch.setattr(L1ExecutionMixin, "_hydrate_and_rerank", observe_l1)
        monkeypatch.setattr(HeuristicRetrievalReranker, "rerank", observe_heuristic)
        monkeypatch.setattr(ResultFusion, "apply", observe_budget)
        monkeypatch.setattr(retrieval, "project_historical_recall", observe_projection)
