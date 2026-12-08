"""Plugin i18n helpers - re-exported from magi-plugin-sdk."""
from pathlib import Path
from threading import RLock

from magi_plugin_sdk.i18n import (  # noqa: F401
    DEFAULT_LANGUAGE,
    LANGUAGE_ALIASES,
    PluginI18n,
    get_current_language,
    get_explicit_current_language,
    language_context,
    set_current_language,
)
from ..i18n import get_effective_language


def resolve_host_plugin_language() -> str:
    """Resolve the active language for plugin calls across host and subprocess boundaries."""
    explicit = get_explicit_current_language()
    if explicit:
        return explicit
    return get_effective_language(default=DEFAULT_LANGUAGE)


_i18n_lock = RLock()
_i18n_cache: dict[tuple[str, Path], tuple[tuple, PluginI18n]] = {}


def get_plugin_i18n(plugin_id: str, plugin_dir: str) -> PluginI18n:
    root = Path(plugin_dir).resolve()
    key = (plugin_id, root)
    with _i18n_lock:
        files = []
        for path in sorted((root / "i18n").glob("*.json")):
            try:
                stat = path.stat()
            except OSError:
                continue
            files.append((path.name, stat.st_ino, stat.st_mtime_ns, stat.st_size))
        signature = tuple(files)
        cached = _i18n_cache.get(key)
        if cached is not None and cached[0] == signature:
            return cached[1]
        value = PluginI18n(plugin_id, root)
        if len(_i18n_cache) >= 128:
            _i18n_cache.pop(next(iter(_i18n_cache)))
        _i18n_cache[key] = signature, value
        return value


def clear_plugin_i18n_cache(plugin_id: str) -> None:
    with _i18n_lock:
        for key in list(_i18n_cache):
            if key[0] == plugin_id:
                del _i18n_cache[key]
