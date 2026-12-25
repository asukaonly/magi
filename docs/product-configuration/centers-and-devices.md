# Center connections and devices

[Product Configuration Guide](../product-configuration-guide.md)

## Center connections

First launch offers this computer or a paired independently managed center.
Connections to another computer require HTTPS. A center on the same computer
also accepts `http://127.0.0.1:<port>`; `http://localhost:<port>` is normalized
to that literal address before pairing. The HTTP exception does not resolve
arbitrary hostnames and native loopback requests bypass proxies. Pairing still
requires a one-time code generated on the center, and redirects remain rejected.
This is a paired external profile even on loopback: the desktop does not launch,
restart or stop that center. Startup validation, saved profiles, session renewal
and file downloads use the same address policy. The shared connection form
explains both same-computer HTTP and other-computer HTTPS addresses.
Pairing grants full single-owner management access; the form states this scope.
The desktop stores the reusable device credential in the OS credential store
(Keychain on macOS or Credential Manager on Windows). Its private
`connections/credentials.json` file holds the reference for each profile. The
desktop migrates existing plaintext entries on read and retries on a later read
if migration fails. Unix directories and files use `0700` and `0600`, and
Windows uses a current-user ACL. Long-lived credentials stay in native code,
and short-lived sessions stay in memory. Forgetting a connection removes its
local credential. A profile whose credential is missing requires a new pairing.
Connection switches and local background-queue persistence do not wait for remote
authentication or readiness requests. In-flight network results are accepted only
for the connection generation that started them.

Saved connections are managed under Settings → Application → Center Connections.
The page separates connections saved on this device from devices authorized to
access the current Magi. **Add remote connection** opens a focused dialog;
the address and pairing form are not shown until requested. Repair and Forget
live in each remote profile's action menu; only inactive profiles can be forgotten.
Dismissed setup dialogs clear the entered pairing code, and pairing failures keep
the form editable. Connection and access actions take effect immediately, so the
page shows the settings save footer only when other settings have pending changes.
A failed startup still allows selecting
another connection before the main settings surface is available. Selecting a
different saved profile or pairing a new center requires explicit confirmation
before Magi reloads its interface and rebuilds its runtime clients. The warning
states that unsaved settings and unsent content can be lost, while tasks on a
remote center continue running. This runtime reload is sufficient; switching
profiles does not require quitting and relaunching the native desktop process.
Remote plugins execute on the center computer; connecting a desktop does not
enroll it as a collector.
Plugin resource pickers and permission status read from that center and refresh
without changing the current selections. Remote permission blocks direct users
to System Settings on the center computer; they never open the client's system
settings as a substitute for center authorization. Web authorization links from
explicit plugin actions can still open in the client's browser.

## Device preferences and center settings

For an independently deployed center, deployment parameters such as the listener
port, data root, worker launch paths and supervision policy belong to the
operator's `server.json`. They are configured by the service CLI and edited on
the center host, outside the desktop settings editor. The packaged service's
README documents initialization, login startup and reconfiguration.

Once paired, a desktop configures models, provider credentials, personalities,
memory and plugins on the active center. An unconfigured center remains available
for pairing and management; the connected desktop completes its onboarding.
These edits persist under the center's data root and activate through its runtime
configuration API. They do not configure a separate Python process on the client.

Desktop close-to-tray, notification delivery/previews, autostart, minimized startup,
and quit confirmation belong to the client device. They persist in the device
preference store and are excluded from the center configuration API. Switching
centers or clearing center memory preserves these preferences. Changing only a
device preference does not update the center or restart its model runtime.
The settings editor composes center settings and device preferences for display;
its persistence boundary writes each to its owning store.

Desktop configuration reads and writes use the canonical `/api/config/` URL,
including its trailing slash. Authenticated desktop requests reject redirects;
callers must address the registered endpoint directly instead of relying on
FastAPI's slash redirect to another URL.

## Center filesystem selection

Workspace roots, plugin source paths, local model directories, archive directories,
backup destinations, and export destinations refer to the active center filesystem.
The shared path picker lists paths through authenticated `/api/files` routes in
both local and remote modes; it does not send a client-native path to the center.
It supports bounded listing, filtering, hidden entries, and explicit directory
creation. A connection reset cancels the selection. File input and download flows
must transfer contents when the source or destination is on the client device.
Center filesystem access has the paired owner's permissions, subject to the
center operating system's file and privacy permissions.

