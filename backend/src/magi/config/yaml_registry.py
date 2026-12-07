"""Fast safe YAML reads and bounded caches for bundled model registries."""

from collections import OrderedDict
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Generic, TextIO, TypeVar

import yaml

_T = TypeVar("_T")
_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load_yaml(stream: TextIO) -> Any:
    return yaml.load(stream, Loader=_SAFE_LOADER)


class RegistryCache(Generic[_T]):
    """Share parsed registries while their source file signature is current."""

    def __init__(self, parse: Callable[[Any], _T]) -> None:
        self._parse = parse
        self._entries: OrderedDict[tuple[Path, int, int], _T] = OrderedDict()
        self._lock = RLock()

    def load(self, path: Path) -> _T:
        path = path.resolve()
        with self._lock:
            stat = path.stat()
            key = (path, stat.st_mtime_ns, stat.st_size)
            if key in self._entries:
                self._entries.move_to_end(key)
                return self._entries[key]
            with path.open(encoding="utf-8") as stream:
                value = self._parse(safe_load_yaml(stream) or {})
            self._entries[key] = value
            if len(self._entries) > 16:
                self._entries.popitem(last=False)
            return value

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
