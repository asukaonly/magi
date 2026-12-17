"""Shared list/count filters for the product knowledge browser."""

from typing import Literal

from ..profile_protection import PRIVATE_PROFILE_FAMILIES

KnowledgeStatusGroup = Literal["needsReview", "active", "conflicted", "deprecated"]

# A cleared field still owns its slot to suppress stale reprojections.
ASSERTION_FACT_SQL = "NOT (source_domain = 'settings_profile' AND trait_value = '')"

RELATION_STATUS_GROUP_SQL = """CASE
    WHEN status IN ('deprecated', 'superseded', 'expired', 'archived', 'rejected', 'user_rejected') THEN 'deprecated'
    WHEN status IN ('conflicted', 'contradicted') THEN 'conflicted'
    ELSE 'active' END"""

ASSERTION_STATUS_GROUP_SQL = """CASE
    WHEN user_feedback = 'rejected'
      OR validation_state IN ('deprecated', 'user_rejected', 'rejected', 'superseded', 'expired', 'archived')
      OR status IN ('deprecated', 'user_rejected', 'rejected', 'superseded', 'expired', 'archived') THEN 'deprecated'
    WHEN validation_state IN ('conflicted', 'contradicted')
      OR status IN ('conflicted', 'contradicted') THEN 'conflicted'
    WHEN user_feedback = 'confirmed' OR validation_state IN ('stable', 'corroborated')
      OR status = 'stable' THEN 'active'
    ELSE 'needsReview' END"""


def status_group_clause(
    expression: str, status_group: KnowledgeStatusGroup | None
) -> tuple[str, list[str]]:
    """Return the same status classification for paginated rows and totals."""
    if status_group is None:
        return "", []
    return f" AND ({expression}) = ?", [status_group]


PendingAssertionGroup = Literal["decision", "observation"]
PendingAssertionScope = PendingAssertionGroup | Literal["preview"]


def pending_assertion_clause(group: PendingAssertionScope, now: float) -> tuple[str, list[float | str]]:
    """Apply the same subject-independent decision policy before list and count limits."""
    families = sorted(PRIVATE_PROFILE_FAMILIES)
    placeholders = ", ".join("?" for _ in families)
    family = "lower(substr(trim(trait_name), 1, instr(trim(trait_name) || '.', '.') - 1))"
    private = f"{family} IN ({placeholders})"
    direct = f"(validation_state = 'contradicted' OR {family} = 'communication')"
    decision = f"({direct} OR {private})"
    condition = {
        "decision": decision,
        "observation": f"NOT {decision}",
        "preview": f"{direct} AND NOT ({private})",
    }[group]
    return (
        " AND validation_state IN ('tentative', 'contradicted')"
        " AND COALESCE(user_feedback, '') NOT IN ('confirmed', 'rejected')"
        " AND status NOT IN ('expired','deprecated','rejected')"
        " AND (valid_from IS NULL OR valid_from <= ?) AND (valid_to IS NULL OR valid_to > ?)"
        f" AND {condition}",
        [now, now, *families],
    )