History imports and backup inspection upload selected device files first. Their
API requests contain center resource IDs, never native client paths. Uploads use
1 MiB chunks, acknowledge identical repeats, reject offset/content conflicts,
and reserve a bounded private staging area (8 GiB / 1,000 resources, 24-hour TTL).
History files are limited to 256 MiB each and backups to 2 GiB; domain-specific
parser limits still apply. Original relative names and modification times survive
staging. A history preview or append consumes its completed uploads once and
removes those transfer copies when parsing ends, including on parser failure.
The parsed preview belongs to the import job until discarded. Unclaimed uploads
remain subject to expiry. Full user-content clear removes staged uploads. Import progress remains
owned by the center after preview/confirmation; closing a client does not stop it.

Completed memory backups and exports offer **Save to this device**. The desktop
opens its native save dialog, reads authenticated 1 MiB chunks by operation ID,
and validates file version, offsets and checksums. It stages output beside the
chosen destination and replaces that destination only after complete receipt and
sync. Interrupted downloads leave the previous destination intact. At most two
downloads run concurrently, each limited to 2 GiB and one hour. Switching centers
invalidates a pending transfer; download access never uses a credential in a URL.

## Connected center access

The Settings connection section separates saved connection profiles from the
current center's device authorizations. The access panel lists paired devices,
requires explicit confirmation before revocation, and can generate a one-use
30-minute pairing code. Generating a code opens a focused dialog immediately,
with loading, failure/retry and expiry states. A wider dialog presents the code
in a compact, single-line field alongside its expiration time and a copy action;
the field scrolls horizontally on narrow displays. No page scroll or reveal
action is required. Connection guidance separates the current connection's
usable origin from private LAN/VPN addresses and the center's actual bound port.
The authenticated owner pairing response includes this network snapshot, read
from the center rather than the viewing device. Private addresses are reference
information: the service listens on loopback, so substituting a LAN IP does not
enable remote access. For a remote connection, the existing HTTPS origin and its
external port remain the copyable endpoint. For a local connection, the remote
HTTPS address is explicitly unknown; the client does not invent an endpoint,
probe public-IP services, or infer proxy configuration from request headers.
An address-bearing QR includes the authenticated server ID and public identity
key. Scanners check a fresh signed route proof before sending the one-use code
once. HTTPS origins never acquire HTTP alternatives. Local HTTP candidates must
match the bound interface or the listener's wildcard address family. The QR
carries up to four addresses within 412 UTF-8 bytes. With no usable address the
QR only fills the code, leaving the address to the user.
Codes stay in component
memory only while the dialog is open, are cleared on dismissal or expiry, and are
copied only on user action; they are never stored in browser persistence. Revoking the
current device disconnects its profile without stopping the center. The remote
quit prompt explicitly states that center tasks continue after closing the client.

Pairing asks separately for the saved center connection name and the current
device name. Only the device name identifies the authorization on the center.
Address guidance uses the deployment's actual port, without implying a fixed
development port. Pairing accepts the 64-character token value, not the CLI's
full JSON output. Invalid pairing codes, revoked device credentials and expired
sessions have distinct localized recovery instructions. Restarting the service
invalidates outstanding pairing codes even before their 30-minute deadline.

Mounted chat, persona headers, settings, and device access panels reconcile center snapshots after
change hints, focus/reconnect, and a 30-second fallback check while visible.
Reads are coalesced and paused during maintenance. Pristine values update in
place; dirty configuration, control, and tool drafts retain their original
baseline. Background refresh does not reset theme previews or remount editors.

General configuration writes must echo the revision from their read snapshot.
The center checks it again under the persistence lock after asynchronous
maintenance admission. A stale revision returns 409; an absent revision returns
428. The desktop preserves the rejected draft and offers an explicit action to
discard that configuration draft and load the latest center snapshot. Successful
saves advance the baseline even if the user has continued typing during the save.

Global and per-session execution safety settings use the same conditional-write
rule. A session revision includes its global policy and local override; changing
either invalidates an older session editor. The check and mutation share the
settings manager lock. Rejected global edits remain available until explicitly
discarded; the session safety popover reads the current policy on conflict and
stays open without replaying the rejected action. These safety policies retain
their existing runtime lifetime and are not persisted across service restarts.

