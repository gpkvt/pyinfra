"""Shared safe inventory synchronization primitives."""

import ast
import json
import os
import re
import tempfile
from pathlib import Path


def repository_root():
    """Find a checkout from the current directory or installed script."""
    for root in (Path.cwd(), *Path.cwd().parents, *Path(__file__).resolve().parents,
                 Path.home() / "pyinfra"):
        if (root / "group_data").is_dir() and (root / "deploy.py").is_file():
            return root
    return Path.cwd()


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


def add_sync_arguments(parser, default="local", *, aliases=()):
    """Configure common preview and destination options."""
    parser.add_argument("--target", choices=("local", "workstation"), default=default,
                        help="Inventory destination: local = group_data/@local.py; workstation = "
                             "group_data/workstation.py (default: %(default)s)")
    parser.add_argument("--inventory", *aliases, type=Path, metavar="PATH",
                        help="Override --target with an existing regular inventory file")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--write", action="store_true", help="Write proposed changes to inventory only; never deploy")
    modes.add_argument("--dry-run", action="store_true", help="Preview without writing (default when neither mode is specified)")


def destination(args, root):
    """Select an existing, nonsymlinked inventory."""
    path = args.inventory or root / "group_data" / (
        "@local.py" if args.target == "local" else "workstation.py"
    )
    if path.is_symlink() or not path.is_file():
        raise ValueError("Inventory must be an existing regular file")
    return path


def finish(path, original, updated, write):
    """Report a privacy-safe preview or atomically apply changed inventory."""
    print(f"Inventory: {path.resolve()}")
    if original == updated:
        print("No changes.")
    elif write:
        atomic_write(path, original.encode("utf-8"), updated.encode("utf-8"))
        print(f"Updated {path}")
    else:
        print(f"Changes proposed for {path}. Preview only; pass --write to apply.")


def inventory_mapping(source, name):
    """Read only the requested literal assignment, never execute inventory."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            target = node.target
        else:
            continue
        if isinstance(target, ast.Name) and target.id == name:
            return ast.literal_eval(node.value)
    return {}


def report_mapping(label, before, after, *, show_keys=False):
    """Report mapping change counts without exposing arbitrary keys or values."""
    added = after.keys() - before.keys()
    removed = before.keys() - after.keys()
    changed = {key for key in before.keys() & after.keys()
               if before[key] != after[key]}
    print(f"{label}: {len(added)} added, {len(removed)} removed, "
          f"{len(changed)} changed, {len(after) - len(added) - len(changed)} unchanged.")
    if show_keys:
        for action, keys in (("Add", added), ("Remove", removed), ("Update", changed)):
            for key in sorted(keys):
                if isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9._-]+", key):
                    print(f"  {action}: {key}")
                else:
                    print(f"  {action}: [key redacted]")


def report_extensions(before, after, *, installed=None, normalize=False):
    """Report extension IDs, never URLs, version pins or arbitrary strings."""
    old = {item.split("@", 1)[0].lower() if normalize else item for item in before}
    new = {item.split("@", 1)[0].lower() if normalize else item for item in after}
    discovered = f"{installed} installed, " if installed is not None else ""
    print(f"Extensions: {discovered}{len(old)} configured, {len(new)} proposed, "
          f"{len(new - old)} added, {len(old - new)} removed.")
    for action, identifiers in (("Add", new - old), ("Remove", old - new)):
        for identifier in sorted(identifiers):
            if re.fullmatch(r"[A-Za-z0-9._@+-]+|\\{[0-9A-Fa-f-]{36}\\}", identifier):
                print(f"  {action}: {identifier}")
    if normalize:
        normalized = sum(item != item.lower() for item in before
                         if item.split("@", 1)[0].lower() in new)
        if normalized:
            print(f"  Normalize capitalization: {normalized}")


def repository_extension_ids(root):
    """Discover locally maintained editor extensions from repository manifests."""
    identifiers = set()
    for manifest in sorted((root / "vscode").glob("*/package.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if "vscode" not in data.get("engines", {}):
            continue
        publisher, name = data.get("publisher"), data.get("name")
        if not all(isinstance(part, str) and re.fullmatch(r"[A-Za-z0-9_-]+", part)
                   for part in (publisher, name)):
            raise ValueError(f"Invalid extension identity in {manifest}")
        identifiers.add(f"{publisher}.{name}".lower())
    return identifiers
