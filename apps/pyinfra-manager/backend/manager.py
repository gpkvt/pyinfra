"""Local, non-networked control plane for the Pyinfra Manager desktop app.

The backend never evaluates host configuration. It parses Python syntax only,
keeps real configuration out of Git, and defaults every deployment to dry-run.
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from zoneinfo import available_timezones

from manager_support import (
    assignment_index, exact_host_limits, failure_advice, initialize_data_file, literal_dependencies, literal_kind, local_description,
    ai_setup_status, ai_setup_test, download_model, save_ai_preferences,
    model_status, project_advice, project_dependencies, readonly_settings, safe_data_directory,
    secret_references, sensitive_setting, single_assignment_value, supported_locales,
)

ROOT = Path(os.environ["PYINFRA_MANAGER_PROJECT"]).resolve() if "PYINFRA_MANAGER_PROJECT" in os.environ else Path(__file__).resolve().parents[3]
CONFIG_FILES = {
    "local": ("group_data/@local.py.example", "group_data/@local.py"),
    "workstation": ("group_data/workstation.py.example", "group_data/workstation.py"),
}


class ManagerError(Exception):
    """An expected, user-displayable manager error."""


def config_files():
    """Discover existing data files and examples without following symlinks."""
    result = {}
    aliases = {relative: key for key, (_, relative) in CONFIG_FILES.items()}
    roots = {ROOT}
    try:
        inventory = project_entrypoints(("inventory",))["inventory"]
    except ManagerError:
        if os.environ.get("PYINFRA_MANAGER_INVENTORY"):
            raise
    else:
        roots.add((ROOT / inventory).parent)
    folders = {root / name for root in roots for name in ("group_data", "host_data")}
    for folder in sorted(folders):
        if not safe_data_directory(ROOT, folder) or not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.is_symlink() or not path.is_file():
                continue
            if path.name.endswith(".py.example"):
                target = path.with_suffix("")
            elif path.suffix == ".py":
                target = path
            else:
                continue
            relative = target.relative_to(ROOT).as_posix()
            key = aliases.get(relative, relative)
            result[key] = (relative + ".example", relative)
    return result


def _safe_config_path(key: str) -> Path:
    entries = config_files() | CONFIG_FILES
    if key not in entries:
        raise ManagerError(f"Unknown configuration file: {key}")
    _, relative = entries[key]
    group_dir = ROOT / Path(relative).parent
    if not safe_data_directory(ROOT, group_dir):
        raise ManagerError("Refusing a symlinked or external data directory")
    path = ROOT / relative
    if path.is_symlink():
        raise ManagerError(f"Refusing to follow symlink: {relative}")
    if not path.resolve().is_relative_to(ROOT):
        raise ManagerError("Configuration path escaped the project")
    return path


def ensure_config_files(only=None) -> dict[str, str]:
    """Create missing data files from examples, optionally for one selected file."""
    result = {}
    entries = config_files()
    if only is not None and only not in entries:
        raise ManagerError("Unknown configuration file")
    for key, (example, _) in entries.items():
        if only is not None and only != key:
            continue
        target = _safe_config_path(key)
        if not target.exists():
            source = ROOT / example
            if source.is_symlink() or not source.is_file():
                raise ManagerError(f"Missing example configuration: {example}")
            target.parent.mkdir(parents=True, exist_ok=True)
            initialize_data_file(source, target)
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

    backup_config(key)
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



def discover_literal_settings(source, scope):
    """Walk unique literal assignments and dictionaries, preserving source paths."""
    tree = ast.parse(source)
    result = {}

    def visit(path, node):
        if sensitive_setting(path):
            return
        if isinstance(node, ast.Dict):
            if not all(isinstance(key, ast.Constant) and isinstance(key.value, str)
                       and re.fullmatch(r"[a-zA-Z0-9_@-]+", key.value) for key in node.keys):
                return
            keys = [key.value for key in node.keys]
            if len(keys) != len(set(keys)):
                return
            for key, child in zip(keys, node.values):
                visit(f"{path}.{key}", child)
            return
        try:
            value = ast.literal_eval(node)
        except (ValueError, TypeError):
            return
        kind = literal_kind(value)
        if kind is None:
            return
        if isinstance(node, ast.List) and "#" in ast.get_source_segment(source, node):
            return
        description = source.splitlines()[node.end_lineno - 1][node.end_col_offset:].strip()
        if not description.startswith("#"):
            description = ""
        result[path] = {
            "id": f"{scope}:{path}", "scope": scope, "path": path,
            "label": path.replace("_", " "), "group": scope + " / " + path.split(".")[0],
            "kind": kind, "default": value, "choices": [],
            "description": description.lstrip("# ").strip(),
        }
        if kind == "integer":
            result[path]["signed"] = True

    for name, statements in assignment_index(tree).items():
        try:
            node = single_assignment_value(statements)
        except ValueError:
            continue
        visit(name, node)
    return result


def settings_schema():
    """Infer settings from actual data and example files; examples supply defaults."""
    result = []
    for scope, (example, _) in config_files().items():
        path = _safe_config_path(scope)
        template = ROOT / example
        defaults = discover_literal_settings(template.read_text(encoding="utf-8"), scope) if template.is_file() and not template.is_symlink() else {}
        current = discover_literal_settings(path.read_text(encoding="utf-8"), scope) if path.is_file() else {}
        for name, spec in current.items():
            if name in defaults and defaults[name]["kind"] == spec["kind"]:
                spec["default"] = defaults[name]["default"]
                spec["description"] = spec["description"] or defaults[name]["description"]
        # Do not infer missing settings inside existing files: adding them could enable
        # features or override inherited data. Examples remain visible for absent files.
        result.extend((current if path.is_file() else defaults).values())
    return result



def system_choices(spec):
    """Provide local system choices for the two system-backed fields."""
    if spec["scope"] in CONFIG_FILES and spec["path"] == "timezone":
        return sorted(available_timezones())
    if spec["scope"] in CONFIG_FILES and spec["path"] == "locale":
        return supported_locales()
    return spec.get("choices") or None


def setting_node(tree, path):
    """Locate a unique assignment and literal dictionary path without evaluating code."""
    name, *keys = path.split(".")
    matches = assignment_index(tree).get(name, [])
    if not matches:
        return None
    try:
        node = single_assignment_value(matches)
    except ValueError as error:
        raise ManagerError(f"{error}; use the external editor") from error
    for key in keys:
        if not isinstance(node, ast.Dict) or any(
            not isinstance(item, ast.Constant) or not isinstance(item.value, str)
            for item in node.keys
        ):
            raise ManagerError("Computed mapping; use the external editor")
        matches = [value for item, value in zip(node.keys, node.values) if item.value == key]
        if len(matches) > 1:
            raise ManagerError("Duplicate mapping key; use the external editor")
        if not matches:
            return None
        node = matches[0]
    return node


def setting_value(spec, value):
    """Validate a typed, non-secret setting without coercing arbitrary input."""
    kind = spec["kind"]
    if value is None and spec["default"] is None:
        return value
    valid = (
        (kind == "boolean" and isinstance(value, bool))
        or (kind == "integer" and isinstance(value, int) and not isinstance(value, bool) and (spec.get("signed", False) or value >= 0))
        or (kind == "number" and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value))
        or (kind == "text" and literal_kind(value) == "text")
        or (kind == "choice" and value in spec["choices"])
        or (kind == "list" and literal_kind(value) == "list")
    )
    if not valid:
        raise ManagerError(f"Invalid value for {spec['label']}")
    return value


def setting_catalog():
    """Expose typed settings and clearly distinguish absent or computed values."""
    trees = {}
    for scope in config_files():
        path = _safe_config_path(scope)
        trees[scope] = ast.parse(read_config(scope)) if path.is_file() else None
    result = []
    for spec in settings_schema():
        tree = trees[spec["scope"]]
        row = dict(spec, value=spec["default"], present=False, editable=tree is not None)
        if tree is not None:
            try:
                node = setting_node(tree, spec["path"])
                if node is not None:
                    row["present"] = True
                    row["value"] = setting_value(spec, ast.literal_eval(node))
            except (ManagerError, ValueError, TypeError):
                row.update(editable=False, value=None, present=True)
        choices = system_choices(spec)
        if choices is not None:
            row.update(kind="choice", choices=choices)
            if row["value"] is not None and row["value"] not in choices:
                row["description"] += " Current value is not in the local catalog."
        result.append(row)
    for scope, tree in trees.items():
        if tree is not None:
            editable_paths = {row["path"] for row in result if row["scope"] == scope}
            result.extend(readonly_settings(tree, scope, editable_paths))
    return result


def replace_setting(source, spec, value):
    """Replace or insert one literal, preserving untouched source bytes."""
    tree = ast.parse(source)
    path = spec["path"]
    node = setting_node(tree, path)
    if node is not None:
        try:
            old = setting_value(spec, ast.literal_eval(node))
        except (ValueError, TypeError) as error:
            raise ManagerError("Computed setting; use the external editor") from error
        if old == value:
            return source
        if isinstance(node, ast.List) and node.elts and any(
            "#" in line for line in ast.get_source_segment(source, node).splitlines()
        ):
            raise ManagerError("Commented list; use the external editor to preserve comments")
        return replace_node(source, node, repr(value))
    if value == spec["default"]:
        return source
    parts = path.split(".")
    pending = value
    while len(parts) > 1:
        key = parts.pop()
        parent = setting_node(tree, ".".join(parts))
        if parent is not None:
            if not isinstance(parent, ast.Dict):
                raise ManagerError("Computed mapping; use the external editor")
            # Insert before the first key (or closing brace for an empty mapping),
            # retaining all existing comments, whitespace and expressions.
            if parent.keys:
                first = parent.keys[0]
                return insert_at(source, first.lineno, first.col_offset, f"{key!r}: {pending!r}, ")
            return insert_at(source, parent.end_lineno, parent.end_col_offset - 1, f"{key!r}: {pending!r}")
        pending = {key: pending}
    return source.rstrip("\n") + f"\n{parts[0]} = {pending!r}\n"


def insert_at(source, line, column, value):
    encoded = source.encode("utf-8")
    offset = sum(map(len, encoded.splitlines(keepends=True)[:line - 1])) + column
    return (encoded[:offset] + value.encode("utf-8") + encoded[offset:]).decode("utf-8")


def replace_node(source, node, replacement):
    encoded = source.encode("utf-8")
    lines = encoded.splitlines(keepends=True)
    start = sum(map(len, lines[:node.lineno - 1])) + node.col_offset
    end = sum(map(len, lines[:node.end_lineno - 1])) + node.end_col_offset
    return (encoded[:start] + replacement.encode("utf-8") + encoded[end:]).decode("utf-8")


def save_settings(changes):
    """Validate the entire requested batch before writing each changed file."""
    if not isinstance(changes, list):
        raise ManagerError("Expected a list of setting edits")
    schema = {spec["id"]: spec for spec in settings_schema()}
    sources = {}
    originals = {}
    seen = set()
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"id", "value", "expected", "present"}:
            raise ManagerError("Invalid setting edit")
        ident = change["id"]
        if not isinstance(ident, str) or ident not in schema or ident in seen:
            raise ManagerError("Unknown, duplicate or externally changed setting")
        seen.add(ident)
        spec = schema[ident]
        scope = spec["scope"]
        if scope not in sources:
            sources[scope] = originals[scope] = read_config(scope)
        node = setting_node(ast.parse(originals[scope]), spec["path"])
        actual = spec["default"] if node is None else setting_value(spec, ast.literal_eval(node))
        if actual != change["expected"] or (node is not None) != change["present"]:
            raise ManagerError("Configuration changed externally; reload settings")
        value = setting_value(spec, change["value"])
        choices = system_choices(spec)
        if choices is not None and value != actual and value is not None and value not in choices:
            raise ManagerError(f"Choose a supported {spec['label']} from the local catalog")
        sources[scope] = replace_setting(sources[scope], spec, value)
    for scope, source in sources.items():
        validate_config(source, scope)
        if read_config(scope) != originals[scope]:
            raise ManagerError("Configuration changed externally; reload settings")
    changed = False
    for scope, source in sources.items():
        changed = save_config(scope, source) or changed
    return changed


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
    if not helper.is_file() or not helper.resolve().is_relative_to(ROOT):
        raise ManagerError("Vault helper is missing or outside the project")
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


def project_entrypoints(roles=("inventory", "deployment")):
    """Find conventional or uniquely named Python entrypoints without importing them."""
    result = {}
    for role, names in (("inventory", ("inventory.py", "hosts.py")),
                        ("deployment", ("deploy.py", "deployment.py", "site.py"))):
        if role not in roles:
            continue
        override = os.environ.get(f"PYINFRA_MANAGER_{role.upper()}")
        if override:
            path = ROOT / override
            if path.suffix != ".py" or not path.is_file() or not path.resolve().is_relative_to(ROOT):
                raise ManagerError(f"Invalid {role} entrypoint: choose a Python file inside the project")
            result[role] = path.resolve().relative_to(ROOT).as_posix()
            continue
        candidates = [name for name in names if (ROOT / name).is_file()
                      and (ROOT / name).resolve().is_relative_to(ROOT)]
        if names[0] in candidates:
            result[role] = names[0]
        elif len(candidates) == 1:
            result[role] = candidates[0]
        else:
            raise ManagerError(f"Missing or ambiguous {role} entrypoint")
    return result


def toolkit_task_support():
    """Recognize the toolkit's explicit task-selection protocol without importing it."""
    tree = ast.parse((ROOT / project_entrypoints(("deployment",))["deployment"]).read_text(encoding="utf-8"))
    return (any(isinstance(node, ast.FunctionDef) and node.name == "include_selected" for node in tree.body)
            and any(isinstance(node, ast.Constant) and node.value == "PYINFRA_TOOLKIT_TASKS" for node in ast.walk(tree)))


