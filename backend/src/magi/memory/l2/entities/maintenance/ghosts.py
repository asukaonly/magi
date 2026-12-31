"""Ghost entity reference cleanup facade for L2 entity maintenance."""

from __future__ import annotations

from .ghosts_common import (
    _CatalogMaintenanceHostProtocol,
    _CatalogMaintenanceStatsProtocol,
    _merge_evidence_json,
)
from .ghosts_graph import L2EntityGhostGraphMaintenanceMixin
from .ghosts_tom import L2EntityTomGhostMaintenanceMixin


class L2EntityGhostMaintenanceMixin(
    L2EntityGhostGraphMaintenanceMixin,
    L2EntityTomGhostMaintenanceMixin,
):
    """Resolve ghost catalog IDs and rewrite affected graph/TOM rows."""


__all__ = [
    "L2EntityGhostMaintenanceMixin",
    "_CatalogMaintenanceHostProtocol",
    "_CatalogMaintenanceStatsProtocol",
    "_merge_evidence_json",
]
