"""Shared SQL contract for selecting one current Claim route outcome."""

from __future__ import annotations

_ENTITY_REF_VERSIONS = """
current_entity_ref_versions AS (
    SELECT
        refs.claim_id,
        MAX(
            CASE WHEN refs.ref_role = 'subject'
                THEN refs.resolution_version ELSE 0 END
        ) AS subject_resolution_version,
        MAX(
            CASE WHEN refs.ref_role = 'object'
                THEN refs.resolution_version ELSE 0 END
        ) AS object_resolution_version
    FROM l2_claim_entity_refs AS refs
    WHERE refs.invalidated_at IS NULL {claim_constraint}
    GROUP BY refs.claim_id
)
""".strip()

CURRENT_ENTITY_REF_VERSIONS_CTE = _ENTITY_REF_VERSIONS.format(claim_constraint="")

LATEST_ROUTE_ORDER_SQL = """
outcomes.route_contract_version DESC,
CASE WHEN instr(outcomes.attempt_key || ':', (
    'route-reproject:v' || CAST(outcomes.route_contract_version AS TEXT)
    || ':' || CASE
        WHEN COALESCE(route_refs.subject_resolution_version, 0) > 0
        THEN 's' || CAST(route_refs.subject_resolution_version AS TEXT) || ':'
        ELSE ''
    END || 'r' || CAST(
        COALESCE(route_refs.object_resolution_version, 0) AS TEXT
    ) || ':' || outcomes.claim_id || ':'
)) = 1 THEN 1 ELSE 0 END DESC,
outcomes.created_at DESC,
outcomes.outcome_id DESC
""".strip()

# The caller supplies requested_claims(claim_id). Rank every live route for
# those claims so a superseding unrouted or differently routed outcome still wins.
_requested_refs = _ENTITY_REF_VERSIONS.format(
    claim_constraint="AND refs.claim_id IN (SELECT claim_id FROM requested_claims)"
)
LATEST_REQUESTED_ROUTES_CTES = f"""
{_requested_refs},
latest_routes AS (
    SELECT outcomes.claim_id, outcomes.attempt_key, outcomes.target_slot_key,
           outcomes.route_contract_version, outcomes.outcome,
           CAST(json_extract(outcomes.details_json, '$.value_fingerprint') AS TEXT) AS value_fingerprint,
           ROW_NUMBER() OVER (PARTITION BY outcomes.claim_id ORDER BY {LATEST_ROUTE_ORDER_SQL}) AS route_rank
    FROM l2_claim_projection_outcomes AS outcomes
    LEFT JOIN current_entity_ref_versions AS route_refs ON route_refs.claim_id = outcomes.claim_id
    WHERE outcomes.target_kind = 'route' AND outcomes.invalidated_at IS NULL
      AND outcomes.claim_id IN (SELECT claim_id FROM requested_claims)
)
""".strip()

REQUESTED_ROUTE_KEYS_CTE = """
requested_keys AS (
    SELECT
        CAST(json_extract(value, '$.target_slot_key') AS TEXT)
            AS target_slot_key,
        CAST(json_extract(value, '$.value_fingerprint') AS TEXT)
            AS value_fingerprint,
        json_extract(value, '$.fact_valid_from') AS fact_valid_from,
        json_extract(value, '$.fact_valid_to') AS fact_valid_to
    FROM json_each(?)
)
""".strip()

# requested_keys contains only the slot/value/validity periods under consideration.
REQUESTED_VALUE_CLAIMS_CTE = """
requested_claims AS (
    SELECT DISTINCT outcomes.claim_id
    FROM requested_keys AS requested
    CROSS JOIN l2_claim_projection_outcomes AS outcomes INDEXED BY idx_l2_claim_route_value
    JOIN l2_grounded_claims AS claims ON claims.claim_id = outcomes.claim_id
    WHERE outcomes.target_kind = 'route' AND outcomes.outcome = 'routed'
      AND outcomes.invalidated_at IS NULL AND outcomes.target_slot_key = requested.target_slot_key
      AND CAST(json_extract(outcomes.details_json, '$.value_fingerprint') AS TEXT) = requested.value_fingerprint
      AND claims.availability = 'active'
      AND claims.fact_valid_from IS requested.fact_valid_from
      AND claims.fact_valid_to IS requested.fact_valid_to
)
""".strip()

__all__ = [
    "CURRENT_ENTITY_REF_VERSIONS_CTE",
    "LATEST_ROUTE_ORDER_SQL",
    "LATEST_REQUESTED_ROUTES_CTES",
    "REQUESTED_ROUTE_KEYS_CTE",
    "REQUESTED_VALUE_CLAIMS_CTE",
]
