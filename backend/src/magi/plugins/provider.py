"""Container-backed providers for plugin-domain runtime services."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from ..core.container import require_binding
from ..core.record_selection import RecordSource

if TYPE_CHECKING:
    from .manager import PluginManager
    from .projections import PluginProjectionService
    from .sources import SourceRegistry


def resolve_plugin_manager() -> "PluginManager":
    """Return the active plugin manager binding."""
    return cast("PluginManager", require_binding("plugin_manager"))


def resolve_plugin_projection_service() -> "PluginProjectionService":
    """Return the active plugin projection service binding."""
    return cast(
        "PluginProjectionService",
        require_binding("plugin_projection_service"),
    )


def resolve_source_registry() -> "SourceRegistry":
    """Return the active source registry binding."""
    return cast("SourceRegistry", require_binding("source_registry"))


def resolve_record_source(choice: RecordSource) -> str | None:
    """Resolve an enabled source on the same connection revision chosen by the owner."""
    from .connections import ConnectionNotFoundError

    registry = resolve_source_registry()
    try:
        registered = registry.resolve_source(choice.source_name, connection_id=choice.connection_id)
    except ValueError:
        return None  # An ambiguous source cannot authorize either account.
    if registered is None:
        return None
    plugin_id, _, source, spec = registered
    try:
        connection = resolve_plugin_manager().connection_store.get(choice.connection_id)
    except ConnectionNotFoundError:
        return None
    if not connection.enabled or connection.revision != choice.connection_revision:
        return None
    if connection.plugin_id != plugin_id or connection != source.connection:
        return None
    configured = connection.settings.get("sources", {})
    defaults = spec.metadata.get("default_settings", {})
    if not isinstance(configured, dict) or not isinstance(defaults, dict):
        return None
    settings = configured.get(choice.source_name, {})
    if not isinstance(settings, dict) or settings.get("enabled", defaults.get("enabled", True)) is not True:
        return None
    local_id = source.source_id
    return local_id if isinstance(local_id, str) and local_id else None
