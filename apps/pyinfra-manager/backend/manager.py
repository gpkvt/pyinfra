"""Local, non-networked control plane for the Pyinfra Manager desktop app.

The backend never evaluates host configuration. It parses Python syntax only,
keeps real configuration out of Git, and defaults every deployment to dry-run.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
CONFIG_FILES = {
    "local": ("group_data/@local.py.example", "group_data/@local.py"),
    "workstation": ("group_data/workstation.py.example", "group_data/workstation.py"),
}


class ManagerError(Exception):
    """An expected, user-displayable manager error."""


def _safe_config_path(key: str) -> Path:
    if key not in CONFIG_FILES:
        raise ManagerError(f"Unknown configuration file: {key}")
    _, relative = CONFIG_FILES[key]
    group_dir = ROOT / "group_data"
    if group_dir.is_symlink():
        raise ManagerError("Refusing to use a symlinked group_data directory")
    path = ROOT / relative
    if path.is_symlink():
        raise ManagerError(f"Refusing to follow symlink: {relative}")
    if path.parent.resolve() != (ROOT / "group_data").resolve():
        raise ManagerError("Configuration path escaped group_data")
    return path


def ensure_config_files() -> dict[str, str]:
    """Create ignored local files from tracked examples, without overwriting."""
    result = {}
    for key, (example, _) in CONFIG_FILES.items():
        target = _safe_config_path(key)
        if not target.exists():
            source = ROOT / example
            if not source.is_file():
                raise ManagerError(f"Missing example configuration: {example}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            target.chmod(0o600)
        result[key] = str(target)
    return result


def backup_config(key: str) -> str:
    """Create a private, timestamped backup before an external editor is opened."""
    path = _safe_config_path(key)
    if not path.is_file():
        raise ManagerError("Initialize local configuration before editing it")
    state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    backup_dir = state_home / "pyinfra-manager" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{path.name}.{time.time_ns()}.bak"
    shutil.copy2(path, backup)
    backup.chmod(0o600)
    return str(backup)


def read_config(key: str) -> str:
    path = _safe_config_path(key)
    if not path.is_file():
        raise ManagerError(
            f"{path.name} does not exist. Initialize local configuration first."
        )
    return path.read_text(encoding="utf-8")


def validate_config(source: str, filename: str = "<configuration>") -> None:
    """Validate Python syntax without importing or executing the file."""
    try:
        ast.parse(source, filename=filename)
    except SyntaxError as exc:
        raise ManagerError(
            f"Python syntax error at line {exc.lineno}, column {exc.offset}: {exc.msg}"
        ) from exc


def save_config(key: str, source: str) -> bool:
    """Validate and atomically save an allowlisted local config with a backup."""
    validate_config(source, key)
    path = _safe_config_path(key)
    if not path.is_file():
        raise ManagerError("Initialize local configuration before editing it")
    old = path.read_text(encoding="utf-8")
    if old == source:
        return False

    state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    backup_dir = state_home / "pyinfra-manager" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{path.name}.bak"
    if backup.exists():
        raise ManagerError(f"Backup already exists; move it before saving: {backup}")
    shutil.copy2(path, backup)
    backup.chmod(0o600)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(source)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return True


# Only ordinary, explicitly supported scalar settings are editable here.
EDITABLE_SETTINGS = {
    "hostname": str,
    "timezone": str,
    "locale": str,
    "editor": str,
    "visual_editor": str,
    "zsh": bool,
    "tmux": bool,
    "powerline": bool,
}


def edit_scalar_setting(name: str, raw: str) -> bool:
    """Replace one existing literal assignment without rewriting other source."""
    expected = EDITABLE_SETTINGS.get(name)
    if expected is None:
        raise ManagerError("Unsupported structured setting")
    source = read_config("local")
    tree = ast.parse(source)
    matches = [
        node.value for node in tree.body
        if isinstance(node, ast.Assign) and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name
    ]
    if len(matches) != 1 or not isinstance(matches[0], ast.Constant):
        raise ManagerError("Setting is missing or not a unique literal; use the external editor")
    node = matches[0]
    if not isinstance(node.value, expected):
        raise ManagerError("Setting has an unsupported type; use the external editor")
    if expected is bool:
        if raw.lower() not in ("true", "false"):
            raise ManagerError("Enter true or false")
        value = raw.lower() == "true"
    else:
        value = raw
    if value == node.value:
        return False
    # AST offsets count UTF-8 bytes, not Unicode characters.
    lines = source.encode("utf-8").splitlines(keepends=True)
    start = sum(map(len, lines[:node.lineno - 1])) + node.col_offset
    end = sum(map(len, lines[:node.end_lineno - 1])) + node.end_col_offset
    encoded = source.encode("utf-8")
    updated = (encoded[:start] + repr(value).encode("utf-8") + encoded[end:]).decode("utf-8")
    return save_config("local", updated)


def scalar_settings() -> dict[str, object]:
    """Report only supported literal settings; never execute configuration."""
    tree = ast.parse(read_config("local"))
    result = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if (isinstance(target, ast.Name) and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, EDITABLE_SETTINGS.get(target.id, ()))):
                result[target.id] = node.value.value
    return result


def vault_status() -> dict[str, bool]:
    """Report file presence only, never decrypt credentials."""
    encrypted = ROOT / "secrets.json.gpg"
    plaintext = ROOT / "secrets.json"
    if encrypted.is_symlink() or plaintext.is_symlink():
        raise ManagerError("Refusing symlinked vault files")
    return {"encrypted": encrypted.is_file(), "plaintext": plaintext.exists()}


def edit_vault(create: bool = False) -> dict[str, bool]:
    """Launch the existing interactive vault helper in a dedicated terminal."""
    status = vault_status()
    if status["plaintext"]:
        raise ManagerError("Plaintext secrets exist; resolve them before editing the vault")
    if status["encrypted"] == create:
        raise ManagerError("Vault already exists" if create else "Encrypted vault does not exist")
    terminal = shutil.which("cosmic-term")
    if terminal is None:
        raise ManagerError("COSMIC Terminal is required for interactive vault editing")
    helper = ROOT / "files/scripts/gpg-vault"
    if not helper.is_file():
        raise ManagerError("Vault helper is missing")
    # Do not capture terminal output or pass decrypted values through the manager.
    # The terminal is intentionally detached; the manager must not wait for it.
    subprocess.Popen(  # pylint: disable=consider-using-with
        [terminal, "-e", "bash", str(helper), "create" if create else "edit"],
        cwd=ROOT, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {"launched": True}


def _is_include(call: ast.Call) -> bool:
    return (
        isinstance(call.func, ast.Attribute) and call.func.attr == "include"
        or isinstance(call.func, ast.Name) and call.func.id == "include_selected"
    )


def selectable_tasks() -> set[str]:
    """Read the explicit partial-deployment allowlist without evaluating deploy.py."""
    tree = ast.parse((ROOT / "deploy.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "SELECTABLE_TASKS"
            for target in node.targets
        ):
            call = node.value
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                    and call.func.id == "frozenset" and len(call.args) == 1):
                return set(ast.literal_eval(call.args[0]))
    raise ManagerError("Partial deployment allowlist unavailable")


def _literal_includes(tree: ast.AST) -> set[str]:
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not _is_include(node) or not node.args:
            continue
        value = node.args[0]
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            found.add(value.value)
    return found


def _unconditional_includes(tree: ast.Module) -> set[str]:
    """Find literal task includes that are direct top-level statements."""
    found = set()
    for node in tree.body:
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if not _is_include(call):
            continue
        if call.args and isinstance(call.args[0], ast.Constant):
            value = call.args[0].value
            if isinstance(value, str):
                found.add(value)
    return found


def _workstation_task_paths(tree: ast.AST) -> set[str]:
    """Read the dynamic workstation task map directly from deploy.py."""
    paths = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.For) or not isinstance(node.iter, ast.Tuple):
            continue
        for pair in node.iter.elts:
            if not isinstance(pair, ast.Tuple) or len(pair.elts) != 2:
                continue
            feature, task = pair.elts
            if isinstance(feature, ast.Constant) and isinstance(task, ast.Constant):
                if isinstance(feature.value, str) and isinstance(task.value, str):
                    paths.add(f"tasks/workstation/{task.value}")
    return paths


def discover_tasks() -> list[dict[str, object]]:
    """Discover task and implementation modules from the repository tree."""
    source = (ROOT / "deploy.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename="deploy.py")
    all_includes = _literal_includes(tree)
    default_includes = _unconditional_includes(tree)
    workstation_paths = _workstation_task_paths(tree)
    docker_paths = _literal_includes(ast.parse((ROOT / "tasks/docker_container.py").read_text(encoding="utf-8")))
    all_modules = {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tasks").rglob("*.py")
        if path.name != "__init__.py"
    }
    task_paths = all_includes | workstation_paths | all_modules
    core = {
        "tasks/apt.py", "tasks/hosts.py", "tasks/sudo.py",
        "tasks/system.py", "tasks/ssh_keys.py", "tasks/git.py",
        "tasks/fonts.py", "tasks/scripts.py", "tasks/mc.py",
    }
    supported = selectable_tasks()
    tasks = []
    for relative in sorted(task_paths):
        if not relative.startswith("tasks/") or not relative.endswith(".py"):
            continue
        path = ROOT / relative
        if not path.is_file():
            continue
        entrypoint = relative in all_includes or relative in workstation_paths or relative in docker_paths
        if relative in core:
            group = "Core"
        elif relative.startswith("tasks/workstation/"):
            group = "Workstation"
        elif relative.startswith("tasks/docker/"):
            group = "Docker services"
        else:
            group = "Optional"
        tasks.append({
            "path": relative,
            "name": path.stem.replace("_", " ").title(),
            "group": group,
            "included_by_default": relative in default_includes,
            "entrypoint": entrypoint,
            "selectable": relative in supported,
            "description": (ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or "").split("\n\n", 1)[0].replace("\n", " "),
        })
    return tasks


def configured_hosts() -> list[str]:
    """Read enabled hosts from literal inventory declarations without executing Python."""
    tree = ast.parse((ROOT / "inventory.py").read_text(encoding="utf-8"))
    declarations = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"_all_hosts", "disabled_hosts"}:
                    declarations[target.id] = node.value
    hosts = declarations.get("_all_hosts")
    if not isinstance(hosts, ast.Dict) or not all(
        isinstance(key, ast.Constant) and isinstance(key.value, str) for key in hosts.keys
    ):
        raise ManagerError("Could not discover literal _all_hosts in inventory.py")
    try:
        disabled = ast.literal_eval(declarations["disabled_hosts"])
    except (KeyError, ValueError, TypeError) as error:
        raise ManagerError("Could not discover literal disabled_hosts in inventory.py") from error
    if not isinstance(disabled, (set, list, tuple)) or not all(isinstance(item, str) for item in disabled):
        raise ManagerError("disabled_hosts must be a literal collection of host names")
    return [key.value for key in hosts.keys if key.value not in disabled]


def run_deployment(host: str | list[str], apply: bool = False, tasks: list[str] | None = None) -> dict[str, object]:
    """Run one deployment for explicitly selected enabled inventory targets."""
    hosts = [host] if isinstance(host, str) else list(host)
    enabled = configured_hosts()
    if not hosts:
        raise ManagerError("Select at least one enabled inventory host")
    for name in hosts:
        if name not in enabled or any(char in name for char in ",*?[]"):
            raise ManagerError(f"Unknown inventory host or disabled/unsupported target: {name}")
    command = [
        "uv", "run", "pyinfra", "inventory.py", "deploy.py",
        "--diff", "--limit", ",".join(dict.fromkeys(hosts)),
    ]
    if not apply:
        command.insert(5, "--dry")
    env = os.environ.copy()
    env.pop("PYINFRA_TOOLKIT_TASKS", None)
    if tasks is not None:
        if not tasks or not set(tasks) <= selectable_tasks():
            raise ManagerError("Unsupported partial deployment task")
        env["PYINFRA_TOOLKIT_TASKS"] = ",".join(sorted(set(tasks)))
    if apply:
        command.append("-y")
    completed = subprocess.run(
        command,
        env=env,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    return {
        "command": command,
        "dry_run": not apply,
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }


def overview() -> dict[str, object]:
    """Read only checkout metadata; never import inventory or decrypt a vault."""
    return {
        "hosts": configured_hosts(),
        "tasks": len(discover_tasks()),
        "local_config": _safe_config_path("local").is_file(),
        "workstation_config": _safe_config_path("workstation").is_file(),
        "vault": vault_status(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Pyinfra Manager local backend")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("catalog")
    sub.add_parser("overview")
    sub.add_parser("hosts")
    sub.add_parser("vault-status")
    sub.add_parser("vault-edit")
    sub.add_parser("vault-create")
    sub.add_parser("scalar-settings")
    edit = sub.add_parser("edit-setting")
    edit.add_argument("name", choices=EDITABLE_SETTINGS)
    edit.add_argument("value")
    sub.add_parser("init-config")
    backup = sub.add_parser("backup-config")
    backup.add_argument("key", choices=CONFIG_FILES)
    read = sub.add_parser("read-config")
    read.add_argument("key", choices=CONFIG_FILES)
    validate = sub.add_parser("validate-config")
    validate.add_argument("key", choices=CONFIG_FILES)
    validate.add_argument("file", type=Path)
    run = sub.add_parser("run")
    run.add_argument("host", nargs="+", help="Enabled inventory host(s)")
    run.add_argument("--task", action="append", dest="tasks")
    run.add_argument("--apply", action="store_true", help="Apply changes; default is dry-run")
    args = parser.parse_args()

    try:
        if args.action == "catalog":
            result = discover_tasks()
        elif args.action == "overview":
            result = overview()
        elif args.action == "scalar-settings":
            result = scalar_settings()
        elif args.action == "edit-setting":
            result = {"changed": edit_scalar_setting(args.name, args.value)}
        elif args.action == "vault-status":
            result = vault_status()
        elif args.action in ("vault-edit", "vault-create"):
            result = edit_vault(create=args.action == "vault-create")
        elif args.action == "hosts":
            result = configured_hosts()
        elif args.action == "init-config":
            result = ensure_config_files()
        elif args.action == "read-config":
            result = read_config(args.key)
        elif args.action == "backup-config":
            result = {"backup": backup_config(args.key)}
        elif args.action == "validate-config":
            validate_config(args.file.read_text(encoding="utf-8"), args.key)
            result = {"valid": True}
        else:
            result = run_deployment(args.host, args.apply, args.tasks)
        print(result if isinstance(result, str) else json.dumps(result, indent=2))
        return 0 if not isinstance(result, dict) or result.get("returncode", 0) == 0 else 1
    except (ManagerError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
