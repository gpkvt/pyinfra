# Pyinfra Manager (COSMIC desktop app)

<div class="page-intro" markdown>
  <div class="page-intro-copy">
    <span class="page-eyebrow">NATIVE COSMIC DESKTOP APP</span>
    <p class="page-lead">Pyinfra Manager is a native COSMIC desktop front end for pyinfra projects. It delegates deployment to the existing <code>deploy.py</code> entry point and does not duplicate pyinfra task logic.</p>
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
   directly in the path field. A project must contain `deploy.py` and `inventory.py`. The backend is embedded in the executable. Valid paths are remembered for the next launch.
2. Open **Deploy**; the catalog loads automatically. It includes literal includes from
   `deploy.py`, the workstation task loop parsed from that file, and child entrypoints from the Docker and COSMIC dispatchers. Internal helpers and manual utilities are excluded.
3. Open **Settings** to edit discovered host and group data files. The app can
   open a selected file with the desktop's configured editor.
4. Use **Validate configuration** after editing. Validation parses Python
   syntax only; it never imports or executes configuration.
5. Select one or more enabled hosts under **Deploy** and review **Preview (dry-run)** output.
   Applying changes is a separate two-step action.

The Deploy page supports selecting one or more independently supported tasks from a grouped popup picker with an integrated search and immediately visible results. Preview is read-only and apply requires confirmation on Deploy. All configured tasks is the default for a newly opened project; choosing individual tasks switches to partial deployment. Configuration gates and initialization remain in effect. Docker services use the existing dispatcher and configured Docker/Sablier prerequisites. Partial runs exclude cleanup unless explicitly selected, and exclude manual bookmark synchronization; unconfigured services remain gated. The catalog marks supported paths with `selectable`.

Inventory groups are discovered from literal host lists (including host/options
tuples) and the repository's standard production comprehension without executing
inventory Python. Unsupported dynamic declarations are reported. Group selection
updates the same deduplicated enabled-host selection as individual checkboxes.
The responsive host grid renders at most 96 hosts per page, supports hostname
and group filtering, selected-only view and selecting all matching hosts across
pages. Confirmation shows the exact selected names in a bounded scroll area.
The backend validates these explicit names again before deployment.

## Optional project metadata

A project may provide `pyinfra-manager.json` in its root. Keys are discovered setting
IDs (for example `group_data/all.py:mode`), and values may provide `label`,
`group`, `description` and a string array `choices` for text settings.
Metadata cannot expose excluded credential settings or enable computed settings.
Choices are checked before saving. No metadata file is required.

The manager discovers literal task includes without importing project modules.
Generic task groups are derived from their source directories. The overview
reports the number of discovered configuration files.
Projects without the toolkit's partial-deployment protocol run their complete
deployment entrypoint. This preserves project initialization and dependencies.
The vault controls are available only when the project provides the existing
vault helper.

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

Settings discovers literal values in Python files under `group_data/` and `host_data/`. Examples provide defaults; missing or computed settings are not automatically inserted into existing files. Obvious credential names and values are excluded, but heuristic detection cannot identify every possible secret.\n\nSettings uses searchable groups and consistently sized controls. Timezone choices
come from the local IANA timezone database; locale choices come from the
distribution's supported UTF-8 locale list (not just already-generated locales).
If the locale list is unavailable, only C.UTF-8 is offered. Existing values
outside the local catalog are preserved unless explicitly changed. Package lists, VSCodium extensions and Zplug plugins use wrapping editable tags.
Click an entry to edit it or remove it with ×. Add entries with the multiline
input, one entry per line; commas and quotes are literal characters. Changes
are staged until Save changes. Computed or commented lists require the external
editor to preserve source formatting.

Missing files are initialized from tracked `.example` templates without
overwriting existing files. Before opening a file in an external editor, the
backend creates a timestamped mode-`0600` backup under
`$XDG_STATE_HOME/pyinfra-manager/backups` (or
`~/.local/state/pyinfra-manager/backups`). Python syntax validation is
available from the settings page. Configuration is never evaluated by the
editor backend.

Credentials and private keys belong in the encrypted secrets workflow, not
these settings files. The app does not add local configuration or backups to
Git. Deployment output may contain sensitive host details and is kept local.

## Safety model

- Dry-run is the default; applying changes requires an explicit second action.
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

The executable needs installed COSMIC libraries, uv, the Python project
environment and a valid pyinfra-toolkit checkout. Installed files do not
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
scripts and procedural macros. No release executable or downloadable desktop
artifact is produced. Run `make -C apps/pyinfra-manager type-check` locally
for the type check alone; `make manager-check` also runs Clippy and Rust tests.
The root `make check` continues to run the Python repository checks only.

## Page feedback

Navigation uses the native COSMIC navigation model. Pages automatically load read-only information on entry; the overview loads on startup. Backend results stay on the page that initiated the operation; deployment output remains available on Deploy. While an operation runs, navigation remains available but additional operations and checkout changes are blocked. Changing the checkout clears previous results.

## Basic settings editor

Settings exposes a grouped searchable schema for local and workstation settings, including nested booleans, choices, text, numbers and editable string tags. Defaults are shown separately from explicitly configured values; computed settings and commented lists require the external editor. Save changes validates the complete batch before writing changed files with private timestamped backups. Each file is replaced atomically; the two files do not form a single filesystem transaction. External changes to edited values are rejected. Credentials are excluded from the schema.

## Secrets

The Secrets page reports encrypted/plaintext file presence and opens the existing `gpg-vault` helper in COSMIC Terminal for creating or editing the vault. GPG handles passphrases; the manager never reads decrypted values or captures editor output. A launch is not a successful save: reopen the Secrets page after the terminal closes. Existing plaintext files and symlinked vault files are rejected. This initial integration requires `cosmic-term` and retains the helper's private temporary-file workflow; it is not an embedded masked secret editor.

Deploy combines inventory host selection, task selection, preview, confirmation and deployment output in one page. All configured tasks is selected by default for full deployment; add or remove individual tasks in the open picker and select Done to close it. Only deployment entrypoints are shown; internal helpers and manual utilities are excluded. Task availability depends on the target configuration; the backend preserves configuration gates. A checkout change clears cached data and invalidates earlier asynchronous results.


## Experimental local task descriptions

The backend supports an opt-in local inference command. Install a trusted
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
The command times out after 90 seconds and reports unavailable inference without
changing deployment behavior. On the Deploy and Settings pages, Generate missing AI description generates
at most one missing description per click. Cached suggestions are included in
normal search; existing documentation takes precedence. Settings inference uses
only the setting identifier, never its configured value. Real-model quality
has not yet been benchmarked.

Alternative conventional entrypoints are supported: `hosts.py` for inventory,
`deployment.py` or `site.py` for deployment. Standard filenames take precedence;
ambiguous alternatives are rejected. Discovery never imports project Python.

The read-only `project-analysis` backend command reports direct literal
`host.data` references and literal includes. Missing references do not prove
that a setting is unused; dynamic accesses and runtime dependencies are not
resolved. Results do not authorize independent deployment.

Deployment results also contain a structured advisory `analysis` object with
return-code status, recognized failure categories and explicitly reported
numeric change counters. Unknown output is not interpreted as zero changes.
Raw deployment output is not sent to the model by this analyzer.
