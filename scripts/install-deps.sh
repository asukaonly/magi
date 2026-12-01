#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND_DIR="${ROOT_DIR}/frontend"
BACKEND_DIR="${ROOT_DIR}/backend"
PROJECT_PYTHON="${ROOT_DIR}/.venv/bin/python"

usage="Usage: scripts/install-deps.sh [--backend-only | --frontend-only]"
if [[ $# -gt 1 ]]; then
    echo "$usage" >&2
    exit 2
fi
case "${1:-}" in
    "") mode=full ;;
    --backend-only) mode=backend ;;
    --frontend-only) mode=frontend ;;
    --help|-h) echo "$usage"; exit 0 ;;
    *) echo "$usage" >&2; exit 2 ;;
esac

if [[ $mode != backend ]]; then
    echo "==> Installing frontend dependencies..."
    (cd "${FRONTEND_DIR}" && npm ci)
    if [[ $mode == frontend ]]; then
        exit 0
    fi
fi

echo ""
echo "==> Installing backend dependencies..."
if [ ! -d "${ROOT_DIR}/.venv" ]; then
    python3 -m venv "${ROOT_DIR}/.venv"
fi
if [ ! -x "${PROJECT_PYTHON}" ]; then
    echo "Project environment is incomplete: ${PROJECT_PYTHON}. Recreate .venv and retry." >&2
    exit 1
fi
echo "    using ${PROJECT_PYTHON}"

# Install into the same environment used by desktop and standalone dev services.
"${PROJECT_PYTHON}" -m pip install --upgrade setuptools wheel
"${PROJECT_PYTHON}" -m pip install --no-build-isolation -e "${ROOT_DIR}/sdk" -e "${ROOT_DIR}/chat-storage"
"${PROJECT_PYTHON}" -m pip install -e "${BACKEND_DIR}[dev]"

echo ""
echo "==> Checking local inference runtimes..."
"${PROJECT_PYTHON}" -c 'from magi.utils.inference_runtime import validate_inference_runtime; validate_inference_runtime()'
if [[ $mode == backend ]]; then
    exit 0
fi

echo ""
echo "==> Building Rust workspace (Tauri + gateway)..."
cd "${ROOT_DIR}"
cargo build

echo ""
echo "All dependencies installed successfully."
