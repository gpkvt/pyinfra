#!/usr/bin/env python3
"""Preview or import portable VSCodium user settings and extensions."""

import argparse
import ast
import json
import os
import pprint
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# Match strings before comments so URLs and escaped quotes remain intact.
JSONC_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/')
TRAILING_COMMA = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])')
EXTENSION = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_.-]+")
PORTABLE = (
    "editor.", "workbench.", "window.", "files.", "search.", "diffEditor.",
    "explorer.", "breadcrumbs.", "outline.", "problems.", "scm.", "git.",
    "terminal.integrated.", "telemetry.", "extensions.", "update.",
    "accessibility.", "debug.", "notebook.", "chat.",
)
PRIVATE = re.compile(
    r"password|secret|token|credential|api.?key|auth|proxy|account|"
    r"machine.?id|session.?id|history|recent|last.?used|timestamp|"
    r"migration|experiment|storage|environment|(?:^|[.])env(?:[.]|$)|"
    r"path|directory|executable|command|shell|profile|endpoint|url|uri",
    re.IGNORECASE,
)
PRIVATE_VALUE = re.compile(
    r"https?://|ssh://|file:|/home/|/Users/|/tmp/|/mnt/|/run/|"
    r"^[/~]|[A-Za-z]:[\\/]|BEGIN .*PRIVATE KEY|"
    r"(?:Bearer\s+|sk-[A-Za-z0-9]|gh[pousr]_[A-Za-z0-9])",
    re.IGNORECASE,
)


def parse_settings(source):
    """Read JSONC without accepting duplicate keys or nonfinite numbers."""
    cleaned = JSONC_TOKEN.sub(
        lambda match: match.group() if match.group().startswith('"') else " ",
        source.lstrip("\ufeff"),
    )
    cleaned = TRAILING_COMMA.sub(
        lambda match: "" if match.group() == "," else match.group(), cleaned
    )
    result = json.loads(cleaned, object_pairs_hook=unique_object)
    if not isinstance(result, dict):
        raise ValueError("VSCodium settings must be a JSON object")
    json.dumps(result, allow_nan=False)
    return result


def unique_object(pairs):
    """Reject ambiguous JSON object keys."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON setting key")
        result[key] = value
    return result


def portable_value(value):
    """Conservatively reject sensitive nested keys and nonportable strings."""
    if isinstance(value, dict):
        return all(not PRIVATE.search(key) and portable_value(item)
                   for key, item in value.items())
    if isinstance(value, list):
        return all(portable_value(item) for item in value)
    return not isinstance(value, str) or not PRIVATE_VALUE.search(value)


def portable_settings(settings):
    """Select known user preference families and language overrides."""
    return {
        key: value for key, value in settings.items()
        if (key.startswith(PORTABLE) or re.fullmatch(r"(?:\[[\w+-]+\])+", key))
        and not PRIVATE.search(key) and portable_value(value)
    }


def repository_root():
    """Find a checkout from the current directory or installed script."""
    for root in (Path.cwd(), *Path.cwd().parents, *Path(__file__).resolve().parents,
                 Path.home() / "pyinfra"):
        if (root / "group_data").is_dir() and (root / "deploy.py").is_file():
            return root
    return Path.cwd()


def installed_extensions():
    """Read the default VSCodium profile's installed extension IDs."""
    output = subprocess.run(
        ["codium", "--list-extensions"], check=True, capture_output=True,
        text=True, timeout=60,
    ).stdout
    extensions = {line.strip().lower() for line in output.splitlines() if line.strip()}
    if not all(EXTENSION.fullmatch(item) for item in extensions):
        raise ValueError("Unexpected VSCodium extension listing")
    return sorted(extensions)


def update_inventory(source, extensions, settings):
    """Update a literal mapping without executing inventory or other assignments."""
    tree = ast.parse(source)
    matches = [
        node for node in tree.body if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "vscodium"
                for target in node.targets)
    ]
    if len(matches) > 1:
        raise ValueError("Duplicate vscodium assignment")
    current = {}
    if matches:
        node = matches[0]
        if len(node.targets) != 1:
            raise ValueError("vscodium must be a standalone literal assignment")
        current = ast.literal_eval(node.value)
        if not isinstance(current, dict):
            raise ValueError("vscodium must be a literal dictionary")
    previous = current.get("settings", {})
    if not isinstance(previous, dict):
        raise ValueError("vscodium.settings must be a dictionary")
    # Keep explicitly configured values not safe to import automatically.
    updated = {**current, "extensions": extensions,
               "settings": {**previous, **settings}}
    if matches and updated == current:
        return source
    assignment = "vscodium = " + pprint.pformat(updated, sort_dicts=False)
    if not matches:
        return source.rstrip("\n") + "\n\n" + assignment + "\n"
    lines = source.splitlines(keepends=True)
    # Preserve any trailing inline comment and refuse other same-line statements.
    last = lines[node.end_lineno - 1]
    suffix = last.encode("utf-8")[node.end_col_offset:].decode("utf-8")
    if suffix.strip() and not suffix.lstrip().startswith("#"):
        raise ValueError("Unexpected statement following vscodium assignment")
    lines[node.lineno - 1:node.end_lineno] = [assignment + (suffix or "\n")]
    return "".join(lines)


