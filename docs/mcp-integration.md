# MCP Client Integration

Magi can connect to external [Model Context Protocol](https://modelcontextprotocol.io) servers as a client. Their tools are wrapped as Magi `Tool`s and registered into the runtime tool registry; their resources are exposed for chat attachment via the `@`-picker (when wired). The shared permission gateway requires fresh user approval for each remote call.

This document is the maintainer-facing reference.

## What lives where

- **Backend module** — `backend/src/magi/mcp/`
  - `protocol.py` — JSON-RPC types + newline-delimited frame decoder
  - `connection.py` — `MCPConnection` base, `StdioConnection`, `HttpConnection` (Streamable HTTP, MCP 2025-11-25)
  - `config.py` — pydantic models (`MCPServerConfig`, transports, runtime, `ToolOverride`)
  - `loader.py` — TOML loader for `~/.magi/config/mcp/<id>.toml` with literal references
  - `tool_adapter.py` — `build_adapter_class` wraps a remote tool into a `Tool` subclass named `mcp__<server>__<tool>`
  - `manager.py` — `MCPManager`: lifecycle, handshake (`initialize` → `initialized`), `tools/list` / `resources/list` reconciliation, change notifications, exponential-backoff reconnect watchdog
  - `lifecycle.py` — `MCPModule` registered after `runtime_tools` in the worker bootstrap
- **REST API** — `backend/src/magi/api/routers/mcp.py` — mounted at `/api/mcp` (server CRUD, start/stop, logs, resources); persists configs with the shared `tomli_w` serializer
- **Frontend** — `frontend/src/components/settings/MCPServersSection.tsx` (settings tab), `frontend/src/api/modules/mcp.ts` (typed client). Tab id: `mcpServers`. i18n keys under `settings.mcp.*`.

## Adding a server

There are two paths: the settings UI and editing TOML directly.

### Settings UI (recommended)

Settings → MCP Servers → **Add server**. Choose `stdio` (the default; runs a subprocess) or `http` (Streamable HTTP). For stdio, fill in `command` plus arguments as a JSON string array, the working directory if needed, and one `KEY=VALUE` per environment entry. Arguments keep their exact boundaries, including spaces and empty strings. Toggle **Start on launch** if the server should boot automatically. Save persists `~/.magi/config/mcp/<id>.toml` and starts the server immediately if `enabled` and `autostart` are on.

### TOML directly

Drop a file at `~/.magi/config/mcp/<server-id>.toml`. The filename stem must equal `server.id`. Minimum stdio example:

```toml
[server]
id = "everything"
name = "Everything"
autostart = true

[transport]
kind = "stdio"
command = "npx"
args = ["-y", "@modelcontextprotocol/server-everything"]
```

HTTP transport:

```toml
[server]
id = "remote"
name = "Remote MCP"

[transport]
kind = "http"
url = "https://example.com/mcp"

[transport.headers]
Authorization = "Bearer ${env:REMOTE_TOKEN}"
```

`${env:VAR}` resolves only in explicit stdio environment and HTTP header values, on a private copy at each connection attempt. Loading, editing and saving keep the original reference. A missing or empty variable stops that connection. Move existing references out of executable names, arguments, working directories and URLs before starting the server. Those targets must be literal. Descriptive fields never expand.

The settings API treats transport credentials as write-only. HTTP headers,
stdio environment values, sensitive command arguments, URL user-info, and
sensitive URL query values are returned only as `***`. Sending the unchanged
masked transport preserves stored values; non-empty input replaces them and an
explicit empty value deletes them. If the command, arguments, working directory, or HTTP origin
changes, masked credentials are rejected and must be entered again so an old
secret cannot be transferred silently to a new process or server.

MCP processes and files belong to the connected center. Server-list reads include
an opaque `revision` derived from the complete configuration, including masked
credentials. PATCH requires the editor's original `expected_revision` (428 when
missing, 409 when stale). Configuration changes and manual lifecycle operations
are serialized per server through stop, atomic TOML replacement, and restart.
Runtime status changes do not invalidate configuration revisions. The settings
list refreshes on center changes and reconnects without replacing open drafts;
after a conflict the user explicitly discards the draft and reloads.

The `[runtime]` section accepts `call_timeout_ms`, `init_timeout_ms`, and `max_restart_attempts`; defaults are 60s/15s/5.

`[tools].include` controls which discovered tools are registered and exposed to
the model:

```toml
[tools]
include = ["find_issues", "get_issue", "create_issue"]
```

When the section is absent, all discovered tools are exposed for compatibility.
Once an explicit list is saved, including an empty list, newly advertised tools
stay unavailable until the user selects them. The settings editor shows a
checklist after the server has connected and completed `tools/list` discovery.

`[tool_overrides.<remote-tool-name>]` lets you assign the host-owned risk level:

```toml
[tool_overrides.create_issue]
risk = "high"
```