Scheduled-task editors, toggles, and deletes send their displayed definition
revision. Conflicts preserve the editor and require an explicit reload before
saving. Creation retries reuse one identifier for the open create form. The
center keeps durable content-free receipts even after a one-off task executes
or a task is deleted. Schedule writes and queued cancellations go through the
Python scheduler; the Rust gateway retains direct reads. Pausing keeps the
definition, resuming registers it again, and a changed trigger recalculates its
next firing time. If the scheduler is unavailable, writes return an unavailable
error instead of saving a definition that the live scheduler has not accepted.

Chat reconciliation rereads session summaries and the active history without
replaying bootstrap or creating conversations. A late history response cannot
replace a newer history version; local pending turns remain in place. Only the
initial empty-center load may create the first session, using a shared durable
idempotency key derived from the center content epoch. Explicit New Chat remains
a separate user action. Transient reads retain the last confirmed session and
persona display snapshots.

Task lists, open background-task details, schedule configuration/activity, and
timeline views reconcile their current filters and pages in place. Background
reads retain confirmed data on failure and never submit actions or replace an
open schedule editor. Request ownership rejects responses from an earlier page
or selection, including navigating away and back to the same scope.
Background-task snapshots also carry a client cache version captured before the
read. A realtime update or dismissal invalidates that read and schedules a bounded
refresh; older task timestamps cannot undo newer status. Dismissed task IDs remain
retired until the connection cache resets, so late events cannot resurrect them.

Memory overview, pending review lists, portraits, experience lists/details,
summaries, and loaded memory-layer resources reconcile visible read snapshots.
Layer reads retain their last submitted filters and page; summary and pending
feeds retain the loaded depth. A failed background read keeps the confirmed
snapshot. Corrections and open editors stay mounted. Explicit recall queries,
content generation, and draft saves are not replayed by read reconciliation.

Installed packages, available source catalogs, plugin connections, and source
views reconcile center changes without resetting open editors. Background read
failures keep the mounted settings view. Source detail feeds retain their loaded
depth. Source-setting drafts capture the connection revision at the first edit;
saving cannot adopt a newer revision fetched afterward. Conflicts retain the
draft and provide an explicit reload action. Successful own saves advance the
baseline for any newer edits still pending on the same device.

Idle history-import lists also discover new work from other devices. Accepted
delete receipts invalidate older list reads, and background read failures retain
the last confirmed jobs. LLM usage statistics refresh the selected time window
without resetting provider/model filters. These reads never resume an import,
change its selection, or submit a mutation.

Tool configuration writes echo the original per-tool revision and return the
confirmed snapshot directly from the write boundary. Revisions include secret
configuration without exposing it, and unrelated tools have independent
revisions. A rejected draft remains until the user explicitly reloads that tool;
other tool drafts are preserved. Confirmed receipts advance the baseline for
newer local edits, and reads started before a receipt cannot roll it back. Tools
without a center configuration namespace reject configuration writes; plugin
connection configuration remains owned by the plugin connection APIs.
The response's required `configurable` flag controls whether the tool card offers
an enable switch and editable fields. Tools without independent settings show
their status and description without controls that cannot persist.


## Service readiness during configuration

Selecting this computer starts the local Rust service and its Python worker.
Configuration and connection management become available before optional runtime
activation finishes. An incomplete model selection does not reopen or replace
storage on every save: the service retains its live infrastructure and resumes
only capabilities whose requirements are now satisfied. Source collection can
run without a core model; model-dependent extraction and Agent tasks wait for
configuration. A remote desktop starts neither a local center nor a local
Python worker. Readiness errors must distinguish an unavailable management
service from an available service awaiting model configuration.

## Native shared-data view

The iOS sidebar exposes Data beside Memory. Data shows what the selected source
currently retains and recent device-observation receipts; Memory remains the
place for derived facts and their evidence. Apple Health details link to this
same view. Health type/date filters operate over service records, not only the
currently loaded page. Accepted delivery is shown separately from processing;
no delivery status claims that a memory has been generated. Local pending sends
remain visible with explicit retry, and cached reads remain useful offline.
