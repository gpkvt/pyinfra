#!/usr/bin/env python3
"""Import explicitly selected administrator udev files, excluding managed rules."""

import re
from pathlib import Path

from sync_inventory import configured, merge_additions, run_sync


def collect(root, inventory, source, args):
    """Only import reviewed regular files that are not owned by installed packages."""
    managed = {key for mapping in configured(root, inventory, source, "udev") for key in mapping}
    owned = set()
    for listing in args.dpkg_info.glob("*.list"):
        owned.update(line for line in listing.read_text(encoding="utf-8").splitlines()
                     if line.startswith("/etc/udev/rules.d/"))
    additions = {}
    for path in args.rule_file:
        if (path.is_symlink() or not path.is_file() or path.parent.resolve() != args.rules_dir.resolve()
                or not re.fullmatch(r"[A-Za-z0-9_.-]+\.rules", path.name)):
            raise ValueError("Expected a regular administrator udev rule file")
        if path.name in managed or str(path.resolve()) in owned:
            continue
        content = path.read_text(encoding="utf-8")
        if re.search(r"(?i)generated|do not edit|pyinfra|password|secret|token|credential", content):
            print("  Skipped generated or potentially sensitive rule file.")
            continue
        additions[path.name] = content
    print(f"Udev: {len(additions)} selected files to import.")
    return merge_additions(source, "udev", additions)


def options(parser):
    """Require explicit file selection because udev rules can execute commands."""
    parser.add_argument("--rules-dir", type=Path, default=Path("/etc/udev/rules.d"))
    parser.add_argument("--dpkg-info", type=Path, default=Path("/var/lib/dpkg/info"))
    parser.add_argument("--rule-file", action="append", type=Path, default=[])


if __name__ == "__main__":
    run_sync(collect, options=options)
