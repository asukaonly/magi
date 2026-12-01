# Background sync diagnostics

[Product Configuration Guide](../product-configuration-guide.md)

Settings → Application → Diagnostics and Logs includes background sync status for the current Magi:
this device's pending/failed outbox records and the server's pending/failed
processing records. A temporarily unavailable server does not hide local queue
status. Users can retry failed records after correcting the connection or
receiver plugin. Queued work stays tied to its original connection; switching
connections does not move it. Fully exiting the desktop pauses sending until
the next launch. Forgetting a connection deletes its local queued data, while
clearing or restoring server data invalidates old delivery epochs.

Opening an unread notification saves the exact-ID read state locally first and
updates the display after that write succeeds, even while offline. A local
storage failure leaves the notification unread and shows a retry hint. Reopening
the notification center overlays pending read states over server snapshots.
Explicit mark-all-read, dismissals and notification actions still require a
successful direct request. Ordinary operations are not silently queued for later
execution.

## Running a device collector

Remote desktop connections do not automatically collect device data. For the
first Git Activity collector on macOS, install Git Activity 0.3.2 on the center,
create a dedicated connection, authorize its access, and enable the Git source.
The repository paths to scan belong to the collector's settings; the center does
not use those paths after collection is claimed. The connection's source enable
switch still controls admission and processing.

On the running center, find the connection ID and generate a restricted grant:

```sh
magi-server collector-connections --plugin-id git-activity
magi-server pair-collector --connection-id conn_<id> --source-type git_activity
```

Use `--config /absolute/path/server.json` for a non-default deployment, including
the development `~/.config/magi-server/dev.json`. These commands use the existing
same-account operator socket and authenticated API. The grant lasts 30 minutes,
is single-use, and is separate from the desktop administrator pairing code.

On the collecting computer, prepare a local settings JSON file:

```json
{
  "sources": {
    "git_activity": {
      "enabled": true,
      "repos": ["/absolute/path/to/repository"],
      "initial_sync_policy": "lookback_days",
      "initial_sync_lookback_days": 30
    }
  }
}
```

From the standalone service bundle, initialize and run the collector:

```sh
magi-server collect init --address https://your-magi.example --connection conn_<id> --plugin /path/to/git_activity --settings-file /path/to/source.json --trust-plugin
magi-server collect run
magi-server collect status
```

Initialization privately prompts for the collector pairing code. A same-machine
server may use its actual `http://127.0.0.1:<port>` address. The plugin path must
contain the same reviewed version as the center and any preinstalled locked
`.deps`; initialization does not download or install dependencies. The explicit
trust flag permits native code with the user's OS access. It snapshots the package
and settings into `~/.magi-collector` by default, independent of center and desktop
data. `magi-server --data-dir /absolute/dedicated/path collect ...` selects another
collector. Settings or trusted package changes require a reviewed new collector
directory and grant, preserving the old queue for inspection.

In a source checkout, replace `magi-server collect` with
`./scripts/dev-collector.sh`; it uses `~/.magi-collector-dev`, overridable with
`MAGI_COLLECTOR_DATA_DIR`. No local center or agent starts. `run --once` performs one
collection and a bounded delivery pass. Ordinary `run` continues until Ctrl+C;
restarting the same command resumes the queue and checkpoint. Network failures and
retryable server responses keep backing off (up to five minutes between attempts)
without exhausting a retry budget. Permanent rejections require explicit recovery.
It is a foreground
process; use an OS service supervisor when unattended startup is required.

`status` is read-only and can inspect a running collector. Stop it before
`retry` or `discard --confirm`; discard removes failed queued records only and
preserves sequence watermarks. Diagnostics never print record payloads or
credentials. Settings → Center Connections lists each device as administrator or
source collector with its restricted source identity. To replace a collector,
revoke its device with the UI or `magi-server revoke --client-id <id>`, then create
a new scoped grant. To move collection back to the center after revocation:

```sh
magi-server release-collector --connection-id conn_<id> --source-type git_activity
```

Photo binaries, device permission dialogs and automatic desktop collector
installation are not part of this source protocol. Their plugins continue to run
on the center until they adopt an appropriate collector/resource contract.

## System alerts across devices

Settings → Application → Desktop and Notifications separates this device's
notification preferences from the current center's multi-device policy. The
center-wide choice uses the shared settings selector, saves immediately, and
offers **One online device** (the default) or **All online devices**. The
explanation follows the selected mode. The first eligible device to
claim a message shows its system alert in the first mode; it is not an inference
about which device the user prefers or used most recently. Each device's existing
notification enable and preview settings still apply. The current chat session
remains excluded by the desktop's unread-message gate.

An authenticated, generation-bound gateway claim atomically coordinates devices
and is persisted before the native alert call. In all-device mode each device can
claim once. The claim history contains IDs only, is bounded to 10,000 entries and
expires after 24 hours. A full history declines new system alerts instead of
unbounding storage; the ordinary message and notification history remains intact.
This is best-effort system alert delivery, not an exactly-once OS guarantee: a
crash after claiming can prevent the popup, and replay after retention expires can
alert again. Failed/offline claims do not fall back to alerting every device.
Unread state and content remain available through the normal reconnect flow.
Fully quit applications require external OS push infrastructure and are not
woken by the center. Collector-only credentials cannot claim alerts or change
this policy.

Mounted desktop views subscribe to resource-specific change hints. A mutation on
another device refreshes only the matching domain; upload chunks and queued
transport admissions do not refresh unrelated settings or conversation views.
Focus, reconnect, and the 30-second fallback reconcile all mounted snapshots.

Saved remote connections expose Repair connection. Changing an address validates
that it is the same server and retains the existing profile, authorization, and
background queue. Supplying a new pairing code replaces device authorization;
retained records cannot be replayed as the new device identity, so the operator
must explicitly consent to discarding any unsent records. Repair and Forget show
the pending count across all retained epochs, and native commands recheck that
consent before deleting queued data. A network or identity-validation failure
leaves the saved connection unchanged. Forget never silently discards a backlog.

Large-file imports and backup restores retry bounded transient failures using the
same idempotent upload identity and chunk digest. Selecting the same unchanged
file again resumes its stored offset, including after a desktop restart. File
identity is scoped to the destination center/profile/data epoch and a bounded
full-file chunk manifest; file contents are not copied into browser storage.
