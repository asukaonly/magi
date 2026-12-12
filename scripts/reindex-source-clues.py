#!/usr/bin/env python3
"""Inspect or apply one page of retained source clues to an offline Magi root."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--user-id", required=True)
    parser.add_argument("--connection-id", required=True)
    parser.add_argument("--after-id", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--apply", action="store_true", help="Commit this page to local SQLite")
    args = parser.parse_args()
    if not 1 <= args.limit <= 250 or args.after_id < 0:
        parser.error("Use a page size of 1 to 250 and a nonnegative position")
    root = args.root.expanduser().absolute()
    if not (root / "runtime" / "plugin_sources.db").is_file():
        print(json.dumps({"status": "skipped", "reason": "missing_store", "vectors": "unchanged"}))
        return 1
    # Importing the application can initialize its default runtime directory.
    os.environ["MAGI_HOME"] = str(root)
    logging.disable(logging.CRITICAL)
    repo = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(repo / "backend" / "src"), str(repo / "sdk" / "src")]
    from magi.utils.worker_instance import WorkerInstance

    reason = "offline_lease_unavailable"
    try:
        with WorkerInstance(root):
            reason = "maintenance_unavailable"
            from magi.bootstrap.source_reindex import run_page
            from magi.utils.runtime import RuntimePaths

            result = asyncio.run(run_page(
                RuntimePaths(base_dir=root), user_id=args.user_id, connection_id=args.connection_id,
                after_id=args.after_id, limit=args.limit, apply=args.apply,
            ))
    except Exception:
        # Driver, validation and filesystem messages can contain private configuration or evidence.
        result = {"status": "skipped", "reason": reason, "vectors": "unchanged"}
    print(json.dumps(result, sort_keys=True))
    return int(result["status"] == "skipped")


if __name__ == "__main__":
    raise SystemExit(main())
