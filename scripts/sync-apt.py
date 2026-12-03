#!/usr/bin/env python3
"""Preview manually installed APT packages outside known baseline and task packages."""

import ast
import re
from pathlib import Path

from sync_inventory import assignment, configured, merge_additions, read_command, run_sync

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


def excluded_packages(root, inventory, source, baseline):
    """Collect configured, task-managed and system baseline package names."""
    managed = task_packages(root)
    managed.update(item for values in configured(root, inventory, source, "apt_packages")
                   for item in values)
    for path in baseline:
        managed.update(path.read_text(encoding="utf-8").split())
    metadata = read_command("dpkg-query", "-W", "-f=$"+"{binary:Package}\t$"+"{Essential}\t$"+"{Priority}\n")
    for line in metadata.splitlines():
        fields = line.split("\t")
        if len(fields) == 3 and (fields[1] == "yes" or fields[2] in ("required", "important", "standard")):
            managed.add(fields[0])
    return {item.split(":")[0] for item in managed}


def repository_candidates(packages):
    """Find install candidates using enabled APT indexes, not installed-only versions."""
    if not packages:
        return set()
    native_arch = (
        read_command("dpkg", "--print-architecture").strip()
        if any(":" in package for package in packages) else None
    )
    # A normal policy lookup can choose an installed local .deb as its candidate.
    # Exclude dpkg status and disable disk cache generation for a read-only query.
    output = read_command(
        "env", "LC_ALL=C", "apt-cache",
        "-o", "Dir::State::status=/dev/null",
        "-o", "Dir::Cache::pkgcache=",
        "-o", "Dir::Cache::srcpkgcache=",
        "policy", *sorted(packages),
    )
    available = set()
    name = None
    for line in output.splitlines():
        if line and not line[0].isspace():
            name = line[:-1] if line.endswith(":") else None
        elif name and line.strip().startswith("Candidate:"):
            version = line.strip().partition(":")[2].strip()
            if version and version != "(none)":
                available.add(name)
    # APT prints unqualified headers for its native architecture.
    return {
        package for package in packages
        if package in available or (
            native_arch and package.endswith(":" + native_arch)
            and package.rsplit(":", 1)[0] in available
        )
    }


def collect(root, inventory, source, args):
    """Import manual packages only when current APT indexes provide a candidate."""
    managed = excluded_packages(root, inventory, source, args.baseline)
    installed = set(read_command("apt-mark", "showmanual").split())
    candidates = {item for item in installed if PACKAGE.fullmatch(item)
                  and item.split(":")[0] not in managed}
    existing, _ = assignment(source, "apt_packages")
    configured_names = {
        item for item in (existing or [])
        if isinstance(item, str) and PACKAGE.fullmatch(item)
    }
    available = repository_candidates(candidates | configured_names)
    additions = sorted(candidates & available)
    unavailable = candidates - available
    print(f"APT: {len(additions)} to import, {len(installed) - len(candidates)} excluded "
          f"(managed/baseline), {len(unavailable)} unavailable.")
    for item in additions:
        print(f"  Add: {item}")
    for item in sorted(unavailable):
        print(f"  Skip unavailable: {item}")
    for item in sorted(configured_names - available):
        print(f"  Already configured, unavailable (preserved): {item}")
    print("Warning: package provenance is incomplete; availability uses current local APT indexes.")
    return merge_additions(source, "apt_packages", additions)


def options(parser):
    """Accept an optional administrator-provided baseline of package names."""
    parser.add_argument("--baseline", action="append", type=Path, default=[])


if __name__ == "__main__":
    run_sync(collect, options=options)
