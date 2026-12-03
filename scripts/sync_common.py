"""Shared safe inventory synchronization primitives."""

import os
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
    parser.add_argument("--target", choices=("local", "workstation"), default=default)
    parser.add_argument("--inventory", *aliases, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--write", action="store_true", help="Apply changes")
    modes.add_argument("--dry-run", action="store_true", help="Preview without writing")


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
    if original == updated:
        print("No changes.")
    elif write:
        atomic_write(path, original.encode("utf-8"), updated.encode("utf-8"))
        print(f"Updated {path}")
    else:
        print(f"Changes proposed for {path}. Preview only; pass --write to apply.")
