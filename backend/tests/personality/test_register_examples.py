"""Shared register example contract for generation and selection."""

from __future__ import annotations

import pytest

from magi.personality.register_examples import parse_register_example


@pytest.mark.parametrize("value", [
    "", "Only the response", "[User: Hello]", "[User: ]\nReply", "[User: Hello]\n   ",
    "[User: One]\nFirst\n[User: Two]\nSecond", "[User: Hello]\n[User: Hello]",
])
def test_register_example_requires_one_cue_and_reply(value: str) -> None:
    assert parse_register_example(value) is None


def test_register_example_preserves_multiline_replies_and_literal_brackets() -> None:
    assert parse_register_example("  [User: Check [a] please.]\r\nAnswer\nsecond line  ") == (
        "Check [a] please.", "Answer\nsecond line",
    )
