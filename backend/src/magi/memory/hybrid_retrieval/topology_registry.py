"""Graph predicates and object types for explicit affinity answer kinds."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TopologySpec:
    """Declarative description of an answer_kind's edge-fetch topology."""

    primary_predicates: tuple[str, ...]
    primary_object_types: tuple[str, ...]


ANSWER_KIND_TOPOLOGIES: dict[str, TopologySpec] = {
    "creator": TopologySpec(
        primary_predicates=("FOLLOWS", "LIKES", "INTERESTED_IN", "DISLIKES"),
        primary_object_types=("presence", "person"),
    ),
    "place": TopologySpec(
        primary_predicates=("VISITED", "LIKES", "DISLIKES"),
        primary_object_types=("place",),
    ),
    "topic": TopologySpec(
        primary_predicates=("INTERESTED_IN", "LIKES", "DISLIKES"),
        primary_object_types=("topic",),
    ),
    "software": TopologySpec(
        primary_predicates=("USES", "LIKES", "DISLIKES"),
        primary_object_types=("software",),
    ),
    "person": TopologySpec(
        primary_predicates=(),
        primary_object_types=("person", "presence"),
    ),
}
