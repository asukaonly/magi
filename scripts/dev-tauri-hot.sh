#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}/frontend"

if (( $# )); then
  if [[ $# != 1 || $1 != --fresh ]]; then
    echo "Usage: $0 [--fresh]" >&2
    exit 2
  fi

  # Never borrow the normal center or its environment-backed credentials.
  for key in "${!MAGI_@}"; do unset "$key"; done
  unset OPENAI_API_KEY ANTHROPIC_API_KEY
  # Keep the Unix IPC socket below the runtime's 100-byte path limit.
  root="$(mktemp -d /tmp/magi-fresh.XXXXXXXXXXXX)"
  MAGI_HOME="$(cd "$root" && pwd -P)"
  export MAGI_HOME

  # Tauri merges objects but replaces arrays. Retain the real window geometry
  # while giving the WebView a private store and the desktop its own identity.
  overlay="$(node <<'JS'
const config = require('./src-tauri/tauri.conf.json');
const run = process.env.MAGI_HOME.split('.').at(-1);
const identifier = `${config.identifier}.fresh-${run}`;
console.error(`Fresh Magi desktop: ${identifier}\nService data: ${process.env.MAGI_HOME}`);
console.log(JSON.stringify({
  identifier,
  productName: `${config.productName} Fresh ${run}`,
  app: { windows: config.app.windows.map(window => ({ ...window, incognito: true })) },
}));
JS
)"
  set -- -- --config "$overlay"
fi

# Service leases and parent pipes own lifecycle; never kill unrelated listeners or workers.
exec env VITE_DEV_SERVER_HOST=127.0.0.1 VITE_DEV_SERVER_PORT=5173 npm run tauri:dev "$@"
