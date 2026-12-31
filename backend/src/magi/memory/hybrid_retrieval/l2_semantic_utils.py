"""Semantic-frame helper functions for L2 hybrid retrieval."""

from __future__ import annotations

from .models import L2SemanticFrame


def predicates_for_semantic_frame(semantic_frame: L2SemanticFrame) -> list[str]:
    if semantic_frame.query_family == "affinity" and semantic_frame.answer_kind == "creator":
        return ["FOLLOWS", "LIKES", "DISLIKES", "INTERESTED_IN"]
    if semantic_frame.query_family == "affinity" and semantic_frame.answer_kind == "place":
        return ["VISITED", "LIKES", "DISLIKES"]
    if semantic_frame.query_family == "affinity" and semantic_frame.answer_kind == "software":
        return ["USES", "LIKES", "DISLIKES"]
    if semantic_frame.query_family == "affinity" and semantic_frame.answer_kind == "topic":
        return ["INTERESTED_IN", "LIKES", "DISLIKES"]
    return []
