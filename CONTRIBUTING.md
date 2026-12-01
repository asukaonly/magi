# Contributing to Magi

Thanks for contributing.

Magi currently spans two closely related repositories:

- `magi` - the desktop app, backend runtime, frontend, Rust gateway, built-in platform code, and core documentation
- `magi-plugins` - the marketplace registry and most installable external plugins: https://github.com/asukaonly/magi-plugins

If you are not sure where a change belongs:

- runtime, frontend, backend APIs, memory, scheduling, gateway, docs, SDK, and built-in tooling changes belong in this repository
- new marketplace plugins or fixes to an external plugin package usually belong in `magi-plugins`

## Before you start

Use the [documentation index](docs/README.md) to find the guide for the behavior
you are changing. Update that guide in the same pull request if behavior or
ownership changes.

## Local setup

Start in the repository root for each path below. Backend tests and frontend
component tests each run from a single checkout. Once your dependencies are
installed, use the [checks for your change](#checking-your-change).

### Backend development

For Python changes, install the SDK and backend from this checkout. The backend
CI uses Python 3.11 on Linux and the plugin worker CI uses Python 3.13. From
the repository root on macOS or Linux:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -e ./sdk -e ./chat-storage -e './backend[dev]'
cd backend
python -m pytest -q tests/memory/l2/test_edge_vector_forgetting.py
```

On Windows use `py -3.13 -m venv .venv` and `.venv\Scripts\Activate.ps1` in
PowerShell, then run the same pip and pytest commands. The example exercises
source deletion and relationship correction against a temporary SQLite vector
index. It runs offline after installation, without starting the desktop app
or configuring a model. For other changes, select the matching file or
directory under `backend/tests/`. The install includes the native inference
libraries. It does not download model weights. Tests that exercise an external
package may skip when its companion checkout is absent.

### Frontend development

Use Node.js 22.22.3 and npm 11.16.0 as pinned in [the frontend package](frontend/package.json).
The quick-entry test exercises rendering, edits, and saving through a mocked API.

```bash
cd frontend
npm ci
npm test -- src/__tests__/timeline/QuickEntrySheet.test.tsx
```

### Testing an external plugin with the host

Activate the Python 3.13 environment from [backend development](#backend-development).
Clone the companion repository once, or supply the path to an existing checkout.

```bash
git clone https://github.com/asukaonly/magi-plugins.git ../magi-plugins
python scripts/plugin_runtime_ci.py --plugins-repo ../magi-plugins --report-dir ../magi-runtime-results
```

The command records both revisions in `../magi-runtime-results/gate.json`,
creates a separate worker environment, installs its dependencies, runs the SDK
and host worker tests, and checks package registration on the current OS.
To reproduce host CI, check out its pinned `MAGI_PLUGINS_SHA` in the companion
repository. The companion CI selects its host via `scripts/registry-requirements.txt`.
See the [host CI workflow](.github/workflows/ci.yml) and the companion's
[paired release order](https://github.com/asukaonly/magi-plugins#native-paired-runtime-verification).

### Full desktop development

Recommended prerequisites:

- Python 3.10+
- Node.js 22.22.3 and npm 11.16.0 for frontend work
- Rust stable toolchain
- Platform prerequisites required by Tauri if you plan to run or build the desktop app

The frontend is the canonical Node.js package in this repository. Use the version
files under `frontend/` with your preferred version manager, then install with
`npm ci` so `package-lock.json` is not rewritten by local npm resolution.

From the repository root:

```bash
./scripts/install-deps.sh
source .venv/bin/activate
```

On Windows, run `./scripts/install-deps.ps1`, then `.venv\Scripts\activate` instead.

For a single-stack checkout, choose the matching installer option.

| Work on | macOS / Linux | Windows PowerShell |
| --- | --- | --- |
| Python backend, SDK and chat storage | `./scripts/install-deps.sh --backend-only` | `./scripts/install-deps.ps1 -BackendOnly` |
| React frontend | `./scripts/install-deps.sh --frontend-only` | `./scripts/install-deps.ps1 -FrontendOnly` |

With no options the installer sets up the full desktop stack:

- install frontend dependencies
- create the repository's `.venv` if missing and use it for every Python installation
- install `sdk/`, `chat-storage/` and `backend[dev]` in editable mode, including the local ASR/TTS engine
- verify that both native inference stacks import successfully
- build the Rust workspace

It stops on installation or runtime-check failures; it never falls back to a
partial install or a different Python environment. Desktop and standalone dev
services use this same `.venv`. After dependency updates, fully restart a running
service. Model files are downloaded separately from Model Selection.

## Checking your change

Run the command for the part you changed from the repository root. If a change
spans the Python API and its frontend consumer, run both.

| Change | Local validation |
| --- | --- |
| Backend | `./scripts/run-backend-smoke.sh --check tests/memory/l2/test_edge_vector_forgetting.py` |
| Frontend | `npm --prefix frontend run check:full` |

For the backend, activate the Python environment from [backend development](#backend-development).
In Git Bash on Windows, use `source .venv/Scripts/activate`. Replace the
example test with the file, directory, or pytest node ID for your change.
Paths are relative to `backend/`, for example `tests/timeline`.
The command runs Ruff, the CI type gate, import
layer checks, the standard smoke suite and your selected tests. During iteration,
omitting `--check` runs just the tests. CI uses the [complete change set](scripts/ci_scope.py)
to select broader suites. The mypy gate checks public routes, chat and agent
execution, tool providers, plugin contracts and the event bus against their
imported types. Storage and asynchronous I/O boundaries also have a strict
pass. CI checks that the selected modules cover at least 40% of backend
sources and at least 750 non-initializer files.

Production source files have an 800-line limit. Existing larger files have
individual ceilings in [the size baseline](scripts/file-size-baseline.json).
Lower the ceiling after a split, or remove its entry when the file drops below
800 lines. Run `python scripts/check-file-size-ratchet.py` to check the tree.

CI and the local smoke command run Ruff with the same `B` and `ASYNC` rules for the backend, the shared chat
storage package and the plugin SDK. For changes to model
transfers, run the [slow-write, cancellation and resume tests](docs/product-configuration/model-downloads.md)
to check how the service responds while a file write is in progress.

The frontend command runs type checks, lint, module boundaries, generated
contracts, translation consistency, tests and the production build. Use
`npm --prefix frontend run check` for static checks. For faster feedback on
one component, use `npm --prefix frontend test -- src/__tests__/timeline/QuickEntrySheet.test.tsx`
with its test path. CI uses `check:full` before delivery.

For changes to gateway routes or the native gateway, run `python scripts/check-api-contract.py`
or `cargo test -p magi-gateway` respectively. To start the desktop app after
[full desktop setup](#full-desktop-development), use `npm --prefix frontend run tauri:dev`.

Production code must pass the type-aware rules in `frontend/eslint.config.mjs`,
including the explicit `any` and unsafe-operation prohibitions. Test helpers and
generated code have different coverage; see the frontend state and type boundaries
in [Project Overview](docs/project-overview.md#frontend-state-and-type-boundaries).
Treat external values as `unknown` and validate them at their owning boundary;
a type assertion is not runtime validation.

## Contribution guidelines

- Keep each change atomic and independently verifiable.
- Add or update tests when behavior changes. If automated coverage is not practical, document the validation you performed.
- When adding a backend API route, also register its path + methods in `_PUBLIC_ROUTE_METHODS` (`backend/src/magi/api/routes.py`) — otherwise it returns 404 at runtime despite existing on the router. See `agents.md` → Coding Standards → Adding an API route.
- Keep gateway routes authenticated by default and update the ownership/access manifest for every native route or static mount. Only liveness and bundled avatars may be public; DOM-loaded private resources use scoped short-lived tickets, never the desktop session credential in a URL.
- Treat `_PUBLIC_ROUTE_METHODS` as the Python product-visibility allowlist, not as an unauthenticated gateway allowlist.
- Prefer direct fixes over compatibility shims.
- Use English for commit messages, code comments, docstrings, logs, and error messages.
- Use Conventional Commits for commit subjects.
- Do not mix unrelated changes in the same pull request.
- Avoid refactor-only pull requests unless the refactor is required to ship a concrete fix, feature, or documented cleanup.

## Before you open a pull request

- For larger features, architecture changes, plugin contract changes, or workflow changes, start with an Issue or Discussion first.
- Run relevant focused validation locally; frontend changes must also pass `npm run check:full` before review.
- Update docs in the same pull request when product behavior, setup steps, runtime boundaries, or repository ownership change.
- Keep the pull request focused on one problem or one independently reviewable change.
- For UI changes, include screenshots or a short recording.

## Pull requests

- Branch from `main`.
- Include a concise description of the problem, the approach, and the validation you ran.
- Include screenshots or recordings for UI changes when helpful.
- Link related issues or discussions when relevant.

## Commit message guidelines

Use Conventional Commits:

- `feat`: new user-facing behavior or capability
- `fix`: bug fix or regression repair
- `refactor`: internal restructuring without changing behavior
- `perf`: performance improvement
- `docs`: documentation-only changes
- `test`: tests added or updated
- `chore`: maintenance or tooling work
- `revert`: revert a previous commit

Recommended rules:

- Write the subject in English and imperative mood.
- Keep the subject concise. `type: short summary` is the preferred format.
- Commit one independently reversible task at a time.
- Add a body for non-trivial commits to explain why, scope, and impact.
- Do not include tool or model branding in commit messages.

Examples:

- `feat: add schedule execution history panel`
- `fix: preserve session workspace on rename`
- `docs: clarify plugin repository ownership`

## Plugin contributions

For plugin work, the repository boundary matters:

- built-in repository plugins can live under `plugins/` in this repository
- external plugins for local development usually live under `~/.magi/plugins/<your-plugin>/`
- marketplace-distributed plugins are usually developed in `magi-plugins`

For a new external plugin, use the [plugin development guide](docs/plugin-development-guide.md), edit the package in the companion checkout, and verify host integration with the [paired-worker command](#testing-an-external-plugin-with-the-host).
