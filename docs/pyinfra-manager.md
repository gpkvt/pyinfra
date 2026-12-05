# Pyinfra Manager (COSMIC desktop app)

<div class="page-intro" markdown>
  <div class="page-intro-copy">
    <span class="page-eyebrow">NATIVE COSMIC DESKTOP APP</span>
    <p class="page-lead">Pyinfra Manager is a native COSMIC desktop front end for pyinfra projects. It delegates deployment to the selected deployment entrypoint and does not duplicate pyinfra task logic.</p>
  </div>
  <div class="page-intro-grid">
  <div class="page-intro-item"><strong>COSMIC</strong><span>Native desktop interface</span></div>
  <div class="page-intro-item"><strong>Preview</strong><span>Review planned changes</span></div>
  <div class="page-intro-item"><strong>Execution</strong><span>Explicit deployment confirmation</span></div>
  </div>
</div>

## Using the application

1. Start Pyinfra Manager. It first checks `PYINFRA_REPOSITORY`, the last
   valid project directory saved under `$XDG_CONFIG_HOME/pyinfra-manager/repository`
   (or `~/.config/pyinfra-manager/repository`), the launch directory, and
   the executable's parent directories. You can also enter a project directory
   directly in the path field. A project must have supported inventory and deployment entrypoints (see below). The backend is embedded in the executable. Enter optional inventory and deployment Python paths relative to the project root (or absolute paths within it). Leave them empty for conventional discovery. The last project and each project's entrypoint preferences are remembered; the old plain-text preference is migrated when saved.
2. Open **Deploy**; the catalog loads automatically. It includes literal includes from
   the selected deployment file. Toolkit-specific dispatchers are recognized only for projects implementing the toolkit selection protocol. Internal helpers and manual utilities are excluded.
3. Open **Settings** to edit discovered host and group data files. The app can
   open a selected file with the desktop's configured editor.
4. Use **Validate configuration** after editing. Validation parses Python
   syntax only; it never imports or executes configuration.
5. Select one or more enabled hosts under **Deploy** and review **Preview (dry-run)** output.
   Applying changes is a separate two-step action.

The Deploy page supports selecting one or more independently supported tasks from a grouped popup picker with an integrated search and immediately visible results. Preview passes pyinfra's `--dry` flag and apply requires confirmation on Deploy. Arbitrary project Python can run during pyinfra preparation, so only preview trusted projects; Manager cannot guarantee that third-party Python has no side effects. All configured tasks is the default for a newly opened project; choosing individual tasks switches to partial deployment. Configuration gates and initialization remain in effect. Docker services use the existing dispatcher and configured Docker/Sablier prerequisites. Partial runs exclude cleanup unless explicitly selected, and exclude manual bookmark synchronization; unconfigured services remain gated. The catalog marks supported paths with `selectable`.

Inventory groups are discovered from literal host lists (including host/options
tuples) and the repository's standard production comprehension without executing
inventory Python. Unsupported dynamic declarations are reported. Group selection
updates the same deduplicated enabled-host selection as individual checkboxes.
The responsive host grid renders at most 96 hosts per page, supports hostname
and group filtering, selected-only view and selecting all matching hosts across
pages. Confirmation shows the exact selected names in a bounded scroll area.
The backend validates these explicit names again before deployment and passes one exact literal glob limit per selected host. This avoids pyinfra interpreting a comma-separated selection as one pattern or expanding a same-named ordinary inventory group. File-based group-name collisions are avoided; arbitrary runtime groups and connector-generated names still require a trusted project.

## Automatically discovered settings

The Manager derives setting types and descriptions from project source. Legacy
`pyinfra-manager.json` presentation overrides are no longer read. Existing
configuration files are not changed. AI suggestions are advisory only; choices
are derived from deterministic supported catalogs, not model output.

## Local backend

The Python backend is also usable independently:

```bash
uv run python apps/pyinfra-manager/backend/manager.py catalog
uv run python apps/pyinfra-manager/backend/manager.py hosts
uv run python apps/pyinfra-manager/backend/manager.py init-config
uv run python apps/pyinfra-manager/backend/manager.py read-config local
uv run python apps/pyinfra-manager/backend/manager.py validate-config local group_data/@local.py
uv run python apps/pyinfra-manager/backend/manager.py run @local
uv run python apps/pyinfra-manager/backend/manager.py run @local --apply
```

