#!/usr/bin/env python3
"""Preview manually installed APT packages outside known baseline and task packages."""

import ast
import re
from pathlib import Path

from sync_inventory import configured, merge_additions, read_command, run_sync

PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?")


def task_packages(root):
    """Conservatively exclude literal package names in deployment task sources."""
    names = set()
    for path in (root / "tasks").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names.update(node.value for node in ast.walk(tree)
                     if isinstance(node, ast.Constant) and isinstance(node.value, str)
                     and PACKAGE.fullmatch(node.value))
    return names


def collect(root, inventory, source, args):
    """Import manual non-essential packages not identified as managed."""
    managed = task_packages(root)
    managed.update(item for values in configured(root, inventory, source, "apt_packages")
                   for item in values)
    for path in args.baseline:
        managed.update(path.read_text(encoding="utf-8").split())
    metadata = read_command("dpkg-query", "-W", "-f=$"+"{binary:Package}\t$"+"{Essential}\t$"+"{Priority}\n")
    for line in metadata.splitlines():
        fields = line.split("\t")
        if len(fields) == 3 and (fields[1] == "yes" or fields[2] in ("required", "important", "standard")):
            managed.add(fields[0])
    managed = {item.split(":")[0] for item in managed}
    installed = set(read_command("apt-mark", "showmanual").split())
    additions = sorted(item for item in installed if PACKAGE.fullmatch(item)
                       and item.split(":")[0] not in managed)
    print(f"APT: {len(additions)} candidates, {len(installed) - len(additions)} excluded.")
    print("Warning: package provenance is incomplete; review candidates before writing.")
    for item in additions:
        print(f"  Add: {item}")
    return merge_additions(source, "apt_packages", additions)


def options(parser):
    """Accept an optional administrator-provided baseline of package names."""
    parser.add_argument("--baseline", action="append", type=Path, default=[])


if __name__ == "__main__":
    run_sync(collect, options=options)
