"""Entity label provenance and typed identifier parsing."""

from __future__ import annotations

import pytest

from magi.memory.entity_display import (
    EntityLabel,
    resolve_entity_label,
    is_hash_like_slug,
    parse_entity_id,
)


# ---- parse_entity_id ----

@pytest.mark.parametrize(
    "entity_id_input,expected_type,expected_identifier",
    [
        pytest.param("user:local_user", "user", "local_user", id="parse_user_local_user"),
        pytest.param("topic:rust", "topic", "rust", id="parse_topic_rust"),
        pytest.param(
            "organization:74f953b57f75", "organization", "74f953b57f75", id="parse_org_with_hash"
        ),
        pytest.param(
            "presence:account_a1b2c3d4",
            "presence",
            "account_a1b2c3d4",
            id="parse_presence_with_account_prefix",
        ),
    ],
)
def test_parse_entity_id_preserves_type_and_value(
    entity_id_input, expected_type, expected_identifier
):
    assert parse_entity_id(entity_id_input) == (expected_type, expected_identifier)


@pytest.mark.parametrize(
    "entity_id_input",
    [
        pytest.param("bare_hash_no_type", id="parse_no_colon_returns_none"),
        pytest.param("", id="parse_empty_returns_none"),
        pytest.param(":", id="parse_only_colon_returns_none"),
    ],
)
def test_parse_entity_id_rejects_missing_components(entity_id_input):
    assert parse_entity_id(entity_id_input) is None


def test_parse_multiple_colons_keeps_first_split():
    """Some entity_ids may have colons in the slug; only split on the first."""
    assert parse_entity_id("preference:address_form:子涵") == ("preference", "address_form:子涵")


# ---- is_hash_like_slug ----

@pytest.mark.parametrize(
    "expected_match,identifier",
    [
        pytest.param(False, "abc1234"),
        pytest.param(True, "abc12345"),
        pytest.param(True, "abc123456"),
        pytest.param(False, "rust"),
        pytest.param(True, "74f953b57f75", id="hash_like_pure_hex_12_chars"),
        pytest.param(True, "a1b2c3d4e5f60718", id="hash_like_pure_hex_16_chars"),
        pytest.param(False, "local_user", id="not_hash_like_username"),
        pytest.param(False, "account_a1b2c3d4", id="not_hash_like_mixed_with_underscores"),
        pytest.param(False, "", id="not_hash_like_empty"),
    ],
)
def test_hash_detection_distinguishes_names_from_hex_ids(expected_match, identifier):
    assert is_hash_like_slug(identifier) is expected_match


def test_hash_like_long_hex_with_some_non_hex():
    """If 80%+ is hex AND length >= 8, still hash-like. 1 non-hex char in 16 hex chars = still hash-like."""
    assert is_hash_like_slug("74f953b57f75gh01") is True  # 14/16 = 87.5% hex


# ---- resolve_entity_label ----

def test_display_canonical_name_wins():
    """When canonical_name is present, use it regardless of entity_id."""
    canonical = {"74f953b57f75": "字节跳动"}
    assert resolve_entity_label("74f953b57f75", canonical) == EntityLabel("字节跳动")


@pytest.mark.parametrize(
    ("entity_id", "expected"),
    [
        ("user:local_user", EntityLabel("local_user", "user")),
        ("topic:rust", EntityLabel("rust", "topic")),
        ("organization:74f953b57f75", EntityLabel("(未命名 organization)")),
        ("bare_hash_no_type", None),
        ("", None),
        ("presence:account_a1b2c3d4", EntityLabel("account_a1b2c3d4", "presence")),
    ],
)
def test_display_without_catalog_uses_slug_or_unnamed_fallback(entity_id, expected):
    assert resolve_entity_label(entity_id, {}) == expected
