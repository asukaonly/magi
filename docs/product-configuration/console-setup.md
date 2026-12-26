# Console Setup

[Product Configuration Guide](../product-configuration-guide.md)

Running `magi-server` without a subcommand opens an English console flow. Its
five steps are service settings, setup method, Magi language, model configuration,
and default persona. Choosing desktop setup skips the last three and opens
device connection guidance. The console
interface remains English; the selected `zh`/`en` Magi language is saved in the
center and determines the catalog presentation and fallback conversation
language. It does not override any desktop's interface language.

The console uses the same server-side draft, revision checks, secret masking,
provider verification and persona activation APIs as desktop. Language and model
steps survive cancellation; completion is saved only after successful model
verification and persona activation. A resumed template includes the center's
saved language. Persona selection checks the shared preset key, independent of the original registry locale.

Directory and provider-address inputs validate before advancing. Failed model
verification retains the current attempt in memory: users may retry unchanged,
edit only the key, address or model names, or choose another provider. Unverified
attempts never replace saved model settings. Provider failures show actionable
categories without reflecting raw provider responses or credentials.
Password prompts disable terminal echo before displaying their labels, so an
immediate paste is hidden as well. The original terminal mode is restored when
the prompt succeeds or is cancelled.

The device connection guide (`connect`, or Connect another device in the menu)
asks whether desktop runs on this computer or another device. Local connections
use the actual loopback port. Other-device connections explain same-host HTTPS
proxy setup and probe the supplied HTTPS origin without sending any credentials.
The check requires valid TLS, rejects redirects and checks the public health
response; it proves reachability from the service host, not target-device access
or server identity. Pairing still verifies identity in desktop. The guide displays
the address and a single-use thirty-minute code, then lets the operator check
for a newly paired administrator device through the local management channel.
Skipping HTTPS or pairing explicitly leaves that stage pending. It never installs
a proxy, changes networking, or pairs a device implicitly.

Desktop device access settings show the connected service's address alongside
each newly generated pairing code, with separate copy actions. This address comes
from the active runtime connection, never from the webview development page.
Loopback addresses are labeled for the same computer and its iOS Simulator;
physical phones and other computers need the deployment's reachable HTTPS origin.

The default command first inspects the selected deployment without starting it.
A configured, running instance opens a management menu: change models or language
and persona, generate a pairing code, manage paired devices, inspect diagnostics
and logs, or exit. An incomplete instance offers continued terminal or desktop
setup using its saved draft. A stopped instance offers an explicit start using
its saved run mode. Merely opening or exiting the menu does not start, restart,
reconfigure or pair a device.

Starting and recovering instances expose bounded waiting with elapsed time and
supervisor phase. An active owner or verified login job whose management endpoint
is missing is shown as unreachable, with diagnostics and recovery actions rather
than automatic startup or waiting. Pairing and device revocation only require the
native management channel; model/persona configuration and collector enrollment
also require the Python configuration service. Failed or stopping runtimes do not
enter a fresh automatic wait. An occupied port alone never proves ownership.

`configure` edits a running center; completed setup offers individual configuration
areas instead of repeating the guide. `configure --from-stdin` accepts a
secret-bearing JSON setup document for automation without prompts or secrets in
command arguments. Non-interactive startup uses `init` then `run`, never the
interactive default entry. `run` starts a new foreground owner; it never restarts
an existing deployment. Before reserving the data directory or entering retries,
it checks management connectivity, existing leases, verified background ownership
and port occupancy. A conflict exits with a deployment-specific status command.
The verified background owner currently being launched may proceed only when
management, lease and port checks are clear. Existing owned-child recovery keeps
its supervision policy; the check applies when creating a new standalone owner.
`status` shows readable state in a terminal and JSON when piped; `--json`
selects JSON explicitly. Inspection works before initialization and while stopped
or unreachable. The readable status report leads with the overall outcome, then
separates process presence, local management connectivity, Python runtime,
configuration-service readiness, Agent readiness and the service identity file.
It follows with state-specific next steps and a single list of paths, marking
missing or unreadable paths explicitly. An active process is never presented as
proof that Magi is ready; an unavailable readiness request remains an unknown
result in the report. Missing identity data in an active deployment prioritizes
stopping and restoring or explicitly replacing data before restarting.
Next steps include copyable commands for the same deployment. Development commands
retain the development launcher, and custom configuration paths remain explicit
and shell-quoted. Packaged commands use the actual executable path, including
collector guidance passed through the Python process, without relying on `PATH`.
A missing identity file with a verified active background owner
offers `stop` first, then a manual data decision and reopening the console; it does
not offer an immediate `restart`. Unverified owners get inspection guidance only.
`status --details` adds raw errors, OS registration details and historical exit
codes labeled as previous-run information; it always prints readable text and
cannot be combined with `--json`. The development launcher does not duplicate
the deployment path above status output. Neither display mode changes lifecycle
or repairs data. `logs --lines <1..200> --source service|backend` reads a bounded
tail; `--follow` follows appends and rotation until Ctrl+C, without starting or
stopping a service. Missing logs are an empty state. Normal stopped/startup states
do not display missing management sockets as failures. Full details remain in
View diagnostics; the main menu shows a compact state summary.

