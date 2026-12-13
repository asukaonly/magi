"""Safe YAML parsing shared by configuration and offline database checks."""

from typing import Any, TextIO

import yaml

_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load_yaml(stream: TextIO) -> Any:
    return yaml.load(stream, Loader=_SAFE_LOADER)