def selectable_tasks() -> set[str]:
    """Inspect literal entrypoints and known toolkit dispatchers without running code."""
    tree = ast.parse((ROOT / project_entrypoints(("deployment",))["deployment"]).read_text(encoding="utf-8"))
    paths = _literal_includes(tree)
    if toolkit_task_support():
        paths.update(_workstation_task_paths(tree))
        for relative in ("tasks/docker_container.py", "tasks/workstation/cosmic/deploy.py"):
            path = ROOT / relative
            if path.is_file() and path.resolve().is_relative_to(ROOT):
                paths.update(_literal_includes(ast.parse(path.read_text(encoding="utf-8"))))
    return paths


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
    deployment = project_entrypoints(("deployment",))["deployment"]
    source = (ROOT / deployment).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=deployment)
    toolkit = toolkit_task_support()
    if toolkit:
        default_includes = _unconditional_includes(tree)
        task_paths = selectable_tasks()
    else:
        top_level = ast.Module(body=[node for node in tree.body if isinstance(node, ast.Expr)], type_ignores=[])
        default_includes, _ = literal_dependencies(ROOT, deployment, top_level, False)
        graph = project_dependencies(ROOT, {deployment})["includes"]
        task_paths = {child for children in graph.values() for child in children} - {deployment}
    tasks = []
    for relative in sorted(task_paths):
        if not relative.endswith(".py") or Path(relative).is_absolute() or ".." in Path(relative).parts:
            continue
        path = ROOT / relative
        if not path.is_file() or not path.resolve().is_relative_to(ROOT):
            continue
        group = Path(relative).parent.as_posix()
        if group == ".":
            group = "Deployment"
        try:
            description = (ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or "").split("\n\n", 1)[0].replace("\n", " ")
        except (OSError, UnicodeError, SyntaxError):
            description = "Source could not be parsed"
        tasks.append({
            "path": relative,
            "name": path.stem.replace("_", " ").title(),
            "group": group,
            "included_by_default": relative in default_includes,
            "entrypoint": True,
            "selectable": toolkit,
            "description": description,
        })
    return tasks


