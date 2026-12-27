"""
Configuration Loader - Runtime configuration management.

Configuration Sources (priority order):
    1. Runtime config files:
       - ~/.magi/config/agent.yaml
       - ~/.magi/config/llm.yaml
       - ~/.magi/config/lifecycle.yaml
       - ~/.magi/config/plugins/index.yaml
    2. Pydantic model defaults (lowest priority)

Directory Structure:
    ~/.magi/
    ├── config/
    │   ├── agent.yaml           # Host/runtime configuration (without llm block)
    │   ├── llm.yaml             # LLM override-only configuration
    │   ├── lifecycle.yaml       # Data lifecycle and cleanup policy
    │   └── plugins/
    │       └── index.yaml       # Installed package identity, trust and consent
    ├── data/
    │   ├── app/                 # Durable app-owned stores
    │   ├── chat/                # Chat-domain source of truth
    │   ├── memory/              # Memory-layer databases
    │   └── resources/           # Durable managed assets
    ├── runtime/                 # Runtime coordination and observability stores
    ├── cache/                   # Rebuildable plugin/runtime cache state
    └── personalities/           # Personality files

First Run:
    If ~/.magi/config/agent.yaml doesn't exist,
    it will be copied from backend/configs/config.example.yaml.
    An empty installed-package metadata index is created at plugins/index.yaml.
"""
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from magi_plugin_sdk.runtime_paths import get_magi_home
from threading import RLock
from typing import Optional, Dict, Any, Tuple

from .models import AppConfig
from .loader_file_ops import ConfigLoaderFileOpsMixin
from .loader_persistence import ConfigLoaderPersistenceMixin
from .plugin_layout import ConfigPluginLayoutMixin
from ..utils.diagnostic_logging import set_full_content_logging_enabled
from ..utils.log_redaction import refresh_known_log_secrets
from ..utils.packaged_paths import get_backend_root
from ..utils.yaml_loader import safe_load_yaml

logger = logging.getLogger(__name__)


# =============================================================================
# Paths
# =============================================================================


def get_config_dir() -> Path:
    """Get runtime config directory"""
    return get_magi_home() / "config"


def get_config_file() -> Path:
    """Get runtime config file path"""
    return get_config_dir() / "agent.yaml"


def get_plugins_config_dir() -> Path:
    """Get plugin config directory path."""
    return get_config_dir() / "plugins"


def get_plugins_index_file() -> Path:
    """Get plugin index config file path."""
    return get_plugins_config_dir() / "index.yaml"


def get_llm_config_file() -> Path:
    """Get runtime llm override config file path."""
    return get_config_dir() / "llm.yaml"


def get_lifecycle_config_file() -> Path:
    """Get runtime lifecycle policy config file path."""
    return get_config_dir() / "lifecycle.yaml"


def get_lifecycle_example_config_file() -> Path:
    """Get packaged lifecycle policy defaults file path."""
    return get_backend_root() / "configs" / "lifecycle.example.yaml"


def get_llm_provider_registry_file() -> Path:
    """Get packaged llm provider registry file path."""
    return get_backend_root() / "configs" / "llm_providers.yaml"


def get_example_config_file() -> Path:
    """Get example config file path (in package)"""
    return get_backend_root() / "configs" / "config.example.yaml"


def get_data_dir() -> Path:
    """Get data directory"""
    return get_magi_home() / "data"