Accepted risk levels are `low`, `medium`, `high` and `destructive`. Remove
the old `dangerous` key from existing TOML before loading. Unknown keys fail
validation. A low risk label alone cannot certify that a tool only reads.
For a locally reviewed tool with a trusted read contract, set
`effect = "read_only"` and a low or medium risk. Higher risk operations
always retain unknown effects. A remote hint cannot grant this contract.

Quote remote tool names that contain dots or other TOML key punctuation, for
example `[tool_overrides."search.web"]`. Settings saves quote these keys
automatically so reloading preserves the exact tool name and risk override.

## Tool naming and permission gating

The adapter publishes the full object inputSchema in both provider formats.
The registry validates arguments against that same schema before the remote call,
including nested constraints, arrays, enums and local references. Schema resolution
cannot fetch external resources. Invalid definitions are skipped independently.
Settings still shows valid disabled tools so the user can enable them.

Remote tools are exposed as `mcp__<server-id>__<remote-name>` in the registry, in a synthetic `mcp` category. MCP annotations are descriptive hints rather than authorization. The adapter translates them into the existing four-level permission vocabulary:

- `readOnlyHint: true` → `low`
- `readOnlyHint: false` and `destructiveHint: false` → `medium` (additive mutation)
- `destructiveHint: true` → `destructive`
- absent, ambiguous, or contradictory annotations → `high`

The local risk level controls classification. Every remote invocation also
requires fresh user approval bound to the registered adapter and exact arguments.
A rule, a skill preapproval, an automatic channel or permission mode cannot grant
this approval. On reconnect the new adapter requires a new decision. Unattended
runs cannot call MCP tools. Unknown effects cannot be treated as completed or
safely retried based on an unrelated local check.

## Surfacing in the `/` picker

To expose a command in the picker, explicitly add its qualified name to the
local list. The server cannot enroll its tools by advertising a read hint.

```toml
# ~/.magi/config/user_invocable_tools.toml
allow = [
  "mcp__github__create_issue",
  "mcp__everything__longRunningOperation",
]
```

The file is hot-reloaded on `mtime` change; no restart needed. A missing or unreadable file is treated as an empty whitelist (not an error). Built-in tools that are user-invocable by design (e.g. `web-search`) ship that flag in code and don't need an entry here.

Direct commands and model requests use the same approval rule.

## Client capabilities and server requests

The client negotiates [MCP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)
and advertises no optional client capabilities. A different handshake version
or malformed capabilities stops registration. On either transport a server
[ping](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/ping)
receives an empty result. Other peer requests, including roots, sampling and
elicitation, receive [JSON-RPC error -32601](https://www.jsonrpc.org/specification).
The response preserves the peer ID and carries no request arguments. IDs in
the two directions are independent. No reply is sent to a notification.
Peer replies use the shorter of the configured initialization and call timeouts.
An enclosing HTTP request still owns its deadline and cancellation.

## Transports

### stdio

Per the MCP spec, every message is a single line of UTF-8 JSON terminated by `\n`. `connection.py` enforces "no embedded newlines" on the encode side and skips blank lines on the decode side. `stderr` is captured in a 500-line ring buffer surfaced via `GET /api/mcp/servers/{id}/logs`.

### Streamable HTTP

After initialization, [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
uses the negotiated protocol header and the server-issued session ID. A listener
opens only after the initialized notification is acknowledged. HTTP 202 closes
a notification or a peer reply. A reply's acknowledgment cannot dispatch more
messages. Session expiration closes the runtime binding for normal reconnect.
A single `POST <url>` carries each request with `Accept: application/json, text/event-stream`. The server may answer with either inline JSON or an SSE stream — both are supported. `Mcp-Session-Id` returned during `initialize` is propagated on every subsequent request. A best-effort `GET <url>` SSE listener is opened for server-initiated messages; HTTP 405 is treated as "no listen channel" and the client keeps working in request/response mode.

## Reconnect behavior

Each running server has a watchdog task. When `conn.state` becomes `DISCONNECTED`, all tools registered for that server are unregistered, then the manager retries `start_server` with backoff `[1, 2, 4, 8, 30]` seconds, capped at `runtime.max_restart_attempts`. After exhaustion the runtime is dropped and an error is logged. A manual `POST /api/mcp/servers/{id}/start` resets the cycle.

## Troubleshooting

**Tools not appearing in chat.** Check `Settings → MCP Servers` for the server state. Errors surface there as a red caption; full `stderr` is at `GET /api/mcp/servers/{id}/logs`.

**Server won't connect.** stdio: confirm the `command` is on PATH and the package can run; e.g. `npx -y @modelcontextprotocol/server-everything` from a terminal. HTTP: confirm `Accept: application/json, text/event-stream` is supported by the server.

**A tool prompts every time.** Remote approval always applies to one invocation.

**Missing command.** Check the local user-invocable list and the server tool selection.

**Config not loading.** Filename stem must match `server.id`. The loader skips `index.toml`. Errors are logged with the file path.

## Smoke test

`backend/tests/mcp/test_e2e_everything.py` runs the full stack against `npx @modelcontextprotocol/server-everything`. It is auto-skipped when `npx` is unavailable. Useful when wire-format or handshake regressions are suspected.
