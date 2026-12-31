from magi.memory.l2.assertions.candidate_normalization import normalize_assertion_candidate


def test_normalize_assertion_candidate_prepares_write_shape() -> None:
    normalized = normalize_assertion_candidate(
        {
            "entity_id": "user:u1",
            "entity_type": "unknown_type",
            "trait_family": "",
            "trait_name": "favorite_food",
            "trait_value": {"b": 2, "a": 1},
            "evidence_events": ["event:evt-2", "#evt-1"],
            "target_entity_type": "place",
            "target_entity_id": "entity:manner_coffee",
            "target_scope": " ",
            "temporal_scope": "",
            "decay_policy": " evidence_only ",
            "last_validated_at": 1234.0,
            "context_ref_id": " ctx-9 ",
            "expires_at": "1294",
            "memory_subdomain": " profile ",
            "natural_summary": f"  {'x' * 520}  ",
        },
        now=2000.0,
    )

    assert normalized["entity_type"] == "other"
    assert normalized["trait_family"] == "preference_profile"
    assert normalized["trait_value"] == '{"a": 1, "b": 2}'
    assert normalized["evidence_events"] == ["event:evt-2", "#evt-1"]
    assert normalized["target_entity_type"] == "place"
    assert normalized["target_entity_id"] == "entity:manner_coffee"
    assert normalized["target_scope"] == "global"
    assert normalized["temporal_scope"] == "session"
    assert normalized["decay_policy"] == "evidence_only"
    assert normalized["decay_anchor_at"] == 1234.0
    assert normalized["context_ref_id"] == "ctx-9"
    assert normalized["expires_at"] == 1294.0
    assert normalized["memory_subdomain"] == "profile"
    assert normalized["natural_summary"] == "x" * 500