def inventory_targets() -> dict[str, object]:
    """Discover enabled hosts and supported inventory groups without executing Python."""
    tree = ast.parse((ROOT / project_entrypoints(("inventory",))["inventory"]).read_text(encoding="utf-8"))
    declarations = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    declarations[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            declarations[node.target.id] = node.value
    hosts = declarations.get("_all_hosts")
    if hosts is None:
        groups = {}
        warnings = []
        for name, node in declarations.items():
            if name.startswith("_") or name == "disabled_hosts":
                continue
            if not isinstance(node, (ast.List, ast.Tuple)):
                if isinstance(node, (ast.Call, ast.ListComp, ast.BinOp, ast.Name)):
                    warnings.append(f"Unsupported inventory group or assignment: {name}")
                continue
            members = []
            for item in node.elts:
                if isinstance(item, ast.Tuple) and len(item.elts) == 2:
                    item = item.elts[0]
                if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
                    warnings.append(f"Unsupported inventory group: {name}")
                    break
                members.append(item.value)
            else:
                groups[name] = list(dict.fromkeys(members))
        if "disabled_hosts" in declarations:
            try:
                disabled = ast.literal_eval(declarations["disabled_hosts"])
            except (ValueError, TypeError):
                disabled = None
            if not isinstance(disabled, (set, list, tuple)) or not all(isinstance(item, str) for item in disabled):
                warnings.append("Cannot verify disabled hosts; deployment selection unavailable.")
                return {"hosts": [], "groups": {}, "warnings": warnings}
            groups = {name: [host for host in members if host not in disabled] for name, members in groups.items()}
        enabled = list(dict.fromkeys(host for members in groups.values() for host in members))
        if not enabled:
            warnings.append("No statically discoverable hosts; dynamic inventory requires the pyinfra CLI.")
        return {"hosts": enabled, "groups": groups, "warnings": warnings}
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
    known = {key.value for key in hosts.keys}
    enabled = [key.value for key in hosts.keys if key.value not in disabled]
    enabled_set = set(enabled)
    groups = {}
    warnings = []
    for name, node in declarations.items():
        if name.startswith("_") or name == "disabled_hosts":
            continue
        if name == "production" and is_production_group(node):
            groups[name] = enabled
            continue
        if isinstance(node, (ast.List, ast.Tuple)):
            members = []
            for item in node.elts:
                if isinstance(item, ast.Tuple) and len(item.elts) == 2:
                    item = item.elts[0]
                if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
                    break
                members.append(item.value)
            else:
                if set(members) <= known:
                    groups[name] = list(dict.fromkeys(member for member in members if member in enabled_set))
                    continue
        if isinstance(node, (ast.List, ast.Tuple, ast.ListComp, ast.Call, ast.BinOp, ast.Name)):
            warnings.append(f"Unsupported inventory group or assignment: {name}")
    return {"hosts": enabled, "groups": groups, "warnings": warnings}


def is_production_group(node):
    """Recognize the repository's exact enabled-host comprehension."""
    expected = ast.parse(
        "[(hostname, options) for hostname, options in _all_hosts.items() "
        "if hostname not in disabled_hosts]", mode="eval",
    ).body
    return ast.dump(node) == ast.dump(expected)


def configured_hosts() -> list[str]:
    """Retain the existing host-only backend API."""
    return inventory_targets()["hosts"]


def deployment_analysis(stdout, stderr, returncode, dry_run):
    """Classify deployment output without retaining arbitrary log lines."""
    signals = {
        "connection": r"connection refused|connection timed out|could not connect",
        "authentication": r"permission denied|authentication failed|sudo:.*password",
        "network": r"temporary failure in name resolution|could not resolve|network is unreachable",
        "package_lock": r"could not get lock|unable to acquire.*lock",
        "timeout": r"timed out|timeout expired",
    }
    combined = stdout + "\n" + stderr
    matches = [name for name, pattern in signals.items()
               if re.search(pattern, combined, re.IGNORECASE)]
    changes = []
    for line in combined.splitlines():
        # Parse only numeric counters from the operation summary.
        match = re.fullmatch(r"\s*(?:\S+\s+)?(?:would change|changed)\s*[:=]\s*(\d+)\s*", line, re.IGNORECASE)
        if match:
            changes.append(int(match.group(1)))
    return {
        "mode": "preview" if dry_run else "apply",
        "successful": returncode == 0,
        "failure_signals": matches,
        "reported_change_counts": changes,
        "limitations": "Pattern-based advisory analysis; absence of signals does not establish safety.",
    }


def run_deployment(host: str | list[str], apply: bool = False, tasks: list[str] | None = None) -> dict[str, object]:
    """Run one deployment for explicitly selected enabled inventory targets."""
    hosts = [host] if isinstance(host, str) else list(host)
    enabled = configured_hosts()
    if not hosts:
        raise ManagerError("Select at least one enabled inventory host")
    for name in hosts:
        if name not in enabled or any(char in name for char in ",*?[]"):
            raise ManagerError(f"Unknown inventory host or disabled/unsupported target: {name}")
    runner = ["uv", "run", "pyinfra"] if (ROOT / "pyproject.toml").is_file() and shutil.which("uv") else ["pyinfra"]
    entrypoints = project_entrypoints()
    command = runner + [entrypoints["inventory"], entrypoints["deployment"], "--diff"]
    try:
        command.extend(exact_host_limits(ROOT, entrypoints["inventory"], hosts))
    except ValueError as error:
        raise ManagerError(str(error)) from error
    if not apply:
        command.append("--dry")
    env = os.environ.copy()
    env.pop("PYINFRA_TOOLKIT_TASKS", None)
    if tasks is not None:
        if not tasks or not set(tasks) <= selectable_tasks():
            raise ManagerError("Unsupported partial deployment task")
        if not toolkit_task_support():
            raise ManagerError("This project does not support independent task execution; choose all configured tasks")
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
        "analysis": deployment_analysis(completed.stdout, completed.stderr, completed.returncode, not apply),
    }


