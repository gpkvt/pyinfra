#!/usr/bin/env python3
"""Preview or import persistent USBGuard policy into group_data/@local.py."""

import argparse
import ast
import difflib
import os
import pprint
import re
import subprocess
import tempfile
from pathlib import Path


def find_repository_root():
    """Find the checkout from the current directory or installed script."""
    for root in (Path.cwd(), *Path.cwd().parents,
                 *Path(__file__).resolve().parents, Path.home() / "pyinfra"):
        if (root / "group_data").is_dir() and (root / "deploy.py").is_file():
            return root
    return Path.cwd()


def read_policy_file(path):
    """Read policy without elevating the inventory-writing process."""
    try:
        return path.read_text(encoding="utf-8")
    except PermissionError:
        return subprocess.run(
            ["sudo", "--", "cat", "--", str(path)],
            check=True, capture_output=True, text=True, encoding="utf-8",
        ).stdout


def parse_daemon_config(source):
    """Extract supported settings and the configured persistent rule file."""
    settings = {}
    for raw in source.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator:
            raise ValueError(f"Malformed USBGuard daemon setting: {line!r}")
        key, value = key.strip(), value.strip()
        if key in settings:
            raise ValueError(f"Duplicate USBGuard daemon setting: {key}")
        settings[key] = value
    if settings.get("RuleFolder"):
        raise ValueError("RuleFolder policies are not supported; refusing a partial import")
    implicit = settings.get("ImplicitPolicyTarget", "block")
    present = settings.get("PresentDevicePolicy", "apply-policy")
    if implicit not in ("allow", "block", "reject"):
        raise ValueError(f"Unsupported ImplicitPolicyTarget: {implicit}")
    if present not in ("allow", "block", "reject", "keep", "apply-policy"):
        raise ValueError(f"Unsupported PresentDevicePolicy: {present}")
    rule_file = Path(settings.get("RuleFile", "/etc/usbguard/rules.conf"))
    if not rule_file.is_absolute():
        raise ValueError("USBGuard RuleFile must be an absolute path")
    return {"implicit_policy": implicit, "present_device_policy": present}, rule_file


def parse_rules(source):
    """Preserve persistent rule order and exact rule contents."""
    rules = []
    for raw in source.splitlines():
        rule = raw.strip()
        if not rule or rule.startswith("#"):
            continue
        if not re.match(r"^(allow|block|reject)\s", rule) or "\x00" in rule:
            raise ValueError(f"Unsupported USBGuard rule: {rule!r}")
        rules.append(rule)
    if not rules:
        raise ValueError("Refusing to import an empty USBGuard rule list")
    return rules


def update_inventory(source, settings):
    """Replace only the literal USBGuard assignment, never execute inventory."""
    tree = ast.parse(source)
    matches = [
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "usbguard"
                for target in node.targets)
    ]
    if len(matches) > 1:
        raise ValueError("Duplicate usbguard assignment")
    current = {"enabled": False}
    if matches:
        node = matches[0]
        if len(node.targets) != 1:
            raise ValueError("usbguard must be a standalone literal assignment")
        current = ast.literal_eval(node.value)
        if not isinstance(current, dict):
            raise ValueError("usbguard must be a literal dictionary")
    if not isinstance(current.get("enabled", False), bool):
        raise ValueError("usbguard.enabled must be a boolean")
    updated = {"enabled": False, **current, **settings}
    if matches and updated == current:
        return source
    assignment = "usbguard = " + pprint.pformat(updated, sort_dicts=False) + "\n"
    if not matches:
        return source.rstrip("\n") + "\n\n" + assignment
    lines = source.splitlines(keepends=True)
    lines[node.lineno - 1:node.end_lineno] = [assignment]
    return "".join(lines)


def write_inventory(path, original, updated):
    """Atomically write changed inventory while retaining its permissions."""
    if original == updated:
        return
    if path.is_symlink() or path.read_text(encoding="utf-8") != original:
        raise ValueError("Inventory changed or is a symlink; refusing to overwrite")
    mode = path.stat().st_mode & 0o777
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(updated)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv=None):
    """Preview by default; apply only to inventory with --write."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path,
                        default=find_repository_root() / "group_data/@local.py")
    parser.add_argument("--daemon-config", type=Path,
                        default=Path("/etc/usbguard/usbguard-daemon.conf"))
    parser.add_argument("--rules-file", type=Path, help="Override the persistent RuleFile")
    parser.add_argument("--write", action="store_true", help="Update the inventory")
    args = parser.parse_args(argv)
    try:
        if args.inventory.is_symlink():
            raise ValueError("Refusing a symlinked inventory")
        original = args.inventory.read_text(encoding="utf-8")
        settings, rule_file = parse_daemon_config(read_policy_file(args.daemon_config))
        settings["rules"] = parse_rules(read_policy_file(args.rules_file or rule_file))
        updated = update_inventory(original, settings)
        if updated == original:
            print("No changes.")
        elif args.write:
            write_inventory(args.inventory, original, updated)
            print(f"Updated {args.inventory}; USBGuard itself was not changed.")
        else:
            print("".join(difflib.unified_diff(
                original.splitlines(keepends=True), updated.splitlines(keepends=True),
                fromfile=str(args.inventory), tofile=str(args.inventory) + " (proposed)",
            )), end="")
            print("Preview only; pass --write to apply.")
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"USBGuard sync error: {exc}\n")


if __name__ == "__main__":
    main()