def atomic_write(path, original, updated):
    """Replace only changed regular files, preserving mode and ownership."""
    if original == updated:
        return
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Refusing nonregular destination")
    current = path.read_bytes() if path.exists() else None
    if current != original:
        raise ValueError("Destination changed during synchronization")
    metadata = path.stat() if current is not None else None
    if metadata and metadata.st_uid != os.getuid():
        raise ValueError("Destination must belong to the current user")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".pyinfra-vscodium-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            if metadata:
                if os.fstat(stream.fileno()).st_gid != metadata.st_gid:
                    os.fchown(stream.fileno(), -1, metadata.st_gid)
                os.fchmod(stream.fileno(), metadata.st_mode & 0o777)
            stream.write(updated)
        if path.is_symlink() or (path.read_bytes() if path.exists() else None) != original:
            raise ValueError("Destination changed during synchronization")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def reconcile(path, desired, apply=False):
    """Merge managed keys; compare semantically before writing anything."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Refusing nonregular VSCodium settings file")
    original = path.read_bytes() if path.exists() else None
    current = parse_settings(original.decode("utf-8")) if original is not None else {}
    merged = {**current, **desired}
    if merged == current:
        return False
    if apply:
        updated = (json.dumps(merged, ensure_ascii=False, indent=4, allow_nan=False)
                   + "\n").encode("utf-8")
        atomic_write(path, original, updated)
    return True


def editor_running():
    """Check for this user's VSCodium process."""
    result = subprocess.run(
        ["pgrep", "-u", str(os.getuid()), "-x", "codium"], check=False,
        capture_output=True, timeout=10,
    )
    if result.returncode not in (0, 1):
        raise ValueError("Could not check whether VSCodium is running")
    return result.returncode == 0


def main(argv=None):
    """Preview by default; internal reconcile mode is used by deployment."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("local", "workstation"), default="local")
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--settings-file", type=Path)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--reconcile", choices=("check", "apply"), help=argparse.SUPPRESS)
    parser.add_argument("--desired", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        settings_file = args.settings_file or (
            Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
            / "VSCodium/User/settings.json"
        )
        if args.reconcile:
            desired = parse_settings(args.desired)
            changed = reconcile(settings_file, desired, apply=args.reconcile == "apply")
            print("drift" if changed else "unchanged")
            return
        if os.getuid() == 0:
            raise ValueError("Run synchronization as the desktop user, not root")
        if editor_running():
            print("Warning: VSCodium is running; close it to capture saved settings.",
                  file=sys.stderr)
        inventory = args.inventory or repository_root() / "group_data" / (
            "@local.py" if args.target == "local" else "workstation.py"
        )
        if inventory.is_symlink() or not inventory.is_file():
            raise ValueError("Inventory must be an existing regular file")
        original = inventory.read_bytes()
        settings = parse_settings(settings_file.read_text(encoding="utf-8"))
        selected = portable_settings(settings)
        extensions = installed_extensions()
        updated = update_inventory(original.decode("utf-8"), extensions, selected).encode("utf-8")
        if updated == original:
            print("No changes.")
        elif args.write:
            atomic_write(inventory, original, updated)
            print(f"Updated {inventory}; VSCodium was not changed.")
        else:
            print(f"Preview: {len(extensions)} extensions, {len(selected)} settings; "
                  f"{len(settings) - len(selected)} settings excluded.")
            print("Preview only; pass --write to apply.")
    except (OSError, ValueError, TypeError, SyntaxError, subprocess.SubprocessError):
        # Do not include raw settings, CLI output or command arguments in errors.
        parser.exit(1, "VSCodium sync failed; check files, permissions and CLI availability.\n")


if __name__ == "__main__":
    main()