def overview() -> dict[str, object]:
    """Read only checkout metadata; never import inventory or decrypt a vault."""
    return {
        "hosts": configured_hosts(),
        "tasks": len(discover_tasks()),
        "config_files": sum(_safe_config_path(key).is_file() for key in config_files()),
        "vault": vault_status(),
    }



def describe_task(relative):
    """Analyze only a task discovered by the static catalog."""
    if relative not in {task["path"] for task in discover_tasks()}:
        raise ManagerError("Unknown task")
    path = ROOT / relative
    if not path.resolve().is_relative_to(ROOT) or not path.is_file():
        raise ManagerError("Invalid task path")
    return local_description(path.read_text(encoding="utf-8"))


def project_analysis():
    """Report entrypoint and recursively reachable static references."""
    entrypoint = project_entrypoints(("deployment",))["deployment"]
    toolkit = toolkit_task_support()
    seeds = {entrypoint}
    if toolkit:
        seeds.update(selectable_tasks())
    return project_dependencies(ROOT, seeds, toolkit)


def description_catalog(kind, cache_only=True, report_status=False):
    """Enrich presentation fields only; never use inference for validation."""
    if kind == "tasks":
        rows = discover_tasks()
    elif kind == "settings":
        rows = setting_catalog()
    else:
        raise ManagerError("Unknown description catalog")
    remaining = 1 if not cache_only else 0
    status = "complete"
    for row in rows:
        if row["description"]:
            continue
        if kind == "tasks":
            source = (ROOT / row["path"]).read_text(encoding="utf-8")
            subject = "task"
        else:
            # Never include actual configuration values or source comments.
            source = row["path"]
            if not all(part.isidentifier() for part in source.split(".")):
                continue
            subject = "configuration setting"
        result = local_description(source, subject=subject, cache_only=True)
        if result["status"] == "not-cached" and remaining:
            remaining -= 1
            result = local_description(source, subject=subject)
            if report_status:
                return {"description_catalog": True, "status": result["status"]}
        if result["description"]:
            row["description"] = "AI suggestion: " + result["description"]
            status = "cached"
        elif report_status and result["status"] != "not-cached":
            return {"description_catalog": True, "status": result["status"]}
    return {"description_catalog": True, "status": status} if report_status else rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Pyinfra Manager local backend")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("catalog")
    enrich = sub.add_parser("description-catalog")
    enrich.add_argument("kind", choices=("tasks", "settings"))
    enrich.add_argument("--generate", action="store_true")
    generate = sub.add_parser("generate-description")
    generate.add_argument("kind", choices=("tasks", "settings"))
    describe = sub.add_parser("describe-task")
    describe.add_argument("path")
    sub.add_parser("overview")
    sub.add_parser("project-analysis")
    sub.add_parser("model-status")
    sub.add_parser("ai-setup-status")
    sub.add_parser("ai-setup-download")
    for action in ("ai-setup-test", "ai-setup-save"):
        setup = sub.add_parser(action)
        setup.add_argument("model")
    advice = sub.add_parser("project-advice")
    advice.add_argument("--refresh", action="store_true")
    explain = sub.add_parser("explain-deployment")
    explain.add_argument("analysis")
    explain.add_argument("--refresh", action="store_true")
    sub.add_parser("hosts")
    sub.add_parser("targets")
    sub.add_parser("vault-status")
    sub.add_parser("vault-capabilities")
    sub.add_parser("vault-edit")
    sub.add_parser("vault-create")
    sub.add_parser("scalar-settings")
    sub.add_parser("settings-catalog")
    sub.add_parser("config-files")
    sub.add_parser("validate-all-config")
    batch = sub.add_parser("save-settings")
    batch.add_argument("changes")
    edit = sub.add_parser("edit-setting")
    edit.add_argument("name", choices=EDITABLE_SETTINGS)
    edit.add_argument("value")
    initialize = sub.add_parser("init-config")
    initialize.add_argument("--key")
    backup = sub.add_parser("backup-config")
    backup.add_argument("key")
    read = sub.add_parser("read-config")
    read.add_argument("key")
    validate = sub.add_parser("validate-config")
    validate.add_argument("key")
    validate.add_argument("file", type=Path)
    run = sub.add_parser("run")
    run.add_argument("host", nargs="+", help="Enabled inventory host(s)")
    run.add_argument("--task", action="append", dest="tasks")
    run.add_argument("--apply", action="store_true", help="Apply changes; default is dry-run")
    args = parser.parse_args()

    try:
        if args.action == "catalog":
            result = description_catalog("tasks")
        elif args.action == "description-catalog":
            result = description_catalog(args.kind, cache_only=not args.generate)
        elif args.action == "generate-description":
            result = description_catalog(args.kind, cache_only=False, report_status=True)
        elif args.action == "describe-task":
            result = describe_task(args.path)
        elif args.action == "project-analysis":
            result = project_analysis()
        elif args.action == "model-status":
            result = model_status()
        elif args.action == "ai-setup-status":
            result = ai_setup_status()
        elif args.action == "ai-setup-download":
            result = download_model()
        elif args.action == "ai-setup-test":
            result = ai_setup_test(args.model)
        elif args.action == "ai-setup-save":
            result = save_ai_preferences(args.model)
        elif args.action == "project-advice":
            result = project_advice(ROOT, project_analysis(), refresh=args.refresh)
        elif args.action == "explain-deployment":
            result = failure_advice(json.loads(args.analysis), refresh=args.refresh)
        elif args.action == "overview":
            result = overview()
        elif args.action == "config-files":
            result = config_files()
        elif args.action == "validate-all-config":
            for key in config_files():
                path = _safe_config_path(key)
                if path.is_file():
                    validate_config(read_config(key), key)
            result = {"valid": True}
        elif args.action == "settings-catalog":
            result = description_catalog("settings")
        elif args.action == "save-settings":
            result = {"changed": save_settings(json.loads(args.changes))}
        elif args.action == "scalar-settings":
            result = scalar_settings()
        elif args.action == "edit-setting":
            result = {"changed": edit_scalar_setting(args.name, args.value)}
        elif args.action == "vault-status":
            result = vault_status()
        elif args.action == "vault-capabilities":
            helper = ROOT / "files/scripts/gpg-vault"
            result = dict(vault_status(), supported=helper.is_file() and helper.resolve().is_relative_to(ROOT),
                          discovery=secret_references(ROOT))
        elif args.action in ("vault-edit", "vault-create"):
            result = edit_vault(create=args.action == "vault-create")
        elif args.action == "targets":
            result = inventory_targets()
        elif args.action == "hosts":
            result = configured_hosts()
        elif args.action == "init-config":
            result = ensure_config_files(args.key)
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
    except (ManagerError, OSError, ValueError, SyntaxError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
