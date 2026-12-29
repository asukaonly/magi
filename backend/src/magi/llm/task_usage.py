"""Per-task accounting from admitted provider dispatches, with native-currency charges."""

from __future__ import annotations

from collections import defaultdict

import aiosqlite
from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, NonNegativeInt, PositiveInt


class _UsageValue(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)


class Charge(_UsageValue):
    currency: str
    amount: NonNegativeFloat


class _Activity(_UsageValue):
    dispatches: PositiveInt
    retries: NonNegativeInt
    auxiliary: NonNegativeInt
    unmetered: NonNegativeInt
    known_tokens: NonNegativeInt


class TaskUsageGroup(_Activity):
    """A branch may have several providers, purposes and currencies."""

    branch_id: str = Field(exclude=True, repr=False)
    branch: PositiveInt
    request_kind: str
    provider: str
    model: str
    decisions: NonNegativeInt
    cost_currency: str | None
    known_cost: NonNegativeFloat | None


class TaskUsage(_Activity):
    """Count decisions once across all groups, and never sum unlike currencies."""

    observed_decisions: NonNegativeInt
    unpriced: NonNegativeInt
    cost_by_currency: tuple[Charge, ...]
    groups: tuple[TaskUsageGroup, ...]


_BY_ROOT = """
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
       sum(cost_usd) FILTER (WHERE cost_currency IS NOT NULL) AS known_cost
FROM ledger
GROUP BY branch_id, request_kind, provider, model, cost_currency
ORDER BY min(id)
"""


async def read_task_usage(db: aiosqlite.Connection, *, root_kind: str, root_id: str) -> TaskUsage | None:
    """Number branches by first appearance and omit internal IDs from the wire."""
    db.row_factory = aiosqlite.Row
    async with db.execute(_BY_ROOT, (root_kind, root_id)) as cursor:
        rows = list(await cursor.fetchall())
    if not rows:
        return None
    branches: dict[str, int] = {}
    charges: dict[str, float] = defaultdict(float)
    groups = []
    for row in rows:
        values = dict(row)
        del values["root_decisions"]
        branch = branches.setdefault(values["branch_id"], len(branches) + 1)
        group = TaskUsageGroup.model_validate({**values, "branch": branch})
        groups.append(group)
        if group.known_cost is not None and group.cost_currency is not None:
            charges[group.cost_currency] += group.known_cost
    return TaskUsage(
        observed_decisions=rows[0]["root_decisions"],
        dispatches=sum(g.dispatches for g in groups),
        retries=sum(g.retries for g in groups),
        auxiliary=sum(g.auxiliary for g in groups),
        unmetered=sum(g.unmetered for g in groups),
        unpriced=sum(g.dispatches for g in groups if g.known_cost is None),
        known_tokens=sum(g.known_tokens for g in groups),
        cost_by_currency=tuple(Charge(currency=code, amount=charges[code]) for code in sorted(charges)),
        groups=tuple(groups),
    )
