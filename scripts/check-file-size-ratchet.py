#!/usr/bin/env python3
"""Keep new production files small and cap the size of existing large files."""

import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "scripts" / "file-size-baseline.json"
LIMIT = 800
SOURCE_ROOTS = {
    "backend/src/magi": {".py"},
    "chat-storage/src": {".py"},
    "sdk/src": {".py"},
    "frontend/src": {".ts", ".tsx"},
    "frontend/src-tauri/src": {".rs"},
    "crates": {".rs"},
}


def production_files(root: Path):
    for directory, extensions in SOURCE_ROOTS.items():
        source = root / directory
        for path in source.rglob("*"):
            if path.suffix not in extensions or not path.is_file():
                continue
            relative = path.relative_to(source)
            parts = relative.parts
            if directory == "backend/src/magi" and parts[:2] == ("db", "migrations") and "versions" in parts[2:-1]:
                continue
            if directory == "frontend/src" and ("__tests__" in parts or parts[:2] == ("api", "generated")):
                continue
            if path.suffix == ".rs" and (path.name == "tests.rs" or (directory == "crates" and "src" not in parts[1:-1])):
                continue
            yield path


def check(root: Path, baseline: dict[str, int]) -> list[str]:
    errors = []
    for name, ceiling in baseline.items():
        if type(ceiling) is not int or ceiling < LIMIT:
            errors.append(f"{name}: invalid ceiling {ceiling!r}")
    if errors:
        return sorted(errors)
    remaining = set(baseline)
    for path in production_files(root):
        name = path.relative_to(root).as_posix()
        remaining.discard(name)
        lines = len(path.read_bytes().splitlines())
        limit = baseline.get(name, LIMIT)
        if lines > limit:
            errors.append(f"{name}: {lines} lines exceeds {limit}")
    errors.extend(f"{name}: remove obsolete ceiling" for name in remaining)
    return sorted(errors)


def prior_ceilings() -> dict[str, int] | None:
    revision = "HEAD"
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if event_path:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
        base = event.get("pull_request", {}).get("base", {}).get("sha") or event.get("before")
        if base and base.strip("0"):
            revision = base
    subprocess.run(["git", "rev-parse", "--verify", f"{revision}^{{commit}}"], cwd=ROOT,
                   stdout=subprocess.DEVNULL, check=True)
    source = subprocess.run(
        ["git", "show", f"{revision}:scripts/file-size-baseline.json"], cwd=ROOT,
        capture_output=True, text=True,
    )
    # The baseline is absent on the parent of the change introducing the gate.
    return json.loads(source.stdout) if source.returncode == 0 else None


def raised_ceilings(baseline: dict[str, int], prior: dict[str, int]) -> list[str]:
    return [
        f"{name}: ceiling raised from {prior.get(name, LIMIT)} to {ceiling}"
        for name, ceiling in sorted(baseline.items()) if ceiling > prior.get(name, LIMIT)
    ]


def main() -> int:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    errors = check(ROOT, baseline)
    prior = prior_ceilings()
    if not errors and prior is not None:
        errors.extend(raised_ceilings(baseline, prior))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Production file size ratchet passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
