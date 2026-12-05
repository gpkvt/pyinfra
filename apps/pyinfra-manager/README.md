# Pyinfra Manager

See [the application guide](../../docs/pyinfra-manager.md) for setup, task
discovery, settings, deployment safety, and build instructions. See the
[local AI guide](../../docs/pyinfra-manager.md#optional-local-ai-analysis) for
engine installation, model selection, configuration and troubleshooting.

The COSMIC front end is in `src/`; its local Python backend is in
`backend/manager.py`. The backend can also be used directly from the
repository root:

```bash
uv run python apps/pyinfra-manager/backend/manager.py catalog
uv run python apps/pyinfra-manager/backend/manager.py hosts
uv run python apps/pyinfra-manager/backend/manager.py run @local
```

Deployments are dry-run by default. Pass `--apply` only after reviewing the
preview.

The local AI setup wizard discovers installed GGUF files in the XDG data model directory and supports manually selected paths. Discovery does not activate AI.

## Local application builds

GitHub Actions runs a cached formatting and type check on manager changes,
without building or publishing a desktop executable. The separate Manager full
validation workflow can be run manually to execute Clippy, Rust tests and a
release build; it does not publish an artifact. Install Rust/Cargo and the required COSMIC development libraries,
then run from the repository root:

```bash
make manager-check
make manager
make -C apps/pyinfra-manager install
```

Installation includes the scalable application icon in the hicolor icon theme.

Normal builds and checks use the committed `Cargo.lock` with `--locked`.
Run `make -C apps/pyinfra-manager upgrade` to intentionally update dependencies.

Run `make -C apps/pyinfra-manager help` for all targets and see the
[application guide](../../docs/pyinfra-manager.md#building-locally) for
installation paths, overrides and prerequisites.
