"""Observe the production retrieval stages during a single sequential replay."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from functools import wraps
from inspect import signature
from typing import Any

import pytest

from magi.awareness.retrieval import service as retrieval
from magi.memory.answer_support import FactSupport
from magi.memory.hybrid_retrieval.heuristic_reranker import HeuristicRetrievalReranker
from magi.memory.hybrid_retrieval.l1_execution import L1ExecutionMixin
from magi.memory.hybrid_retrieval.result_fusion import ResultFusion


class StageCapture:
    """Keep ordered IDs and final-page evidence decisions, never the text."""

    stages = ("vector", "bm25", "rrf", "pool", "heuristic", "rerank", "budget", "projection")

    def __init__(self) -> None:
        self._orders: dict[str, list[list[str]]] = defaultdict(list)
        self._levels: dict[str, str] = {}

    def clear(self) -> None:
        self._orders.clear()
        self._levels.clear()

    def support(self, event_id: str) -> str:
        """Distinguish a skipped check from a negative evidence judgment."""
        return self._levels.get(event_id, "unassessed")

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
        self._observe_page_support(monkeypatch)

    def _observe_page_support(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # An instrumented revision without a graded assessment cannot report levels.
        assessment = getattr(FactSupport, "assess", None)
        if assessment is None:
            return
        check = retrieval.fact_limit
        checking_page = False

        @wraps(check)
        def observe_check(*args: Any, **kwargs: Any) -> Any:
            nonlocal checking_page
            checking_page = not kwargs.get("order", False)
            if checking_page:
                self._levels.clear()
            try:
                return check(*args, **kwargs)
            finally:
                checking_page = False

        @wraps(assessment)
        def observe_level(requirement: FactSupport, item: dict[str, Any], *args: Any, **kwargs: Any) -> str:
            level = assessment(requirement, item, *args, **kwargs)
            if checking_page and item.get("memory_ref"):
                self._levels[item["memory_ref"]] = level
            return level

        monkeypatch.setattr(retrieval, "fact_limit", observe_check)
        monkeypatch.setattr(FactSupport, "assess", observe_level)


def evidence_counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Separate page-level sufficiency from per-original support and omissions."""
    targets = Counter[str](dict.fromkeys(
        ("direct", "conditional", "contextual", "insufficient", "unassessed", "missing"), 0,
    ))
    others: Counter[str] = Counter()
    coverage: Counter[str] = Counter()
    limits: Counter[str] = Counter()
    unreviewed = 0
    no_target = other_only = complete_direct = controls = 0
    for row in rows:
        gold = set(row["ranks"])
        visible = row["support"]
        targets.update(visible.get(key, "missing") for key in gold)
        others.update(level for key, level in visible.items() if key not in gold)
        if row.get("reason"):
            coverage[row["reason"]] += 1
        if row.get("fact_limit"):
            limits[row["fact_limit"]] += 1
        unreviewed += row.get("answerability") == "unreviewed"
        if not row["sufficient"]:
            continue
        if not gold:
            controls += 1
        else:
            direct = {key for key, level in visible.items() if level == "direct"}
            no_target += gold.isdisjoint(visible)
            other_only += bool(direct) and gold.isdisjoint(direct)
            complete_direct += gold.issubset(direct)
    return {
        "target_levels": dict(targets),
        "non_target_levels": dict(others),
        "unreviewed_pages": unreviewed,
        "fact_limits": dict(limits),
        "coverage_reasons": dict(coverage),
        "sufficient_no_target_visible": no_target,
        "sufficient_only_non_target_direct": other_only,
        "sufficient_all_targets_direct": complete_direct,
        "controls_sufficient": controls,
    }