# =============================================================================
# Config Loader
# =============================================================================
class ConfigLoader(ConfigLoaderPersistenceMixin, ConfigLoaderFileOpsMixin, ConfigPluginLayoutMixin):
    """
    Runtime configuration loader.

    - Loads from ~/.magi/config/agent.yaml
    - Creates default config on first run
    - Can save changes back to config file
    """

    def __init__(self):
        self._config: Optional[AppConfig] = None
        self._yaml_data: Dict[str, Any] = {}
        self._config_signature: Optional[Tuple[Tuple[str, int, int], ...]] = None
        self._config_file: Path = get_config_file()
        self._llm_config_file: Path = get_llm_config_file()
        self._lifecycle_config_file: Path = get_lifecycle_config_file()
        self._lifecycle_example_config_file: Path = get_lifecycle_example_config_file()
        self._llm_provider_registry_file: Path = get_llm_provider_registry_file()
        self._plugins_index_file: Path = get_plugins_index_file()
        self._persistence_lock = RLock()

    def load(self) -> AppConfig:
        """
        Load configuration from runtime location.

        Returns:
            AppConfig: Merged configuration
        """
        with self._persistence_lock:
            return self._load()

    def _load(self) -> AppConfig:
        if self._config is not None:
            current_signature = self._snapshot_config_signature()
            if self._config_signature == current_signature:
                return self._config

        # Ensure config directory exists and has default config when bootstrapping
        # or after external file changes invalidate the cached signature.
        self._ensure_config_exists()

        # Load YAML file
        self._yaml_data = self._load_yaml()
        refresh_known_log_secrets(self._yaml_data)

        # Build typed config from YAML
        self._config = self._build_config()
        set_full_content_logging_enabled(
            self._config.diagnostics.full_content_logging_enabled
        )
        self._config_signature = self._snapshot_config_signature()

        logger.info(f"Configuration loaded from {self._config_file}")
        return self._config

    def reload(self) -> AppConfig:
        """Reload configuration from file."""
        with self._persistence_lock:
            self._config = None
            self._yaml_data = {}
            self._config_signature = None
            return self._load()

    def complete_onboarding(self) -> None:
        """Commit only the setup marker, preserving the live authorization snapshot."""
        with self._persistence_lock:
            # The caller checked its revision against this exact cached snapshot.
            signature = self._config_signature
            if signature is None or signature != self._snapshot_config_signature():
                raise OnboardingConfigChanged
            with self._config_file.open("r", encoding="utf-8") as stream:
                raw = safe_load_yaml(stream)
            if not isinstance(raw, dict) or not isinstance(raw.get("preferences", {}), dict):
                raise ValueError("Invalid onboarding preferences")
            if raw.setdefault("preferences", {}).get("onboarding_completed", False) is not False:
                raise OnboardingConfigChanged
            # Write the unhydrated document, never cached plaintext credentials.
            raw["preferences"]["onboarding_completed"] = True
            if signature != self._snapshot_config_signature():
                raise OnboardingConfigChanged
            written = self._write_yaml_file(self._config_file, raw)
            self._yaml_data = {
                **self._yaml_data,
                "preferences": {**self._yaml_data.get("preferences", {}), "onboarding_completed": True},
            }
            # Only acknowledge our own file. Other split files may have changed externally.
            self._config_signature = tuple(
                written if before[0] == written[0] else before for before in signature
            )

    def get_config_path(self) -> Path:
        """Get the runtime config file path."""
        return self._config_file

    def get_raw_value(self, *keys: str, default: Any = None) -> Any:
        """Read a value from the cached raw YAML data by dotted key path."""
        self.load()  # ensure data is loaded and fresh
        node: Any = self._yaml_data
        for key in keys:
            if not isinstance(node, dict):
                return default
            node = node.get(key)
            if node is None:
                return default
        return node


# =============================================================================
# Global Instance & Public API
# =============================================================================

_loader: Optional[ConfigLoader] = None


class OnboardingConfigChanged(RuntimeError):
    """The persisted onboarding state changed after revision validation."""


def mark_onboarding_complete() -> None:
    """Commit the product-owned marker under an existing configuration write guard."""
    if _loader is None:
        raise RuntimeError("Configuration has not been loaded")
    _loader.complete_onboarding()


def get_config() -> AppConfig:
    """
    Get application configuration.

    Loads from runtime config files under ~/.magi/config/.

    Returns:
        AppConfig: Application configuration
    """
    global _loader

    if _loader is None:
        _loader = ConfigLoader()

    return _loader.load()


def reload_config() -> AppConfig:
    """Reload configuration from file."""
    global _loader

    if _loader is not None:
        return _loader.reload()

    return get_config()


@contextmanager
def config_write_guard() -> Iterator[None]:
    """Serialize a synchronous precondition check and persistence with all writers."""
    get_config()
    assert _loader is not None
    with _loader._persistence_lock:
        yield


def save_config(updates: Dict[str, Any]) -> bool:
    """
    Save configuration updates to runtime config file.

    Args:
        updates: Dict of path -> value (e.g., {"tools.weather.api_key": "xxx"})

    Returns:
        True if saved successfully
    """
    global _loader

    if _loader is None:
        _loader = ConfigLoader()
        _loader.load()

    return _loader.save(updates)


def delete_plugin_package(plugin_id: str) -> bool:
    """Delete a user-installed plugin package from split runtime config."""
    global _loader

    if _loader is None:
        _loader = ConfigLoader()
        _loader.load()

    return _loader.delete_plugin_package(plugin_id)


def get_loader() -> Optional[ConfigLoader]:
    """Get the global config loader instance."""
    return _loader


def get_user_preference(key: str, default: Any = None) -> Any:
    """Read a single user preference from the runtime config."""
    global _loader

    if _loader is None:
        _loader = ConfigLoader()
    return _loader.get_raw_value("preferences", key, default=default)


def get_config_file_path() -> Path:
    """Get the runtime config file path."""
    return get_config_file()