Foreground setup stops only its own service on cancellation or terminal loss.
An existing service or an explicitly installed background service keeps running.
The final summary distinguishes configuration completion from Agent readiness.
The console owns terminal rendering throughout setup: installation and startup
return results to the step UI instead of printing JSON or service logs between
prompts. Service diagnostics go to the displayed data-root log directory; early
startup failures are displayed after the progress renderer has stopped. Explicit
service-management subcommands use readable English summaries in terminals.
All structured result commands share `--json` and `--text`: terminal stdout
defaults to readable text, redirected stdout to JSON; `--text` forces readable
output when redirected. Explicit `--json` suppresses lifecycle progress and emits
command errors as JSON on stderr with a nonzero exit. Argument-parser help/errors
retain normal parser text. Interactive guides reject `--json`; automation uses
explicit actions or `configure --from-stdin`.

Summaries cover initialization, deployment settings/validation/upgrade checks,
service actions, pairing, device access, collector connections/grants and stdin
configuration. They show an outcome, relevant context and deployment-specific
next steps. Success, pending, warning, information and error markers use a small
consistent set of icons with text fallbacks for basic terminals. Icons never
replace words. Start/restart acknowledgement is pending, not proof of readiness;
an allowed device is not necessarily online. Stop distinguishes already stopped
and not installed, and uninstall explains that data is retained. Missing login
registration does not imply a foreground or desktop-owned runtime was stopped.

Direct foreground startup prints a readable listener announcement in a terminal
and retains machine-readable announcements for scripts and the private desktop
startup protocol. Log commands remain plain log text; explicit `logs --json`
returns a bounded snapshot and cannot be combined with `--follow`. Device
collector commands follow the same output policy, including a read-only missing
queue state and separate queued/failed counts. Collector `init` still requires
private pairing-code input; JSON formatting does not make it unattended.

Explicit lifecycle commands show phase messages and elapsed time every five
seconds on terminal stderr in text mode. The interactive console
retains ownership of its own renderer. The development launcher exposes build
activity for lifecycle commands so a build wait is distinguishable from a stop.
OS service-manager calls have bounded output and deadlines. The stop deadline
includes the unload request itself as well as confirmation that the job is gone;
only the OS's explicit missing-job result counts as unloaded. A timeout reports
uncertain completion and a deployment-specific status command, without issuing
another stop or killing service processes by an unverified PID.
Background registration/start requests are not reported as service readiness.
Setup timeouts return to the menu with the latest management-channel failure or
supervisor phase and socket/log locations. Interactive restart, stop, uninstall
and device revocation require confirmation. Background lifecycle actions are only
offered for a registration whose disk configuration and loaded arguments match
this executable and deployment. A missing persisted server identity is called
out before an interactive background restart; it never triggers automatic data
restoration. Service startup creates missing log directories independently of
first-time installation.

Deployment settings (`config edit`, also available in the menu) expose run mode,
port, folders and an upgrade checklist. Run mode explains temporary foreground
versus background after login, including logout/sleep limits and why background
registration is unavailable. Switching mode requires explicit confirmation; it
can stop only this console's child or a verified loaded login service. An inactive
registration does not confer ownership of a separate foreground runtime.
Port changes confirm interruption, acquire data-root runtime leases before an
atomic configuration write, preserve business data and refresh an owned login
registration without implicitly starting it. Starting after the edit is a
separate choice. Concurrent configuration edits are detected rather than silently
overwritten. Advanced runtime paths and data migration remain deliberate offline
operations; changing a data path does not move existing data. `config upgrade-check`
reports current files, state and concrete backup/replacement steps without claiming
a backup or a future release has been validated.

Packaged deployments default to `~/.magi-center` for data and
`~/.config/magi-server/server.json` for deployment configuration. These paths
are rooted in the user's home directory, not the shell's current directory.
First-run setup records the chosen absolute data root in `server.json.data_dir`;
subsequent launches reuse it. The development script uses separate
`~/.magi-center-dev` and `~/.config/magi-server/dev.json` defaults.
See [server operator guide](../../server/README.md) for deployment paths and commands.
