"""Release native inference resources off the async event loop."""

import gc
from typing import Any


def release_onnx_runtime(runtime: list[Any]) -> None:
    runtime.clear()
    gc.collect()