Use repeated `--task tasks/system.py` arguments to select supported entrypoints.
The deployment command is a dry-run by default. The `--apply` flag is required
to make changes.

## Settings and backups

Settings discovers literal values in Python files under `group_data/` and `host_data/` in the project root and selected inventory's directory. Separate files are shown independently. Examples provide defaults; missing or computed settings are not automatically inserted into existing files. Computed, conditional, ambiguous and unsupported settings are shown as read-only names with no values, and ordinary annotated literal assignments can be edited. The backend rejects write requests for read-only entries. Obvious credential names and values are excluded, but heuristic detection cannot identify every possible secret.

Settings uses searchable groups and consistently sized controls. For the legacy toolkit local/workstation scopes, timezone choices
come from the local IANA timezone database; locale choices come from the
distribution's supported UTF-8 locale list (not just already-generated locales).
If the locale list is unavailable, only C.UTF-8 is offered. Existing values
outside the local catalog are preserved unless explicitly changed. Package lists, VSCodium extensions and Zplug plugins use wrapping editable tags.
Click an entry to edit it or remove it with ×. Add entries with the multiline
input, one entry per line; commas and quotes are literal characters. Changes
are staged until Save changes. Computed or commented lists require the external
editor to preserve source formatting.

A selected missing file is initialized from its `.example` template without
overwriting existing files or initializing unrelated templates. Before opening
a file in an external editor, the backend creates a timestamped mode-`0600` backup under
`$XDG_STATE_HOME/pyinfra-manager/backups` (or
`~/.local/state/pyinfra-manager/backups`). Python syntax validation is
available from the settings page. Configuration is never evaluated by the
editor backend.

Credentials and private keys belong in the encrypted secrets workflow, not
these settings files. The app does not add local configuration or backups to
Git. Deployment output may contain sensitive host details and is kept local.

## Safety model

- Dry-run is the default; applying changes requires an explicit second action. Static discovery does not execute project Python, but pyinfra preview does; only run trusted projects.
- Only hosts discovered from supported literal inventory groups or the toolkit enabled-host mapping are accepted.
  Select individual hosts, inventory groups or All enabled hosts; an empty selection cannot run.
  All requested hosts are validated again before execution.
- Configuration file paths are allowlisted; symlinked config files and a
  symlinked `group_data` directory are rejected.
- Settings syntax is parsed without evaluating arbitrary Python.
- Backups are private and stored outside the repository.
- Deployment output is not sent to telemetry or an external service.

## Building locally

