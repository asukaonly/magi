# Project Overview

## What Magi Is

Magi is a local-first AI agent framework that runs as a desktop application with a Rust gateway, a Python backend sidecar, and a Tauri shell.

At a high level, Magi combines:

- a backend runtime for bootstrap, agent execution, memory, tools, plugins, and scheduling
- a Rust gateway (Axum) that owns authentication, HTTP transport, static files, operational reads, config I/O, and IPC dispatch to Python; Python owns business queries
- a React frontend for onboarding, settings, chat, inspection, and operational workflows
- a Tauri desktop shell that hosts the frontend and manages connections; local mode launches the independent service, which owns the gateway and Python worker

The project is optimized for local deployment and contributor control rather than cloud-first orchestration.

## Distribution And Releases

Desktop artifacts are distributed through GitHub Releases.

The repository automation source of truth is `.github/workflows/release.yml`.
Current release expectations are:

- official desktop release targets are macOS Apple Silicon and Windows x64; standalone Mac service packages target Apple Silicon. Releases after v0.1.30 no longer build or officially validate Intel Mac packages. Existing release assets are retained; generic build tooling may still accept Intel targets for contributor builds
- macOS desktop and standalone packages require macOS 15 or later. Candidate builds use the supported `macos-15` Apple Silicon runner image; retired runner labels must be updated before a release
- maintainers run `scripts/bump-release.sh` only from an up-to-date `main` branch; the script synchronizes version metadata, pushes `main`, and gates tag creation on a successful full `ci.yml` run for the exact release commit. If a resume commit has only scoped checks, the script dispatches and waits for a full run before tagging. It retries delayed registration and temporary GitHub API errors, then tags the verified commit even if the local branch has moved
- `release.yml` independently requires the successful `Full validation` job for that exact commit before signing or uploading either platform, so a scoped green run or a manually pushed tag cannot bypass the full validation gate
- both release gates paginate the CI workflow's run list and match the branch, event and commit locally so a delayed GitHub search index cannot hide a newly registered run
- the release workflow checks that the remote tag still points to the CI-tested commit before signing and again before publication. When creating a draft for that existing tag, it passes the default branch as GitHub's `target_commitish` so later workflow changes on `main` do not require an elevated token
- the pushed tag must match the version stored in `frontend/package.json`, `frontend/src-tauri/tauri.conf.json`, `frontend/src-tauri/Cargo.toml`, and `backend/pyproject.toml`
- the full frontend, backend, API-contract, Rust gateway, and desktop-shell validation suite belongs to `ci.yml`; release jobs consume that result instead of repeating the same checks on every platform
- backend CI logs each test identity, reports the slowest tests and emits thread traces after two minutes in one test. Parallel scheduling limits queued batches to 16 tests so the first failure can finish promptly without draining hundreds of already assigned cases
- frontend contributors and CI share `npm run check:full`: application and build/test configuration type checks, lint, import boundaries, generated contracts, translation keys/interpolation, component tests, and the production build; `npm run check` runs the static checks only. These checks do not replace a packaged desktop smoke test.
- full CI builds the macOS app and Windows NSIS installer without release keys. It starts the relocated service from the app and from the silently installed Windows package, exercises pairing and authenticated requests, imports the bundled plugin SDK, and runs the packaged inference and Chroma probes. Main-branch runs retain these tested candidates for seven days
- the Windows package check starts the service through the desktop's stdin bootstrap and uses the owner's authenticated gateway to obtain a pairing grant. The macOS check also covers the standalone Unix management channel
- the release job downloads both candidates by platform from the verified run ID. A release resumed after the artifacts expire requests fresh full CI before tagging
- the desktop CI matrix pins Rust and stages the upstream ripgrep executable for each platform after verifying its digest
- release builds use the digest-verified standalone CPython archive for both the freezer virtual environment and plugin runtime. The target-specific files in `scripts/release-requirements/` pin the freezer, its hooks and Python dependencies. To refresh a platform lock, run `uv pip compile scripts/release-requirements/build.in --upgrade --python-version 3.13.18 --python-platform "$target" --no-emit-package magi --no-emit-package magi-plugin-sdk --no-header --no-annotate -o "scripts/release-requirements/$target.txt"` from the repository root and validate both packages
- standalone Mac package metadata reads the service protocol from the bundled executable and rejects an executable whose version differs from the release version
- starting with v0.1.37, release jobs upload assets to a draft. After both platform jobs succeed, the final job checks all desktop and standalone assets and verifies that both updater entries reference the tagged downloads and uploaded signatures. It then publishes that draft automatically. A failed job leaves the draft unpublished
- signing uses the protected GitHub `release` environment. The asset check and publication need only the repository token and run after the approved signing jobs
- desktop update packages are signed with the Tauri updater keypair, and release automation expects `TAURI_SIGNING_PRIVATE_KEY` plus the optional `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` secret in the `release` environment
- if installation fails after the desktop disconnects its service, recovery goes through the app bootstrap to replace runtime credentials, API clients and event streams; remote services are never stopped by a desktop update
- desktop builds after the [experience cutover](persistence-and-migrations.md#experience-cutover-at-v68) check the signed release through `memory-v68.json`. While the release is private the final job moves Tauri's generated feed to that name, downloads it again, checks both signatures and refuses publication if `latest.json` survives. Shipped clients requesting the old feed can see an update-check error. They cannot install a binary that would replace the working app before the user has reviewed the impact
- startup runs a delayed background update check. Prerelease visibility follows the release tag and updater configuration
- macOS finalization signs the embedded runtimes first. It signs the outer app with the desktop microphone entitlement, checks the signed entitlements and exercises the signed worker and service, then notarizes and staples the app before creating the DMG and signed updater archive

### CI scope and schedules

`ci.yml` uses `scripts/ci_scope.py` to select validation from the complete push
diff or the pull request merge-base diff, including deletions and both sides of
renames. The `Select validation scope` job records the selected jobs and backend
test directories in the run summary. `CI result` is the stable aggregate check:
every selected job must succeed; intentionally unselected jobs may be skipped.

- Frontend source changes run the complete frontend gate. Desktop host changes
  also run desktop platform checks and Rust security; shared Rust changes run
  gateway/desktop matrices, Rust security and backend script contract tests.
- Backend changes run backend static/API-contract checks and paired plugin
  workers. Media, MCP and speech changes select their feature/caller test groups
  plus API, bootstrap, runtime and integration checks. Shared backend code
  (including agent, memory, tools, skills and configuration) keeps the full
  backend suite. Test-only changes select the owning test directory; shared
  fixtures and missing/deleted test directories fall back to the full suite.
- SDK, shared contracts/configuration, backend dependency metadata, version, CI/scripts,
  unknown paths or an unavailable diff baseline trigger full validation.
  Frontend and Rust dependency metadata run their affected language/platform
  gates. Documentation-only changes skip expensive jobs, except runtime
  architecture documentation which has executable backend contract tests.
- Every night at 02:00 Asia/Shanghai (`0 18 * * *` UTC), all jobs run. Backend
  tests run in one process to catch order/shared-state issues, with a 90-minute
  test limit and a 105-minute job limit including setup and contract checks.
- Manual `workflow_dispatch` runs all jobs with parallel backend tests, as do
  full push/PR runs. Other backend runs use the selected test groups in parallel
  with a 45-minute test limit. Full runs include all dependency security audits.

### Dependency security

The root Cargo lockfile owns the desktop dependency graph. Tauri must be at
least 2.11.1 for the corrected local-origin check. Keep `@tauri-apps/api` on the
same major/minor release as the Rust `tauri` crate, updating the frontend
manifest and lockfile together when upgrading either side to a new minor release.
Native SQLite consumers use `rusqlite 0.41` (Rust 1.89 or newer) with bundled
`libsqlite3-sys >=0.39.0` for RUSTSEC-2026-0459. Keep the locked `rustix` at
least 1.1.6 and `h2` at least 0.4.16 for RUSTSEC-2026-0486 and
RUSTSEC-2026-0258 respectively.
The Linux GTK3 graph still requires `glib 0.18`, so the workspace overrides
that crate with the reviewed
upstream `VariantStrIter` safety backport in `vendor/glib`. Its archive and file
checksums, two-line patch and removal criteria are recorded in
[`vendor/README.md`](../vendor/README.md). CI verifies those sources and runs
the upstream iterator tests with optimization; a version-only warning about
0.18.5 does not authorize ignoring an unpatched registry copy.

The frontend gate rejects moderate-or-higher production advisories and
high-or-higher advisories across the complete build dependency graph, subject
to the exact dev-only exception below. The Rust
gate checks both vulnerabilities and `unsound` warnings. The 2026-11-18 update
moves notify-rust to 4.18.2 / tauri-winrt-notification to 0.8.1, removing the
vulnerable quick-xml 0.37 dependency, and rust_decimal to 1.43.0, removing rkyv
0.7 from the lockfile. The remaining quick-xml is the fixed 0.41.0 release.
Their former reachability exceptions are removed; those advisories now fail CI.
Only the exact Rust GLib 0.18.5 version-only finding is accepted after verifying the
patched source checksums on every run. With no unpatched reachability exceptions
remaining, there is no calendar-based waiver to renew. Changing the GLib source,
resolution, or advisory still fails the gate and requires a fresh review.

The Python audit allows only the unfixed Pillow 13.0.0
[CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) finding
while application code has no references to Pillow image arithmetic. PyInstaller
excludes both `PIL.ImageMath` and its native extension. The macOS and Windows
service bundle checks reject any copy of the extension. A published fix version,
a different affected version or any additional advisory fails this exception.
Upgrade both release locks and remove the exception when a fixed wheel ships.

The 2026-11-18 frontend review found no published fix for
[GHSA-fc5q-39xc-vjpf](https://github.com/advisories/GHSA-fc5q-39xc-vjpf).
Frontend installation now applies `scripts/patch-picomatch.mjs` to the locked
picomatch 4.0.7 parser. It rejects repeated extglobs (`+(...)` and `*(...)`)
before regex generation, including nested forms and callers disabling upstream
recursion checks. Ordinary globs, braces, negative extglobs and optional extglobs
remain supported. Repository build/test patterns do not require repeated extglobs;
new ones fail explicitly instead of silently changing matching behavior.

The patch script pins SHA-256 hashes for both the original npm parser and the
patched source, rejects unknown source, and verifies that every locked consumer
resolves to that same patched parser. `npm ci` applies it through `postinstall`;
workflows using `--ignore-scripts` must explicitly run the patch script before
using build dependencies. `npm run check` and `npm run audit:build` verify the
installed patch, and regression tests exercise both advisory patterns with a
process timeout. Skipping or modifying the patch fails validation.

The version-only npm finding is accepted only with that verified patch and the
exact development-only dependency graph (Vite 8.1.7, Vitest 4.1.12, tinyglobby
0.2.17 and fdir 6.5.0). The advisory was withdrawn. Magi still restricts
unsupported syntax in its build tools.
Any other high/critical advisory, changed version/path, production dependency,
or malformed audit response fails CI. Production auditing and import boundaries
remain unchanged. Remove the patch and version-only exception together after
upgrading to an upstream fix and verifying the regression cases.

The updater enables `rustls-tls` without its optional Windows ZIP compatibility
feature. Official Windows updates use the native NSIS installer; macOS keeps
its unconditional tar/gzip support. This removes the vulnerable ZIP extractor
from the dependency graph. Contributor Linux builds must use native update
artifacts, not the unsupported legacy AppImage tar/gzip format.

RustSec is complemented by `scripts/check-rust-github-advisories.py`, which
downloads the public crates.io [OSV data dump](https://google.github.io/osv.dev/data/)
and matches GitHub advisories against the lockfile locally. It sends no package
inventory and fails on download, parsing or unsupported-version-range errors.
Install its pinned matcher dependency with
`python -m pip install -r scripts/security-audit-requirements.txt`.
The `--database` option accepts a downloaded snapshot for reproducible reviews;
CI always downloads the current public database. Version-only GLib findings are
accepted only after proving the local backport is still connected and intact.
The GitHub matcher checks the vendored GLib version for all other advisories
as well as checking registry releases.

The frontend styles use Tailwind CSS 4 through `@tailwindcss/vite`. Theme
colors and radii live in `frontend/src/index.css`; semantic tokens use
`@theme inline` so settings, memory and trace surfaces resolve their own CSS
variables. Field stacks use flex layout and `gap` rather than child margins on
inline labels. Do not reintroduce the Tailwind 3/PostCSS integration: that
build graph pulls in the unpatched `braces` advisory GHSA-vfj7-8cjw-p6xm.

The stylesheet requires a modern WebView (Safari 16.4+, Chromium 111+ or Firefox
128+). Major styling upgrades require browser checks of the six themes,
minimum desktop width, shared controls and scoped surface colors in addition
to `npm run check:full`; component tests alone do not verify generated CSS.

Dependency updates require new desktop builds. Repository audit results do not
prove that already distributed installers or installed applications were updated.

### Candidate acceptance

Full CI records packaged service checks for macOS Apple Silicon and Windows x64.
The release workflow records signing, notarization where applicable, and asset
verification. For hands-on desktop acceptance, record the release commit, artifact
checksum, OS version, architecture, executed cases and results for each target.
An unsigned local build proves local behavior only; it does not prove signing,
notarization, installer behavior, updates or another target's runtime.

| Area | Hands-on candidate checks |
| --- | --- |
| Startup and native runtime | Launch outside the source checkout with a fresh isolated data root; bundled gateway, worker and plugin Python start without the development environment; native file selection and private resources work. |
| Configuration | Missing settings lead to onboarding; rejected connections remain editable; changing connection parameters invalidates verification; confirmed settings survive a full quit and relaunch. |
| Agent operation | Send, stream, stop, switch sessions and recover from provider/worker failure without displaying a false running or completed state. |
| Data and extensions | Import preview/selection, failure and retry; retrieve, delete and export selected data; invalid plugin configuration does not appear enabled; runtime state survives restart. |
| Desktop interaction | Core dialogs support Tab/Enter/Escape and return focus; minimum supported window and scaling keep actions visible; language, close/quit behavior and suspend/resume remain coherent. |

Existing component/contract tests supply detailed branch coverage; the record
identifies which cases were also executed through the actual packaged WebView,
gateway and worker. These manual checks complement the automated publication
gate. Repeat affected checks when code or artifacts change.

## Core Goals

- local-first deployment and data ownership
- a layered backend with explicit ownership boundaries
- a pragmatic but extensible task-agent runtime
- unified plugin loading for built-ins and external packages
- a product surface that makes the runtime operable through onboarding and settings

## Non-Goals

- Magi is not a hosted multi-tenant platform
- Magi is not a fixed end-user assistant product with one hardcoded workflow
- Magi is not built around distributed services as the default deployment model
- Magi does not treat built-in tools as the only extension path

## Product Shape

### Independent service development entry

The repository also builds the Tauri-independent `magi-server` executable from
`server/`. It replaces the former gateway-only CLI and owns both the Axum
listener and a supervised Python worker through `crates/magi-server-runtime`.
It listens on loopback, acquires an OS instance lease, binds before the worker
is ready, gates business storage access during startup, and reconnects after
bounded worker restarts. `crates/magi-platform` supplies shared OS data protection.

Independent `run` deployments use a lightweight Rust owner process around the
Rust gateway and Python worker. That owner, or the local desktop in desktop mode,
checks authenticated gateway responsiveness and replaces an unresponsive owned
process. The owner reserves the data root even during restart cooldowns. OS
instance leases live in `magi-platform`; shared probe accounting and restart
budgets live in `magi-service-contract`, without pulling service implementation
into the desktop. External Unix plugins additionally have a small Python owner
that reaps their processes independently of plugin execution.
The core Unix worker also has a native guardian in its process group. A private
gateway lifetime pipe asks it to drain and then kill the owned group on gateway
death, independently of Python threads and the GIL. The guardian executes from
the same server binary and retains no inherited runtime leases or listeners.
It ignores the worker group's initial SIGTERM from before exec, so gateway death
during a normal drain still has an independent, bounded SIGKILL owner.
Unix startup performs one complete private-data audit under the Python worker
lease. Rust checks the root, lifecycle directories and its small authentication
store before binding; business database routes and background notification reads
remain gated until Python finishes
the audit and initializes storage. Runtime path construction reuses only that
live audited lease and still validates named directory boundaries. Windows retains
one native ACL audit plus Python boundary validation. Its worker observes the
owner pipe without a pending read so native libraries can initialize while the
desktop is connected. Listener startup uses the
configured startup budget plus any predecessor drain, independently of model setup.
The standalone owner publishes its gateway phase, failure and retry deadline in
an atomic private diagnostic snapshot. The snapshot is accepted only while the
matching owner lease generation is held; a new owner invalidates old reports.
`status` reports gateway recovery separately from Python supervision, including
cooldowns and deliberately disabled automatic recovery when management is offline.

The Python worker publishes management readiness after foundational storage and
configuration initialize, before optional plugin/Agent startup. Missing core
model configuration leaves management, raw memory storage and source collection
available; model-dependent capabilities wait on the same lifecycle owner and
resume after configuration is saved. `/api/server/info` and operator `status`
use protocol version 3 and `service_ready` for this management boundary. Query
`/api/ready` for actual Agent readiness and per-capability reasons. A client and
server must use the same protocol version; there is no legacy response alias.


For source development, run `./scripts/install-deps.sh` (Windows:
`./scripts/install-deps.ps1`) first. The installer creates the root `.venv` when
missing and installs the SDK plus `backend[dev]` into that exact environment.
It verifies both native inference stacks before reporting success and fails visibly
on any install error. A shell's active Conda or global Python is not used as a
substitute for the service environment. Download model weights separately.
Restart existing services after updating dependencies.

Every packaged service includes the ONNX Runtime/tokenizer stack for local
embedding and reranking, and the shared sherpa-onnx stack for ASR/TTS. These are
standard backend dependencies; model weights are downloaded separately.
The sidecar builder rejects missing or unloadable inference APIs before building
and checks them again by running the frozen worker before staging the bundle.
The internal `--check-inference-runtime` check exits without starting a service,
opening user storage, or downloading models. Model inference and device playback
still require their own acceptance checks.

For a source checkout with its Python environment installed:

```sh
./scripts/dev-server.sh
```

The script opens the English console by default. It forwards service subcommands
to the same development config: use `run`, `status`, `configure`, `connect`,
`logs`, `config`, or lifecycle commands without repeating the config path.
Packaged users start with a single `magi-server` command; a new deployment asks
for service settings, terminal/desktop setup, Magi language, models and persona.
The CLI interface stays English while persona content follows the chosen language.
An existing configured service is reused without creating new pairing grants.
See [the operator guide](../server/README.md) for explicit automation commands.

This macOS/Linux development shortcut selects
`~/.config/magi-server/dev.json`, with
`~/.magi-center-dev` as its default data root. It builds the debug server and
uses the repository's `.venv` and Python source without starting the desktop.
Use `./scripts/dev-server.sh run` after setup for a foreground run.
Read-only commands never initialize data or require the Python environment.
Stop a foreground run with Control-C and restart after code changes. `--config` selects another
absolute config path; `--data-dir` and `--port` apply only when creating a new
config. Existing settings are never rewritten by the shortcut.

The equivalent explicit initialization and startup commands are:

```text
cargo build -p magi-server
magi-server init --config <new-json-file> --data-dir <absolute-private-directory> --development-root <absolute-repository>
magi-server run --config <json-file>
```

The build output is `target/debug/magi-server` (with `.exe` on Windows); use that
path when it is not installed on PATH. Configuration paths are absolute and the
runtime root is explicit. Python and plugin Python executable locations are part
of the configuration, not inferred from the launching terminal.

The private `--bootstrap-stdin` owner protocol accepts a session credential over
an inherited input pipe and stops when that owner closes the pipe. It is for a
desktop host or benchmark launcher, not a remote pairing mechanism.

On macOS and Unix hosts, the same OS account can run `magi-server status`,
`pair`, `clients`, or `revoke`, each with `--config <json-file>`; revocation also
requires `--client-id <id>`. These commands use the private `runtime/manage.sock`
channel to the running instance. `pair` outputs a single-use, 30-minute
pairing token; transfer it through a trusted channel. HTTP pairing exchanges
it for one device credential, and session renewal exchanges that credential
for a fifteen-minute access token. All three use `x-magi-session-token` only
at their specific purpose boundary. Credentials and tokens never appear in URLs.
Each paired device has full access to the single owner's center and can be
individually revoked. Revocation invalidates its sessions and resource tickets.

The private same-account management channel can also issue a fifteen-minute
operator session for console setup. This credential stays in the CLI process,
uses the existing authenticated product API, and creates neither a paired device
nor a persistent credential. At most eight operator sessions coexist; issuing one
never evicts the process-lifetime guardian credential. Network clients cannot
request an operator session.

The center keeps a durable identity and hashed device credentials in its own
`service/server.db`; business data remains in existing domain stores. Only
liveness and bundled avatars are public. HTTPS must terminate at a trusted
same-machine proxy before remote access; loopback does not bypass Magi auth.
`/api/events` provides SSE using an access-token header and optional
`Last-Event-ID`. Envelopes include center identity, stream epoch, sequence,
event id, type and domain payload. Replay is bounded to 256 events and 8 MiB;
frames are capped at 64 KiB and oversized hints request a fresh snapshot.
On product streams, a burst containing a chat message upsert, reply or memory
feedback triggers one SSE comment after 16 ms of inactivity. This separate
write releases a final chunk buffered by WebKit. Comments carry no event id,
do not enter replay history and are never scheduled by individual tokens.
Slow subscribers are disconnected with `resync_required`, and device revocation
or session expiry terminates subscriptions. A process restart or runtime reset
changes the stream epoch; clients must reload authoritative state. Replay is
within the running gateway's retained window, not a durable event-delivery SLA.

The center polls persisted runtime notifications once for all clients using
bounded blocking reads. The gateway projects declared product events and routes
raw execution details into a separate optional diagnostic stream. The streams
have independent cursors and reset together; see [Client–Server Contract](./client-server-contract.md). Successful product HTTP mutations also emit resource
invalidation hints. These hints do not provide an atomic outbox across domain
stores: client reconnection and periodic snapshot reconciliation are still
required to cover a commit followed by a process failure before notification.
The desktop consumes the stream with bounded parsing, resumable IDs, epoch/gap
reconciliation hints and reconnect backoff. Domain-wide snapshot reconciliation
and standalone distribution are tracked separately from transport delivery.

The independent service owns full-clear jobs: `DELETE /api/memory/clear` with
`X-Magi-Full-Clear-Transaction` accepts an idempotent operation and returns 202.
`GET /api/server/maintenance` reports its phase, result and durable data epoch.
The service drains native database users, stops normal Python execution, runs
restricted recovery, clears server logs and restarts normal runtime. Its job
continues when the requesting device disconnects. Startup resumes a pending
marker, and a completed operation ID never starts another clear. Each client tracks its own cache/log cleanup separately; a local cleanup failure
does not rerun center deletion or stop the center.

Memory restore uses the same service maintenance boundary. The native
`POST /api/memory/portability/restores/{candidate_id}/confirm` admits the inspected
candidate UUID once. The service closes content request admission, drains current
requests, rejects an active portability job, and publishes a durable marker before
stopping the normal worker. A restricted worker recovers any journal and executes
only its bound restore; a second restricted startup verifies the journal and receipt
before normal access resumes. Device disconnects do not cancel admitted work.
`GET /api/server/maintenance/{operation_id}` reads an exact receipt without replaying
an action. Retrying a historical action reports current epochs, never an obsolete
cache generation. Recovery failures remain blocked and can retry the same identity.

Maintenance metadata separates `data_epoch` (any memory replacement or full clear)
from `content_epoch` (full clear only). Memory restore invalidates memory reads and
resource tickets while preserving mounted drafts and center-scoped conversation
caches. A full clear retires those caches and device diagnostic logs. A device that
missed a clear followed by a restore still sees the changed content epoch.

The desktop native connection component stores versioned profile metadata in
its app configuration `connections/` directory. The OS credential store holds
paired device credentials. The native `connections/credentials.json` file records
their references with current-user permissions (Unix directory `0700` and file
`0600`, or a current-user ACL on Windows).
Windows protection accepts the current user's SID or the process token's exact
default-owner SID, then normalizes ownership to the user before applying the
private ACL. This includes paths created by an elevated process without accepting
an arbitrary foreign owner.
The desktop excludes credentials and their references from frontend profile
responses, logs and center exports. It migrates existing plaintext credentials
on read and retains the original file if migration fails. A missing credential
requires pairing again. Native pairing and renewal accept normalized HTTPS origins or same-machine HTTP at
`127.0.0.1` (`localhost` is pinned to that literal address), reject redirects and
validate center/device identity and protocol version before returning an access
session. Native loopback requests bypass proxies and retain ordinary pairing and
session authentication. The credential file supports Unix and Windows hosts. First startup
offers local or remote connection; the sidebar opens saved connection management.
The title bar identifies the active center. Switching selects one profile and
reloads the interface; unsent content must be saved first. The native
host now launches the shared service executable for a selected local profile; a
remote profile renews its paired credential and launches no local business services.

Magi has a desktop client and a Tauri-independent service:

- Local desktop: Tauri + React, owning a `magi-server` child through a private stdin lifetime pipe.
- Paired desktop: Tauri + React, connected to an independently managed center over HTTPS, or loopback HTTP on the same machine, without owning its processes.
- Service: Rust Axum gateway + supervised Python IPC worker, identical in both deployments.

On Unix, the desktop launched by `./scripts/dev-tauri-hot.sh` or `tauri dev`
belongs to that development launcher. If the launcher exits, the desktop closes
through its normal service-disconnect path instead of remaining alive with a
missing Vite page. This guard applies only to development builds that load the
dev URL; packaged applications retain their ordinary tray and quit behavior.
Restart the whole development command when repairing a failed session. A second
desktop launch otherwise activates the existing single instance and exits.
The launcher does not scan for or kill old processes. After acquiring the local
data-root owner lease, the desktop waits within the owner shutdown budget for a
previous gateway to release its service lease before spawning a replacement.
This covers a development restart that overlaps the previous service's drain.
An active owner still excludes another launch; a cancelled or timed-out handoff
leaves the previous service untouched and reports the startup failure.

For a **first-run desktop smoke test**, stop any existing Vite development
session on port 5173. From the repository
root on macOS, run `./scripts/dev-tauri-hot.sh --fresh`. Each invocation creates
a new private temporary `MAGI_HOME`, uses a unique Tauri identifier for desktop
connections, credentials and logs, and opens a nonpersistent WebView. It clears
inherited `MAGI_*`, `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` overrides in the
child process. A changed `MAGI_HOME` alone would preserve the active desktop
connection and could skip the welcome and location screens.

Check that the welcome screen appears and select **This computer** to test
onboarding against the new local center. Pairing a remote center or authorizing
a real source still accesses that service or source. Use test credentials.
The launcher prints the service directory and desktop identifier for inspection.
Data can remain after exit, including macOS Keychain entries scoped to the new
paths, application state under `~/Library/Application Support/<identifier>/`
and logs under `~/Library/Logs/<identifier>/`. Use a fresh invocation for another
test or omit `--fresh` to return to the normal desktop and center.

Development desktop logs retain Magi and WebView debug output while limiting
`reqwest`, `hyper`, and `hyper_util` to warnings and errors. The same filter applies
to terminal output and `desktop.log`, so routine service probes do not flood either.
Restart the whole development command after changing the native logging policy.

The development script uses the service-owned log layout; it no longer creates
`backend-dev-hot.log`. Python stdout/stderr goes to `<MAGI_HOME>/logs/backend.log`,
while application logging also writes `<MAGI_HOME>/logs/magi.log`. The default
`MAGI_HOME` is `~/.magi`. Desktop logs and local-service supervisor diagnostics live
in the OS app log directory as `desktop.log` and `service.log`; on macOS this is
`~/Library/Logs/com.magi.desktop/`. See [Desktop Startup Diagnostics](product-configuration/desktop-settings.md#desktop-startup-diagnostics)
for log ownership and rotation.

Rust workspace packages have distinct compilation and process boundaries:

- `frontend/src-tauri` builds `magi-desktop`; `server` builds `magi-server`.
- `magi-service-contract` owns service configuration, the private launch handshake,
  and the server protocol version. It depends only on serialization libraries.
- `magi-platform` owns native filesystem protection, with no service workflows.
- `magi-delivery` owns private producer outboxes for durable background facts; it never opens center databases.
- `magi-server-runtime` composes the gateway and supervises Python; center clear
  and restore lifecycle state belongs here, including durable clear markers.
- `magi-gateway` owns HTTP/SSE, authentication, native SQLite access and Python IPC.

The desktop depends on the shared contract, platform and producer-delivery crates, never the service
runtime, gateway or database libraries. The server entry uses the runtime and
shared crates; its direct gateway dependency is test-only. Libraries do not create
additional processes. `scripts/check-rust-boundaries.py` checks declared workspace
dependencies, including optional, target-specific, build and test dependencies,
in CI. Service packages must remain independent of Tauri.

Without an active connection profile, desktop bootstrap shows the onboarding
welcome and runtime-location choice before starting any local service. Selecting
this computer activates local startup; selecting an existing center reveals its
pairing flow. Once connected, persisted center onboarding status determines
whether to enter the application or continue model setup, without another welcome.

`prepare-service-bundle.mjs` stages the shared executable, Python worker, SDK and
plugin Python under `build/service/`. The macOS bundler copies this directory into the app through `bundle.macOS.files`
so PyInstaller library symlinks and adjacent Metal shaders retain their layout. Other desktop
targets stage it at `frontend/src-tauri/server-dist/`. Packaged startup uses the bundled service.
`MAGI_BUILD_TARGET` selects an explicit release target. Development builds compile
the same `magi-server` executable before opening Tauri. No development or installer
helper may kill processes by executable name or arbitrary listening port.

The Rust gateway serves HTTP on a single port. The independent server also exposes authenticated SSE at `/api/events`. It collects native process metrics and handles identity-validated streaming chat attachment downloads, and config file I/O natively in Rust. Chat creation, title, workspace, label and transcript operations belong to Python. Governed message, session, and history deletion is forwarded to Python because it also owns memory, trace, file, delivery, and runtime cleanup. Chat attachment uploads are size-bounded and streamed into temporary staging by the gateway; IPC passes the staging reference, and Python streams the body into its in-memory API so it can own the final managed-file mutation, parsing, and message ownership without repeated whole-body copies. Other requests that require the Python runtime (message send, LLM calls, agent execution) use the same IPC channel, with Unix Domain Sockets on Unix-like systems and loopback TCP on Windows. The Python process runs no public HTTP server; FastAPI is used only as an in-memory ASGI app for IPC request dispatch.

The gateway-to-Python channel has its own random per-launch credential, separate
from the WebView session credential. The Python worker accepts no business
request until the gateway authenticates in the first IPC frame, allows only one
authenticated connection, and removes the launch credential from its process
environment before runtime and plugins start. This rule is identical for Unix
sockets and Windows loopback TCP; the credential remains memory-only and is
never exposed to the WebView, plugins, files, URLs, or logs.

The service protects its own data root before opening logs and stores. Existing
files in that root are repaired so other OS accounts cannot read or change them.
Links, foreign-owned entries and aliases outside the tree stop startup. Remote
desktop startup touches only its own app configuration and log directories; it
does not initialize, repair or collect from the local business data root.

For local mode the desktop generates a strong owner session credential, sends
it to its service over stdin and returns it to the Magi WebView. The credential stays in process memory: it
is not passed to Python or plugins, written to disk, logged, or placed in a URL.
The liveness endpoint and bundled persona avatars are the only public reads.
Every other native or proxied request requires the session credential, and
browser-originated requests are accepted only from the known Magi development
or packaged WebView origins.

DOM-managed image requests cannot attach the session header. Chat attachments,
timeline assets, and user-uploaded avatars therefore use short-lived,
memory-only resource tickets issued from typed resource identities. A ticket
is bound to one exact resource and may be reused briefly for image loading,
HEAD, or range reads. The gateway revalidates the issuing device and forwards
its authenticated identity, stripping the ticket and caller-supplied identity.
The content endpoint still checks ownership, deletion and file identity against
current permissions. The frontend requests tickets
only when an image approaches the viewport and transparently renews an expired
ticket. Bundled avatars remain public because they contain no user data.

Future browser extensions or external collectors must use a separately paired,
revocable ingestion capability with a narrow route scope. They must never
receive or reuse the desktop WebView session credential. This keeps external
ingestion extensible without turning the complete desktop API into a local
public service.

On confirmed desktop quit, the Tauri shell hides the main window first and then closes its owned service pipe and waits for service shutdown before exiting. Remote centers remain running. Windows helper processes used for sidecar startup and shutdown must be launched without visible console windows so quit feels like a native desktop close rather than a terminal-driven teardown.

External links are opened only after the desktop host validates their protocol. Web and email links are allowed on every platform; macOS and Windows additionally allow only their own system-settings protocol. Empty, malformed, credential-bearing, control-character, and all other protocol forms are rejected. Windows sends approved links directly to the native system handler and must never route them through a command interpreter.

### Client state ownership

Authenticated HTTP calls capture the active connection synchronously, before
credential renewal. A connection switch aborts old calls and rejects late
responses even for A → B → A. Requests reject foreign origins and redirects;
short-lived access sessions renew once for concurrent callers, with no automatic
mutation replay. Profile JSON and browser storage never hold device credentials.

Browser content caches use center identity and the durable content epoch. Chat
retry receipts, active session, read cursors, onboarding drafts, MRU entries,
continuation selections, notification dedupe and portability tracking remain
isolated. Reconnecting after a clear deletes obsolete epoch caches before the
app renders. Unscoped content caches are discarded rather than assigned to an
unknown center. Language, theme and device notification preferences are separate.

### Process data directory

For a local profile, the service, Python worker and plugin SDK resolve the same
process-wide `MAGI_HOME` directory. The desktop itself stores profiles and logs
in OS app directories. The default is `~/.magi`. An override must be
a dedicated absolute directory, set before launch; it cannot be empty, a filesystem
root, the OS home itself, or contain parent traversal. Changing it requires a full
exit and relaunch. It does not change the operating-system home or discover data
from another profile. Existing explicit configuration paths remain explicit.

Runtime sockets/readiness files, diagnostics, avatars, plugin installs, child
process tracking, managed workspace and default stores follow this root. The
frontend consumes host-provided paths instead of inventing a user-home layout.
Fresh example configuration leaves managed paths to the host defaults. Desktop
candidate verification uses a new empty root and a distinct application identifier
so both app data and WebView preferences are isolated from a regular installation.

Desktop connection/cache reset is device-owned: `connections/reset.rs` persists
an interrupted-cleanup marker, resets native profiles/credentials/attestations,
and retires delivery producers. `ClientResetBoundary` checks this marker before
mounting the application, isolates in-progress cleanup and clears center-scoped
WebView content before acknowledging completion. This flow never deletes the
service data root or calls server-side destructive maintenance routes.

The gateway compiles its provider template and preset embedding-model catalog
from the same versioned YAML sources bundled with Python. Native reads never
resolve these immutable catalogs through a build-machine repository path.

### Gateway-visible API contract

The frontend talks to the Rust gateway, not directly to the Python FastAPI app. The gateway-visible contract is therefore the union of Rust-native routes, Rust static mounts, and Python routes that are reached through the IPC proxy fallback.

L0 inspection is Python-proxied even though its checkpoint tables are SQLite:
the current in-memory attention frame, lifecycle status and TTL expiry, source-forgetting
rules, and chat-owned context snapshot must be composed by one runtime owner.
The gateway must not serve L0 sessions, workbenches, or aggregate memory
statistics from a separate checkpoint-only view.

L2 assertion and relationship lists, snapshot lists, and individual ToM snapshots
are also Python-proxied. Their product responses require governed visibility,
complete fact descriptions, canonical entity names, and snapshot revision and
generation checks from the memory read model. A Rust-native `SELECT *` handler would
bypass that contract even when the Python API and frontend independently pass
their tests. Gateway integration tests must prove these paths reach the worker
with their query parameters and preserve its response fields.

The machine-readable route ownership manifest lives at `contracts/api/gateway_routes.json`. It records Rust-native route method/path ownership, static mounts, Python proxy prefixes, native routes that still have Python parity implementations, and the public/private resource exceptions to the default authenticated access policy. `scripts/check-api-contract.py` validates the manifest against the Rust Axum router and the Python FastAPI route table, and is part of CI/release validation.

### Frontend state and type boundaries

Production TypeScript under `frontend/src/` uses strict compilation and type-aware
ESLint. Explicit `any`, unsafe assignments/member access/calls/arguments/returns,
floating or misused promises, and incomplete hook dependencies fail validation.
`@ts-ignore` and `@ts-nocheck` are prohibited; a necessary `@ts-expect-error`
must describe the constraint and remains checked by TypeScript.

The policy has explicit coverage boundaries:

- `src/**/__tests__/` and `src/test/` retain incremental typing cleanup and do not
  have the production type-aware lint override. They still compile and run tests.
- `src/api/generated/` is excluded from lint. Generated TypeScript participates
  in compilation, and generation/export drift checks protect the source contracts.
- Build/test configuration has a separate strict TypeScript project. It and
  tooling scripts do not inherit the production type-aware lint override.

External and persisted data enter as `unknown` and must be validated at the owning
API, event, or storage boundary before reaching editable models or stores. Type
assertions, including `as unknown as`, do not validate data. The current lint rules
do not automatically prohibit every double assertion, so this review requirement
is additional to passing lint. Removing explicit `any` does not prove that all
runtime boundaries have been validated.

`npm run check` runs static validation; `npm run check:full` adds component tests
and the production build. CI uses the same full command, and separately verifies
the Python contract export. These gates supplement desktop runtime verification.

The frontend's scoped accessibility lint covers shared primitives, configuration,
onboarding, plugin, memory-data and memory-layer expansion controls. Expansion
buttons expose translated names and their content state, support Enter/Space,
and respect disabled layers. The lint checks ARIA attributes, labels,
images and tab order with `eslint-plugin-jsx-a11y-x`, which supports the current
ESLint major. Native inputs with real HTML labels are tested through rendered
controls instead of duplicated ARIA labels just to satisfy static inference.
Keyboard regressions cover selection, disabled choices, Enter/Escape and focus
return from nested dialogs. These checks complement actual desktop WebView smoke
validation. Translation checking permits locale-specific plural forms while
requiring matching semantic keys and interpolation arguments.

Python-proxied routes also have a dedicated schema export path: `scripts/export-python-openapi.py`. That script builds the in-memory FastAPI app and exports its OpenAPI document for IPC-dispatched Python routes only. Rust-native routes still belong in the gateway manifest and Rust contract tests.

Failed, blocked and cancelled final assistant outcomes use the localized runtime
status card instead of an ordinary answer bubble. The projection uses durable
run state or the live trace summary, never error-text matching, and the same turn
does not retain an additional running placeholder or trigger reply suggestions.

Desktop event streams retry temporary connection failures in the background without
showing a global warning or replacing the current page. Every successful connection,
including automatic recovery, refreshes chat and center snapshots. Confirmed access
rejections after session renewal retain a reconnect prompt; bootstrap owns the
subsequent authorization and connection repair flow. Each subscription/request
lifetime discards stale completions. Background history
reconciliation retries transport failures without inventing a terminal task outcome.
Settings capture their initial loaders per mount and restart them when an effect
lifetime restarts, including development StrictMode replay. Preview changes do not
restart initialization or replace an edited draft.
Timeline snapshots and pending actions belong to their date, scale, query and
language. Only the latest request in the current mounted scope may update data,
errors or pending state; an older snapshot is never labeled as a different period.
Memory list loaders own request admission at the state write boundary. Batch L2
refreshes use the same per-resource loaders as filtered reads, so neither path can
overwrite a newer query. Superseded reads are distinct from failed reads, and
changing or clearing a selected session invalidates its pending workbench read.
Workbench refresh continuations also belong to the selected session; returning
to a previous scope does not reactivate callbacks from its earlier visit.
Private image grants and retry callbacks are owned by the current resource and
mount lifetime. A superseded grant can neither replace a newer URL nor report an
access failure for a different image.
Local model download polling is serialized and starts after request acceptance;
list, download, and deletion failures remain visible in model settings.

### Generated frontend contracts

Configuration, onboarding, and tool configuration response contracts are exported by
`python scripts/export-frontend-contracts.py` to `contracts/api/frontend-config.json`,
with fixtures serialized from the production Pydantic models. The exporter checks
that the corresponding response models remain reachable through the public router.
After changing these models, run the exporter and `npm run contracts:generate` in
`frontend/`. CI checks both the Python export and generated frontend output for drift.
The frontend validates responses with precompiled validators before mapping generated
wire types to editable UI models. Invalid or incomplete successful responses raise
a contract error; they must not become empty/default configuration. The validators
do not evaluate code or compile schemas inside the desktop WebView. Python model
validators remain authoritative for cross-field business rules.

The same export/generation commands cover installed plugin packages, translated
field specifications, registry fingerprints, installation plans, install candidates/jobs, and settings
actions in `contracts/api/frontend-plugins.json`. These endpoints return direct
payloads; the client does not accept the removed success-envelope format. Dynamic
resource widgets validate their supported collection/permission shapes before
rendering. A completed install without its package result is a contract failure,
not proof of installation or runtime activation.

Chat display messages, session summaries, background tasks, and code-agent run
messages are exported from their production Python serializers to
`contracts/api/frontend-events.json`. Notification fixtures are built by the
production notification builders. Desktop projections validate these boundaries
before updating stores; invalid or mismatched chat data requests history
reconciliation instead of inserting partial messages. Task statuses are derived
from the runtime enum, including `suspended_waiting_user`, which remains active
and cancellable. Streaming consumes structured events and their final boundary.
Code-agent terminal results use the same generated execution contract for live
events and persisted-result reads. Result identities must match the delegation;
invalid summaries never enter the store. Persisted discard timestamps are checked
as artifact metadata, and malformed result/event reads remain hydration failures.

History import jobs and source previews, memory backup/restore/export operations,
and memory/chat deletion acknowledgements use `contracts/api/frontend-lifecycle.json`.
The exporter verifies their public Python response models and emits production-model
fixtures. Clients validate resource identity and confirmed success before removing
UI data. A completed backup/export requires its output artifact; incomplete clear
results remain errors. Import/candidate deletion requires HTTP 204. Discovery errors
keep new portability operations disabled and retry visibly until active/latest task
state is known. Chat deletion remains Python-owned through the gateway proxy.

Rust session-list and notification serialization samples live in
`contracts/api/frontend-native-sessions.json` and
`contracts/api/frontend-native-notification.json`. Gateway tests compare actual
serialized responses with these samples; frontend tests consume the same files.
Regenerate intentional changes with
`UPDATE_FRONTEND_NATIVE_CONTRACTS=1 cargo test -p magi-gateway native_` and review
the resulting diff. Missing or unreadable chat storage returns an unavailable
response, while a successful query with no sessions returns an empty list.
Python history reads also propagate unavailable state instead of empty history.

When adding or moving a product API route, update the route implementation, the manifest, and the relevant contract tests in the same task. FastAPI OpenAPI is useful for Python-proxied routes only; it is not sufficient as the complete desktop API contract because Rust-native routes are registered outside Python.

The Rust gateway's direct SQLite write surface is tracked separately in `contracts/sqlite/gateway_writes.json`. `scripts/check-sqlite-ownership.py` scans production Rust gateway SQL and fails when a write or gateway-created index is not declared in that ownership contract.

## Backend Shape

The backend uses a thin composition root plus layer-owned runtime modules.

- `bootstrap/`
  The outer composition root. It assembles lifecycle modules, owns bootstrap context slices, and exports initialized runtime services.

- `core/`
  Application infrastructure such as logging, dependency injection, runtime paths, database initialization, and maintenance dependencies.

- `agent/`
  The unified task-agent runtime, child-run execution, and task-specific flows.

- `api/`
  Product-facing services and routers dispatched via IPC from the Rust gateway.

The backend is described in more detail in [Layered Agent Architecture](./layered-agent-architecture.md) and [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md).

## Current Runtime Highlights

### Task-agent runtime

The core runtime is centered on:

- `ChatTaskAgent`
  The chat-domain driver for typed ingress, prompt assembly, session-run state,
  and durable outcome projection

- `AgentRunHandler` and `FunctionCallingOrchestrator`
  The single model-facing execution path for ordinary chat, background, skill,
  and child runs

- `CapabilityResolver`, `CompletionGate`, and `AgentRunJournal`
  Runtime-owned capability, evidence, completion, and durable lifecycle policy

- `ChildRunCoordinator`
  Bounded child-run lifecycle, presets, budgets, cancellation, and results

Background-task completion is recoverable across startup ordering: every
terminal attempt leaves a pending completion snapshot before listeners run, and
the outreach layer drains those snapshots after channels are ready. A task that
finishes while the app is still starting therefore still converges on the same
chat result and proactive-delivery identity. If delivery fails while the app
keeps running, the periodic outreach pass retries a bounded set of pending
snapshots using the already saved wording; a handled attempt is not sent again.

### Client chat read snapshots

Chat history and session lists use bounded, revision-checked pages (50 rows per
client request, at most 200 per API page). Page positions are stable within a
resource revision and are bound to the user, session and optional turn scope.
An obsolete position returns a conflict so the client rebuilds its loaded
window. Sending recovery reads the exact turn, including its user acceptance
anchor, independently of the recent-history page. A conditional unchanged read
returns metadata without repeating message payloads; active turns still receive
fresh runtime presentation state.

The desktop WebView retains loaded pages in memory and persists only the latest
page of up to eight recently read conversations plus the latest session-list
page. This read cache is bounded to 1 MiB (conservatively measured as UTF-16),
expires after seven days, and is scoped to server identity, content epoch and
user. Persisted data is schema-validated before use. Reloading a cached
snapshot cannot enable cancellation or handoff. Paging an active root
refreshes the loaded window to check its live controls even at an unchanged
history revision. Cache contents may include
chat text and attachment metadata, but never attachment files, credentials or
model settings. The server remains authoritative; this is not an offline write
queue or a full transcript replica.

Restored snapshots display immediately after connection identity is established,
then revalidate. Failed reads retain the last snapshot and show its stale state.
A changed revision rebuilds all previously loaded pages atomically, preventing
old page fragments from retaining deleted rows. Explicit deletion, memory clear
and center switching invalidate pending owners before old responses can commit.
The live application still requires authentication and current-epoch discovery.
After a classified network-unavailable startup failure, a previously connected
profile may explicitly open a separate read-only offline view. A private native
attestation binds the profile, server, remote client/address (or local data root),
both epochs and last successful verification time; it contains no credentials.
Unknown profiles, rejected authorization, invalid TLS, identity/protocol errors,
and known maintenance or incomplete device cleanup never authorize this view.
The offline reader does not mount the live application, subscribe to events,
request missing pages or load attachment resources. Remote mode never starts a
local service as a fallback.

Offline content is an earlier snapshot: an unreachable device cannot learn
about subsequent deletion or authorization revocation until it reconnects. The
view states this explicitly. It offers manual reconnect and another attempt
30 seconds after the previous attempt finishes. Successful reconnect verifies
identity, authorization, both epochs and maintenance, erases obsolete content,
then restores live actions. Known maintenance revokes offline eligibility before
admitting a destructive request; only a completed bootstrap can attest it again.

Ordinary text drafts are separate device-owned state, isolated by center,
content epoch and conversation. They are bounded to 50 conversations / 100 KiB
for 30 days, and remain text drafts after reconnect rather than queued sends.
Version comparisons prevent late send acknowledgments from erasing newer text.
Storage failures retain bounded unsaved text in process memory and expose its
unsaved state; deleting a conversation or clearing memory also clears drafts.
Attachments, pending question answers, recall feedback and other send metadata
are not persisted as text drafts.

### Conversation lifecycle

Deleting a message, clearing a conversation, deleting a session, or clearing
all memory is a governed operation across chat, memory, evidence, active work,
delivery state, traces, and private files. Related foreground and background
work is stopped first, and matching new background work or retries remain
blocked until memory and the visible chat surface finish cleanup. Deleting one
edited or replaced message covers its complete logical message chain without
blocking unrelated sibling work. The transcript becomes inaccessible before
slower file cleanup runs, and startup recovery finishes any interrupted cleanup
without bringing deleted content back.

Managed attachments are removed only when no surviving visible message owns
them. Code-task logs, diffs, temporary worktrees, and private branches follow
the same ownership rule and are removed with the conversation that owns them.
Edits already applied to the user's main project remain in place; deleting a
conversation never rolls those edits back.

### Unified plugin runtime

A Source is a data-collection contribution that supplies ongoing data to the
host. Memory retains accepted source events in L1. Timeline reads those events
for the period selected in the UI. `source_id` identifies the contribution,
`source_type` describes its semantic data category, and `connection_id`
identifies the account, folder, or independently configured instance.

Plugin packages declare five contribution types through one package model:

- tools
- sources
- channels
- skills
- hooks

Discovery, enablement, trust, install consent, and settings metadata are owned by
the plugin runtime. Tools, sources, channels, and hooks register through the
shared plugin lifecycle. Skill loading remains separate and is not currently
driven by plugin registration.

### Scheduler runtime

`SchedulerService` is the local persistent scheduler for business-facing runtime work such as:

- source sync
- agent task dispatch
- layer-owned memory maintenance, consolidation, and summary generation
- runtime operational cleanup and background-task history retention

It now owns data-retention work that needs persistence, visibility, and
execution history. `MaintenanceDaemon` is reserved for lightweight
process-local checks such as health checks and log-size warnings.

### Lifecycle-based memory model

Magi uses a lifecycle-based memory model instead of the older feature-stacked framing:

- `L0`
  Bounded short-term attention for what still matters in the next
  conversational turn

- `L1`
  Normalized long-term event memory

- `L2`
  Structured cognition derived from retained events

- `L3`
  Reflection summaries and durable insights

- `L4`
  Procedural memory and reusable execution heuristics

`L0` is a disposable, rebuildable projection rather than memory truth. Chat
owns the visible transcript and a separate canonical Model Context Log/Surface;
runtime owns live runs, tools, interruptions, and recovery; `L1` and above own
durable evidence and understanding. Named chat summaries are boundary caches,
not the normal prompt frontier. Only an accepted complete chat turn may enter
shared post-turn understanding. That bounded analysis can produce an L0
attention delta together with separately validated personality and durable-
memory candidates, avoiding duplicate model calls without merging their storage
authority.

By default, L0 understanding runs after three newly accepted turns, after 30
seconds of conversational idle time, or no later than 90 seconds after the
first pending accepted turn. The update is asynchronous and affects subsequent
turns only; it never delays or changes the accepted answer that triggered it.
Its pending analysis queue is process-local: normal shutdown gives it a
five-second best-effort flush, while a crash or force termination may lose
pending analysis and uncheckpointed attention. Restart restores checkpointed
attention only; the chat-owned Context Surface, not L0 or the visible transcript,
preserves model-visible conversation state.

This separates short-term attention and live runtime state from durable user
memory while keeping retrieval and future behavior adaptation connected to
governed source evidence.

Execution observability is now a separate concern from durable memory:

- `L1` keeps canonical memory facts that may participate in recall, cognition, and reflection; execution-scoped outcomes stay out of `L1`
- runtime trace spans, tool calls, LLM call metrics, and turn-level execution summaries live in the dedicated runtime trace store

### Persona runtime model

Magi treats persona as a structured runtime behavior model rather than a permanent style filter.

The Personality Layer owns persona definitions, relationship depth, dynamic persona state, and per-turn persona planning. For each user-facing model call, it should produce a `PersonaTurnPlan` that selects the current register, quiet-hour clamps, active signature triggers, relationship-layer modifiers, and dynamic-state modulations. The Context Layer then renders that plan alongside memory, profile, runtime, attachment, and tool context.

The durable design is documented in [Persona Runtime Architecture](./persona-runtime-architecture.md).

## Persistence Boundaries

- `~/.magi/runtime/message_queue.db`
  Runtime command-queue persistence only

- `~/.magi/runtime/plugin_sources.db`
  The source journal records each connection’s checkpoint, object versions, accepted coverage and memory receipts. Synchronization reopens this journal after a restart to resume the cursor and deduplicate redelivered versions.

- `~/.magi/data/chat/chat.db`
  Chat-domain source of truth for sessions, turns, messages, indexed
  attachments, message-owned asset and code-delegation references, private
  deletion-recovery registries, user-turn delivery attempts, assistant-memory
  projection intents, permanent cleared-session and cleared-message scopes, and
  interrupted global conversation clear

- `~/.magi/runtime/background_tasks.db`
  Background task rows, attempt events, and recoverable terminal-completion
  snapshots. Task history is operational state rather than recallable memory
  and remains visible in Tasks until manual dismissal or its configured
  retention policy removes it.

- `~/.magi/data/resources/chat/`
  Managed local chat attachments and derived artifacts grouped by type, session, and turn. Rust owns size-bounded upload staging and native downloads after Python resolves the exact visible attachment owner over authenticated `chat.resolve_attachment` IPC; Python owns the final managed upload write, semantic parsing, compact session attachment references, on-demand attachment reading tools, derived text artifacts, and lifecycle serialization with garbage collection.

- `~/.magi/data/memory/l1_events.db`
  Canonical L1 fact storage for lossy memory projection of `user_text` and `assistant_final` content only

- `~/.magi/data/memory/memory.db`
  Shared L0/L2/L3/L4 storage

  Source-derived L2 knowledge graph projection is owned by Python memory, but high-volume event subscribers must enter it through the awareness-owned knowledge graph write queue. The queue batches edge writes into memory facade calls and exposes queue depth, flush, retry, and failure counters for runtime diagnostics.

- `~/.magi/data/channels/channels.db`
  External channel conversation mappings, binding preferences, delivery
  receipts, notification cursors, and proactive-outreach outbox/delivery state

- `~/.magi/runtime/runtime_trace.db`
  Runtime execution journal and observability: run manifests, ordered lifecycle
  events, versioned plans, normalized spans, LLM/tool metrics, live
  notifications, and append-only plugin ingress events

- `~/.magi/runtime/llm_usage.db`
  LLM usage metrics and usage-event persistence, including provider-reported prompt-cache read/write token counts used by the statistics dashboard

- `~/.magi/cache/plugins/<plugin_id>/`
  Rebuildable plugin-owned state such as in-progress source aggregation caches

- `~/.magi/workspaces/<workspace_id>/`
  Private workspace-scoped buckets for heavy rebuildable project state such as code indexes, plugin caches, and task runtime checkpoints. These buckets are keyed by normalized workspace identity and are not chat, memory, or trace truth.

- `<workspace>/.magi/`
  Optional project-local overlay for team-shareable project instructions, rules, skills, safe project settings, and gitignored local runtime/cache/traces. It is created only by explicit workspace initialization or by a feature that needs generated workspace-local state.

  Code delegation keeps private logs, diffs, context bundles, temporary
  worktrees, and branches under the governed workspace/session identity. Chat
  owns their lifecycle through private references in `chat.db`; applied files
  in the main workspace are not part of that disposable artifact set.

Workspace storage is an overlay, not a second global database. Core path infrastructure owns workspace identity, path resolution, generated directory creation, local `.gitignore` guards, and state manifests. A random durable identity is written under the gitignored local overlay only when chat commits a workspace association or an explicit workspace-state feature needs it; read-only discovery does not modify the workspace. Copies and ordinary path switches receive new identities, so the product never merges projects by guessing that a missing old path means a move. Context may read project knowledge from the overlay; agent runtime, tools, and plugins may use scoped cache/runtime directories through the workspace path facade; memory projection remains the only route into durable memory databases.

Chat ownership is now intentionally separated by domain:

- `chat.db`
  Owns transcript truth and turn presentation state

- `runtime_trace.db`
  Owns execution observability and best-effort live fan-out

- `l1_events.db`
  Owns canonical memory projection only

- the frontend still owns which session is currently selected and always sends an explicit `session_id`

## SQLite Ownership Matrix

The Rust gateway accesses SQLite only for its own center authorization, collector grants and device notification policy in `service/server.db`. Python owns all business tables and their conversion to typed HTTP or IPC read models. Python remains the owner for runtime-heavy behavior, memory cognition, plugin execution, and any operation that needs live runtime services.

When adding a new SQLite write path, update this matrix, `contracts/sqlite/gateway_writes.json`, and the gateway ownership test in the same change. A Rust native write is acceptable only when the table and operation are listed here or the write is delegated to Python over IPC.

High-volume Python write paths must have a single owning service or bounded writer queue. Event subscribers, sources, schedulers, and trace projectors should not create unbounded per-event write tasks against SQLite. Low-frequency CRUD may keep using short-lived repository connections; bursty ingestion paths must apply backpressure, batch related writes, and expose lightweight queue statistics.

Source pull sync has one additional acceptance rule: the scheduler may report
an item as ingested and advance its cursor only after the memory-owned commit
boundary confirms the L1 result. The gateway publishes that committed event to
the in-process bus. Timeline queries L1 for the selected period.

| Database | Tables / state | Source of truth | Rust gateway access | Python access | Migration owner |
|---|---|---|---|---|---|
| `service/server.db` | server identity, device credential hashes and revocation, collector scopes, notification policy and claims, paired-device push tokens and delivery positions (`push_devices`) | Center authorization and device notification state | Sole reader, writer and schema owner in `auth/storage.rs` | No access | Rust `user_version`; newer schemas rejected |
| `chat.db` | sessions, session-creation idempotency mappings, turns, messages, attachment metadata, asset/code-delegation ownership, private cleanup registries, delivery attempts, assistant-memory projection intents, clear intents, cleared-session scopes, cleared-message scopes | Chat transcript, server-owned session identity, presentation state, delivery convergence, and deletion barriers | Requests typed attachment ownership over authenticated IPC for native downloads; never opens the chat database; all session, workspace, label and transcript mutations proxy to Python | Owns session creation and idempotency, title/workspace/label updates, runtime turns and messages, stop, message/session/history deletion, permanent session and message tombstones, attachment/code-delegation cleanup, projection handoff, and recovery invariants. Governed deletion is forwarded to Python and is never a native Rust soft-delete | Python chat store schema; Rust route tests must track response/write expectations |
| `data/resources/chat/` | attachment files and derived artifacts | Managed chat attachment content | Streams bounded upload request bodies into temporary staging outside managed storage and streams downloads only from an exact active message owner after file-identity validation | Streams staged uploads into the in-memory API; owns final upload writes, derived artifacts, tool/channel imports, message ownership validation, safe internal reads, and serialized garbage collection | Python chat attachment services own every managed mutation and internal safe-read rules; Rust gateway owns request staging and native validated downloads |
| `runtime_trace.db` | run manifests, ordered run events, versioned plans, trace turns, spans, tool calls, LLM calls, runtime notifications, plugin ingress events | Durable agent-run facts, execution observability, and best-effort live fan-out | Reads typed notification batches through authenticated IPC; never opens the trace database | Writes run journals, trace projections, notifications, and plugin ingress records produced by runtime services | Python runtime trace store schema; Rust notification bridge contract tests |
| `message_queue.db` | `runtime_commands`, user-message clear generation, cleared session/turn scopes | Durable runtime command queue and pre-admission privacy boundary | No direct writes except through IPC-facing command enqueue flows if explicitly implemented | Owns queue schema, attempt identity, claiming, retry, ack, recovery, generation advance, and scope blocking | Python runtime command queue |
| `background_tasks.db` | background task rows, attempt events, effect ledger, execution budgets, terminal-completion intents | Background execution state, effect replay governance, and recoverable completion handoff | No direct native writes currently | Owns task transitions, cancellation, budgets, effect attempts, startup recovery, terminal snapshot handoff, and retention | Python background-task store/schema |
| `data/app/personal_tasks.db` | personal items and mutation/progress receipts | Durable user commitments and source review candidates | Authenticated proxy only | Owns item CRUD, versions, provenance, deletion and full-clear cleanup | Python personal_tasks migrations |
| `channels.db` | session mappings, binding settings, receipts, notification cursors, proactive-outreach outbox and delivery log | External conversation routing and proactive-delivery state | No direct native writes currently | Owns channel mapping/preferences, delivery receipts, clear-time conversation cleanup, proactive-outreach claiming, and delivery convergence | Python channels/outreach schema |
| `scheduler.db` | `schedules`, `target_state`, execution history, durable source-sync attempts and creation receipts | Unified scheduler configuration and execution bookkeeping | All schedule and execution reads and mutations proxy to Python | Owns conditional schedule CRUD, live job registration, run history, queued cancellation, bounded source-sync retry, and recovery of interrupted source jobs | Python scheduler migrations; gateway tests verify mutation forwarding |
| `plugin_sources.db` | `source_checkpoints`, `source_versions`, `source_coverage` | Source cursors, object versions, memory receipts and coverage | Forwards source commands to Python | SourceStore stages and accepts batches per connection and source | Python plugin_sources migrations |
| `llm_usage.db` | `llm_usage`, `llm_usage_rollups` | LLM usage metrics | Delegates usage dashboards and execution metrics to the Python usage owner | Writes provider/runtime usage records for Python LLM execution and preserves cache token counts in rollups | Python LLM usage store schema and public-route tests; gateway tests verify forwarding |
| `l1_events.db` | `fact_events`, L1 vector/index tables | Canonical lossy memory projection | Read-only for native memory list/stat endpoints | Owns all semantic writes, retention, archival, projection, and vector writes | Python L1 Alembic migrations own all schema and indexes |
| `memory.db` | L0/L2/L3/L4 tables, graph, assertions, summaries, procedures | Lifecycle memory state beyond L1 | Reads selected L2-L4 inspection endpoints; L0 inspection, aggregate statistics, and all product mutations are forwarded to Python | Owns the live L0 attention projection, cognition, reflection, procedural extraction, conflict resolution, vector writes, user feedback, corrections, and deletion governance | Python shared-memory Alembic migrations own all schema and indexes |
| `persona_registry.db` | personas and active persona state | Persona registry identity and active selection | No direct native writes currently; proxied to Python persona APIs | Owns persona CRUD, seed import, active persona selection, and runtime cache synchronization | Python persona repository |
| plugin cache DB/files | plugin-owned cursors and rebuildable state | Owning plugin or source contribution | No direct access | Plugin/source runtime owns reads and writes through contribution APIs | Owning plugin/source package |

Important rules:

- Rust native writes must stay narrow, product-facing, and table-scoped. If a write requires runtime services, LLM calls, memory cognition, plugin execution, or scheduler execution semantics, it belongs in Python behind IPC.
- Desktop event subscriptions are owned by a connection generation: disconnect releases pending registrations when they resolve, partial connection failures clean up, and late callbacks cannot mutate a newer connection. Incoming SSE envelopes and nested notification payloads are validated before dispatch.
- Runtime notifications are not transcript truth. They are live fan-out of already committed state and may be replayed or compacted independently.
- Python Alembic migrations own business table schemas and read indexes. Rust does not create indexes in Python-owned databases. The isolated service identity database is Rust-owned.
- Memory writes, vector writes, persona registry writes, plugin state writes, and runtime command claiming remain Python-owned unless this document is updated with a new explicit owner.

## Repository Structure

```text
magi/
├── backend/
│   ├── src/magi/
│   │   ├── agent/          # Unified agent runtime and child runs
│   │   ├── api/            # Product-facing routers and services
│   │   ├── awareness/      # Sources and runtime event emission
│   │   ├── bootstrap/      # Composition root and lifecycle assembly
│   │   ├── channels/       # External messaging adapters (Telegram, etc.)
│   │   ├── chat/           # Chat domain persistence and attachments
│   │   ├── config/         # Runtime and provider config
│   │   ├── context/        # Prompt and recall shaping
│   │   ├── core/           # Infrastructure, DI, logging, runtime paths
│   │   ├── events/         # Message bus and event transport
│   │   ├── ipc/            # IPC server, dispatcher, protocol
│   │   ├── llm/            # Provider bridge and scenario model runtime
│   │   ├── memory/         # Lifecycle-based memory stores and retrieval
│   │   ├── personality/    # Personality state and subjective modeling
│   │   ├── plugins/        # Plugin discovery and registration
│   │   ├── runtime_trace/  # Run journal and execution observability
│   │   ├── scheduler/      # Persistent scheduler and target dispatch
│   │   ├── skills/         # Shared skill loading and execution
│   │   ├── tasks/          # User-facing task tracking
│   │   ├── timeline/       # Timeline domain and sync workflows
│   │   ├── tools/          # Built-in and provider-backed tools
│   │   └── transport/      # IPC transport app wiring and middleware
│   └── tests/
├── crates/
│   ├── magi-service-contract/ # Shared launch configuration and wire contracts
│   ├── magi-delivery/     # Private producer outbox and retry state
│   ├── magi-platform/     # Native filesystem protection
│   ├── magi-server-runtime/ # Service lifecycle and Python supervision
│   └── magi-gateway/      # HTTP/SSE routes, authentication, IPC and DB access
├── server/                # Standalone service CLI and OS service installation
├── frontend/              # React UI and Tauri desktop host
├── docs/                  # Durable architecture and product documentation
├── benchmark/             # LongMemEval and benchmark utilities
├── plugins/               # Built-in plugin packages
├── sdk/                   # Plugin SDK package
└── scripts/               # Dev/build helper scripts
```

## Unified Agent Flow

Ordinary user messages do not pass through a chat/code/explore classifier. The
chat driver deterministically admits the typed message, resolves a bounded
initial capability surface, and builds one `AgentRunRequest`. The main model can
answer directly, call tools, maintain a versioned plan, or launch one or more
bounded child runs through the `agent` tool. Code-owned completion policy checks
effects, evidence, plan state, and validation before the final answer is
committed.

This keeps simple turns cheap while allowing source-heavy exploration and broad
repository work to decompose only when the main model has concrete reason to do
so.

## Technical Principles

- child runs cannot recursively launch child agents
- parent/child ownership, presets, and budgets are explicit and typed
- internal runtime logic prefers typed contracts over anonymous dictionaries
- transport payloads remain pragmatic at process boundaries
- bootstrap assembly stays thin; business logic stays with the owning layer

## Where To Go Next

- Runtime contributors should read [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md).
- Product and settings contributors should read [Product Configuration Guide](./product-configuration-guide.md).
- Plugin contributors should read [Unified Plugin Architecture](./plugin-extension-architecture.md) and [Plugin Development Guide](./plugin-development-guide.md).
- Memory contributors should read [Memory System Design](./memory-system-design.md).

### Standalone Mac service distribution

`server/` builds the `magi-server` command. `scripts/prepare-service-bundle.mjs`
stages the server, frozen backend, plugin Python, version, and operator guide as
one component in `build/service`. Desktop bundling consumes that component.
The separate Mac disk image contains the complete `MagiServer` folder and does
not require Tauri or a development Python installation on the host.

The [operator guide](../server/README.md) covers foreground `run`, initial
configuration, private pairing, and the current-user LaunchAgent commands.
The managed service runs after GUI login; it is not a system daemon. Installation
uses a fixed executable/configuration path and rejects replacement of another
installation's launch agent. `uninstall` removes the owned startup registration
and preserves business data and configuration. Desktop removal is independent.
Managed upgrades uninstall the registration with the old executable/configuration
before replacing the bundle, then install it again with the new executable. This
keeps launchd's generated shutdown deadline synchronized with the service policy.
Stop and restart wait for launchd to remove the old registration. Start explicitly
requests a running job, including when the label already exists, so a rapid
stop/start cannot silently accept a departing job as a running center.
`scripts/smoke-service-launchagent.py` validates this lifecycle using a temporary
data root, refuses to replace an existing installation, and removes its own
registration while preserving its test data.

For a development checkout with the Python dependencies installed, build
`magi-server` and run `python scripts/smoke-agent-chat.py --executable target/debug/magi-server`.
The probe uses a temporary home, a loopback model endpoint and the production
gateway, worker and storage plugin. It verifies persona activation, tool results,
chat and L1 receipts, then restarts the service and resubmits the same turn.
It does not require a model key or change an existing workspace.

Packaged acceptance uses isolated generated data roots. Run
`scripts/smoke-service-bundle.py --bundle build/service --deny-checkout <repository>`
on macOS to validate relocation with source and Homebrew access denied. Run
`scripts/smoke-service-transfers.py --executable build/service/magi-server --tls-proxy --full-clear`
for authenticated upload/download, two paired clients, SSE reconnection, concurrent
configuration reads, and center-owned clear recovery through an HTTPS proxy.
The proxy uses a temporary test certificate trusted only by that test client;
ordinary certificate verification must reject it, and the OS trust store is unchanged.
Run `scripts/smoke-service-restore.py --executable build/service/magi-server`
for packaged restore, then add `--restart-during-restore` for interrupted-service
recovery. Omit `--project` to use the shipped worker instead of source Python.
These same-host probes do not replace signed, two-device, permission, or target-OS
acceptance, and their concurrent-read timings are not agent performance benchmarks.

Mac release CI builds the standalone disk image from the same signed service
component inside the desktop candidate. The standalone image requires an accepted
notarization result, stapled ticket, SHA-256 checksum, and status manifest.
Both products share the release version and protocol, while protocol negotiation
controls whether a client may connect. Hands-on service acceptance covers packaged
center startup, proxy/SSE/file transfer, plugin permissions, upgrade, and recovery.

Reopening a local desktop window reuses its running `magi-server` process and
refreshes the center identity and data epoch from the service before returning
connection metadata. Reusing a process must not reuse a stale maintenance epoch.

Background execution uses `/api/background-tasks`, owned by the Python agent
runtime. Personal commitments use `/api/personal-tasks` and the Tasks → Personal
tasks page. These records survive individual runs and conversations; they do
not replace run-owned `todo_write` plans or background execution records. The
obsolete native `/api/tasks` CRUD remains removed.

`personal_tasks/` owns a small SQLite domain with current items and atomic change
receipts. Actions and one-level projects share a table; Markdown holds context,
while state, dates, ownership and versions are structured. The page and Agent
tools use one mutation service. Direct user commitments can enter active work;
explicit plugin proposals enter the review inbox. Generic source ingestion and
history import do not automatically create personal commitments.
