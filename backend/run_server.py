#!/usr/bin/env python3
"""
Magi backend server launcher.

In desktop mode the Rust gateway spawns this script with --role=ipc_worker.
The collector entry runs only a device source and its reliable transport queue.
"""
import sys
import os
import traceback
import time

# Suppress leaked-semaphore warning from HuggingFace tokenizers in forked processes
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

# Add src directory to Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

def main() -> None:
    if "--demo-worker" in sys.argv:
        if sys.argv[1:] != ["--demo-worker"]:
            raise ValueError("The sample worker accepts no configuration")
        from magi.demo.environment import prepare_worker

        root = prepare_worker()
        from magi.bootstrap.demo_worker import run_demo

        run_demo(root)
        return

    if sys.argv[1:2] == ["--check-storage-runtime"]:
        import asyncio
        from magi.config.memory_models import ChromaVectorSettings
        from magi.memory.embedding.chroma_client import ChromaVectorClient

        for backend in sys.argv[2:]:
            if backend != "chroma":
                raise ValueError("Unknown storage runtime")
            asyncio.run(ChromaVectorClient(ChromaVectorSettings()).close())
        return
    if sys.argv[1:] == ["--check-inference-runtime"]:
        from magi.utils.inference_runtime import validate_inference_runtime

        validate_inference_runtime()
        return

    if sys.argv[1:2] == ["--collector"]:
        from magi.collector.cli import main as run_collector
        raise SystemExit(run_collector(sys.argv[2:]))

    from magi.utils.log_redaction import install_redacting_standard_streams

    install_redacting_standard_streams()
    started_at = time.monotonic()
    print("[startup] worker.entry", file=sys.stderr, flush=True)

    from magi_plugin_sdk.runtime_paths import get_magi_home
    from magi.utils.worker_instance import WorkerInstance

    parent_value = os.environ.pop("MAGI_SERVER_PARENT_PID", None)
    parent_pid = int(parent_value) if parent_value is not None else None
    # Acquire ownership before importing modules that open runtime logs or stores.
    with WorkerInstance(get_magi_home(), parent_pid):
        audited_at = time.monotonic()
        print(
            f"[startup] worker.private_data_ready elapsed_ms={(audited_at - started_at) * 1000:.1f}",
            file=sys.stderr, flush=True,
        )
        from magi.bootstrap.process_roles import PROCESS_ROLE_ENV_VAR, PROCESS_ROLE_VALUE
        from magi.bootstrap.worker_app import main as run_ipc_worker

        print(
            f"[startup] worker.imports_ready duration_ms={(time.monotonic() - audited_at) * 1000:.1f} "
            f"elapsed_ms={(time.monotonic() - started_at) * 1000:.1f}",
            file=sys.stderr, flush=True,
        )
        os.environ[PROCESS_ROLE_ENV_VAR] = PROCESS_ROLE_VALUE
        run_ipc_worker()


def run() -> int:
    """Run the desktop worker and convert startup failures into an exit code."""
    try:
        main()
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
