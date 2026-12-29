#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  cat <<'USAGE'
Usage: scripts/run-backend-smoke.sh [--check] [pytest targets...]

Run the backend smoke suite plus any named tests. Give paths relative to backend/.
Use --check to also run Ruff, the backend type gate and the import-layer checks.
USAGE
  exit 0
fi

cd "$ROOT_DIR/backend"

export PYTHONPATH="$ROOT_DIR/backend/src:$ROOT_DIR/sdk/src:$ROOT_DIR/chat-storage/src${PYTHONPATH:+:$PYTHONPATH}"

if [[ "${1:-}" == "--check" ]]; then
  shift
  python "$ROOT_DIR/scripts/check-file-size-ratchet.py"
  python -m ruff check --config pyproject.toml src/magi ../chat-storage/src ../sdk/src
  "$ROOT_DIR/scripts/run-backend-type-gate.sh"
  lint-imports
fi

pytest \
  tests/architecture/test_capability_dependencies.py \
  tests/transport/test_http_app.py \
  tests/transport/test_http_middleware.py \
  tests/runtime/test_tauri_dev_backend_lifecycle.py \
  tests/tools/test_feature_gating.py \
  -q "$@"