Install GNU Make, Rust/Cargo (including rustfmt and Clippy) and the native
libraries listed by the [libcosmic project](https://github.com/pop-os/libcosmic).
From the repository root:

```bash
make manager-check
make manager
make -C apps/pyinfra-manager install
```

Alternatively, change into `apps/pyinfra-manager` and use its Makefile directly.
The release binary is `target/release/pyinfra-manager` relative to the app
directory by default. Installation uses `PREFIX=$HOME/.local` by default,
placing the executable in `bin/`, desktop entry in `share/applications/`,
AppStream metadata in `share/metainfo/`, and the scalable application icon in
`share/icons/hicolor/scalable/apps/`. Ensure `~/.local/bin` is on
your PATH. No sudo is required.

The executable needs installed COSMIC libraries, Python and a usable pyinfra project. Projects with a pyproject.toml use uv when available; otherwise pyinfra must be installed on PATH. The toolkit checkout is not required for generic projects. Installed files do not
include the checkout or backend.

| Target | Purpose |
| --- | --- |
| `help` | List targets (default). |
| `build` | Build release executable. |
| `debug` | Build debug executable. |
| `run` | Build and launch debug executable. |
| `fmt` | Format Rust sources. |
| `type-check` | Check Rust types for all targets without linking an executable. |
| `lint` | Run Clippy with warnings treated as errors. |
| `test` | Run Rust tests. |
| `check` | Check formatting, lint and tests without formatting sources. |
| `install` | Build and install release binary and metadata. |
| `uninstall` | Remove only the four installed files; preserve settings and backups. |
| `clean` | Remove Cargo build artifacts. |
| `upgrade` | Explicitly update Cargo dependencies. |

The committed `Cargo.lock` fixes the resolved dependency graph, including Git
revisions. Build, run, test and Clippy use `--locked`; `make upgrade` explicitly
refreshes the lockfile. Review and commit lockfile updates after `make check`.

Override `CARGO`, `CARGO_TARGET_DIR`, `PREFIX` or `DESTDIR` as needed.
Use the same prefix and staging directory for uninstall. For example,
`make install PREFIX=/usr DESTDIR=/tmp/staging` stages files without installing
them in the running system. Only run uninstall or clean when you intend to
remove the corresponding files.

## Local build checks

The Manager check workflow runs on changes under `apps/pyinfra-manager/` or
to the workflow itself, and can be dispatched manually. It runs
`cargo fmt --all -- --check` and `cargo check --locked --all-targets` with
cached Cargo registry, Git dependencies and dependency build artifacts.
A cold cache still requires dependency downloads and compilation of build
scripts and procedural macros. The routine check produces no release executable or downloadable desktop
artifact. A separate [Manager full validation workflow](https://github.com/gpkvt/pyinfra-toolkit/actions/workflows/manager-full-validation.yml)
runs formatting, Clippy, Rust tests and a locked release build on demand or
when its own workflow file changes. It verifies the executable without
publishing an artifact or running a deployment. Run `make -C apps/pyinfra-manager type-check` locally
for the type check alone; `make manager-check` also runs Clippy and Rust tests.
The root `make check` continues to run the Python repository checks only.

## Page feedback

Navigation uses the native COSMIC navigation model. Pages automatically load read-only information on entry; the overview loads on startup. Backend results stay on the page that initiated the operation; deployment output remains available on Deploy. While an operation runs, navigation remains available but additional operations and checkout changes are blocked. Changing the checkout clears previous results.

## Basic settings editor

Settings exposes a grouped searchable schema for local and workstation settings, including nested booleans, choices, text, numbers and editable string tags. Defaults are shown separately from explicitly configured values; computed settings and commented lists require the external editor. Save changes validates the complete batch before writing changed files with private timestamped backups. Each file is replaced atomically; the two files do not form a single filesystem transaction. External changes to edited values are rejected. Credentials are excluded from the schema.

## Secrets

The Secrets page reports encrypted/plaintext file presence and opens the existing `gpg-vault` helper in COSMIC Terminal for creating or editing the vault. GPG handles passphrases; the manager never reads decrypted values or captures editor output. A launch is not a successful save: reopen the Secrets page after the terminal closes. Existing plaintext files and symlinked vault files are rejected. This initial integration requires `cosmic-term` and retains the helper's private temporary-file workflow; it is not an embedded masked secret editor.

Deploy combines inventory host selection, task selection, preview, confirmation and deployment output in one page. All configured tasks is selected by default for full deployment; add or remove individual tasks in the open picker and select Done to close it. Only deployment entrypoints are shown; internal helpers and manual utilities are excluded. Task availability depends on the target configuration; the backend preserves configuration gates. A checkout change clears cached data and invalidates earlier asynchronous results.


## Optional local AI analysis

The backend supports opt-in local project summaries, task and setting descriptions,
and failure explanations. Install a trusted
llama.cpp `llama-cli` executable and obtain a compatible GGUF model yourself.
No model is downloaded automatically.

```bash
PYINFRA_MANAGER_MODEL=/absolute/path/model.gguf \
  python3 apps/pyinfra-manager/backend/manager.py describe-task tasks/system.py
```

The command accepts only catalogued tasks. It sends a bounded Python AST with
literal values and comments removed, not raw source, to the local executable.
Identifiers can still disclose project information. Generated descriptions are
advisory and not used to select or execute tasks. The private cache is under
`$XDG_CACHE_HOME/pyinfra-manager/descriptions` (default `~/.cache`).
Inference times out after 90 seconds and reports unavailable inference without
changing deployment behavior. Cache lookups do not create files; the cache key
includes model and executable identity, size and modification time. Explicit
refresh regenerates a suggestion without deleting other entries. On the Deploy and Settings pages, Generate missing AI description generates
at most one missing description per click and reports its actual status, including
timeouts or unavailable inference. Cached suggestions are included in
normal search; existing documentation takes precedence. Settings inference uses
only the setting identifier, never its configured value. Real-model quality
has not yet been benchmarked.

Overview reports model availability and provides an explicit project analysis
and refresh action. The project summary receives an anonymous, bounded include
graph, counts of observed/inferred configuration references, known pyinfra
operation modules and fixed documentation-topic labels. It does not receive
file names, arbitrary identifiers, source literals, documentation text, host
names or configuration values. The model sees only the local controller's
sanitized evidence, and output is advisory.

After a failed deployment, Deploy offers an explicit local AI explanation.
Only the preview/apply mode and allowlisted failure classifications are sent
to inference; raw stdout/stderr remain local and are displayed separately.
Both successful and failed runs display the structured advisory analysis.
The model is never required for discovery, settings, preview or apply.

Cancel local operation stops an in-progress inference process group and waits
for the backend to exit. Deployment cancellation sends an interrupt to the
local process group; it does not roll back applied changes or guarantee that
remote commands stop. Verify target state before retrying an interrupted run.
The COSMIC controller uses the system `/bin/kill` utility for cancellation.

Alternative conventional entrypoints are supported: `hosts.py` for inventory,
`deployment.py` or `site.py` for deployment. Standard filenames take precedence;
ambiguous alternatives are rejected unless explicitly selected. For standalone backend use, set `PYINFRA_MANAGER_PROJECT` to the project root and `PYINFRA_MANAGER_INVENTORY` / `PYINFRA_MANAGER_DEPLOYMENT` to the chosen Python paths. Paths escaping the project (including symlinks) are rejected. Discovery never imports project Python. Projects without `group_data/`, `host_data/` or `tasks/` can use full deployment; the corresponding settings and task lists remain empty. Dynamic inventories that cannot be discovered statically require the pyinfra CLI. Literal disabled-host declarations are respected; an unresolved disabled-host declaration blocks deployment selection. Independent task selection and vault editing require the respective supported toolkit protocols.

The read-only `project-analysis` command starts at the selected deployment
entrypoint, follows literal Python includes recursively (including file-relative
`./` paths), and avoids cycles and external files. It reports direct literal
`host.data` references separately from conservative module-level alias
inferences. Unresolved computed keys, dynamic or missing includes, and source
parse failures are reported without executing code. Overview displays the
analysis, Settings shows matching configuration references, and the task picker
shows literal includes. Missing references do not prove that a setting is unused;
runtime dependencies and arbitrary aliases are not resolved. Results never
authorize independent deployment.

Deployment results also contain a structured advisory `analysis` object with
return-code status, recognized failure categories and explicitly reported
numeric change counters. Unknown output is not interpreted as zero changes.
Raw deployment output is not sent to the model by this analyzer.


## Graphical acceptance checks

Build and install from the integrated branch using the Makefile commands above.
Use a disposable project with an explicitly isolated target; do not test
deployment against a personal or production system.

- Open an independent project with custom inventory and deployment filenames.
  Switch to another project, reopen the first, and restart Manager to verify
  the correct entrypoints are restored.
- Confirm a project without data directories or task includes can still preview
  a full deployment. Dynamic inventory warnings must appear when selection is
  unavailable.
- Check Overview, Settings and Deploy for recursive literal includes, observed
  and inferred references, and read-only unsupported settings. Save an ordinary
  literal, repeat without changes, and verify unrelated files remain untouched.
- With no local model configured, verify ordinary discovery, settings and preview
  remain usable. With a trusted local model configured, generate and refresh
  a project summary and cancel an inference. Confirm previously displayed
  deployment output remains available.
- On the isolated target, preview an intentionally failing operation and inspect
  its exit status and advisory signals. Explicitly request a local AI explanation
  and verify it is separate from the deployment log. Check that applying still
  requires confirmation and that cancellation never implies rollback.
