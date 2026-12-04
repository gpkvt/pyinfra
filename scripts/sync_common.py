"""Shared safe inventory synchronization primitives."""

from argparse import BooleanOptionalAction
import ast
import difflib
from hashlib import sha256
import json
import os
import re
import sys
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
    parser.add_argument("--diff", action=BooleanOptionalAction, default=True,
                        help="Show grouped, sanitized changes instead of counts (enabled by default)")
    parser.add_argument("--verbose", action=BooleanOptionalAction, default=True,
                        help="Show discovery and exclusion diagnostics (enabled by default)")
    parser.add_argument("--show-secrets", action="store_true",
                        help="Explicitly allow printing detected sensitive values; never import them or edit vaults")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--write", action="store_true", help="Write proposed changes to inventory only; never deploy")
    modes.add_argument("--dry-run", action="store_true", help="Preview without writing (default when neither mode is specified)")


def report_discovery(args, message):
    """Show routine discovery summaries except in diff-only mode."""
    if getattr(args, "verbose", False) or not getattr(args, "diff", False):
        print(message)


def report_detail(args, message):
    """Show routine per-item diagnostics when verbose reporting is enabled."""
    if getattr(args, "verbose", False):
        print(message)


def destination(args, root):
    """Select an existing, nonsymlinked inventory."""
    path = args.inventory or root / "group_data" / (
        "@local.py" if args.target == "local" else "workstation.py"
    )
    if path.is_symlink() or not path.is_file():
        raise ValueError("Inventory must be an existing regular file")
    return path


def finish(path, original, updated, write, **report_options):
    """Report a privacy-safe preview or atomically apply changed inventory."""
    blocked = sensitive_changes(original, updated)
    report_sensitive({**(report_options.get('withheld') or {}), **blocked},
                     show_secrets=report_options.get('show_secrets', False))
    if blocked:
        print("Synchronization blocked: proposed inventory contains sensitive data; no file written.")
        raise ValueError("Sensitive inventory changes refused")
    diff_only = report_options.get("diff", False) and not report_options.get("verbose", False)
    if not diff_only or original != updated or write:
        print(f"Inventory: {path.resolve()}")
    if original == updated:
        print("No proposed inventory changes." if diff_only and not write else "No changes.")
    else:
        report_inventory_changes(original, updated, diff=report_options.get('diff', False))
        if write:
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


# Only explicit configuration families are inspected; unrelated inventory is never printed.
SYNC_FIELDS = frozenset({
    "apt_packages", "apt_sources", "flatpak_packages", "hostname", "timezone", "locale",
    "editor", "visual_editor", "keyboard", "sysctl", "hostnames", "udev",
    "cron_jobs", "ssh_config", "workstation", "usbguard", "ufw",
    "vscodium", "mullvad_extensions", "mullvad_browser_prefs",
})
SENSITIVE = re.compile(
    r"password|secret|token|credential|private|proxy|auth|session|cookie|"
    r"identity|account|email|(?:^|[._])(?:url|uri|path|key)(?:[._]|$)", re.I
)
COSMIC_ENUMS = {
    "mode": {"dark", "light"}, "position": {"top", "bottom", "left", "right"},
    "size": {"xs", "s", "m", "l", "xl", "small", "normal", "large"},
    "autotile_behavior": {"PerWorkspace", "Global"},
}


def safe_label(key):
    """Allow ordinary setting identifiers, not arbitrary strings or control characters."""
    if isinstance(key, str) and len(key) <= 180 and re.fullmatch(r"[A-Za-z0-9._:@+*-]+", key):
        return key
    return "[key redacted]"


def display_cosmic_value(path, value):
    """Render only known COSMIC enums, toggles, numeric settings and applet IDs."""
    key = path[-1]
    if key in COSMIC_ENUMS and isinstance(value, str) and value in COSMIC_ENUMS[key]:
        return repr(value)
    if key in {"enabled", "autotile", "autohide", "extend", "focus_follows_cursor",
               "cursor_follows_focus", "edge_snap_threshold", "anchor_gap"} and isinstance(value, int):
        return repr(value)
    if "applets" in path and isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        return repr(value)
    return "[redacted]"


def display_string(path, value):
    """Render only recognized non-sensitive package, system and extension identifiers."""
    root, key = path[0], path[-1]
    pattern = None
    if root in {"apt_packages", "flatpak_packages"}:
        pattern = r"[A-Za-z0-9.+:_-]+"
    elif root in {"hostname", "timezone", "locale", "editor", "visual_editor", "keyboard", "hostnames"}:
        pattern = r"[A-Za-z0-9_.:/@,+-]{0,253}"
    elif root == "vscodium" and "extensions" in path:
        pattern = r"[A-Za-z0-9._@+-]+"
    elif root == "mullvad_extensions" and key == "id":
        pattern = r"[A-Za-z0-9._@+-]+|\{[0-9A-Fa-f-]{36}\}"
    return repr(value) if pattern and re.fullmatch(pattern, value) else "[redacted]"


def display_apt_key(parts, value):
    """Show public key identifiers and summarize key material, never dump it."""
    if parts == ("path",) and re.fullmatch(
        r"/(?:etc/apt/keyrings|usr/share/keyrings)/[A-Za-z0-9_.-]+\.(?:gpg|asc|key)", value
    ):
        return repr(value)
    if parts == ("url",) and safe_apt_url(value):
        return repr(value)
    if len(parts) == 2 and parts[0] == "fingerprints" and re.fullmatch(r"[A-Fa-f0-9]{40}|[A-Fa-f0-9]{64}", value):
        return repr(value)
    if parts == ("public_data",) and len(value) <= 2 * 1024 * 1024 and re.fullmatch(r"(?:[A-Fa-f0-9]{2})+", value):
        data = bytes.fromhex(value)
        return f"[public key data: {len(data)} bytes, SHA-256 {sha256(data).hexdigest()}]"
    return "[redacted]"


def safe_apt_url(value):
    """Allow only public HTTP(S) repository URLs without authentication or queries."""
    return bool(re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::[0-9]+)?/[A-Za-z0-9._~+/-]*", value))


def display_apt_source(path, value):
    """Render explicitly recognized APT fields before the generic privacy filter."""
    parts = path[2:]
    if parts == ("enabled",) and isinstance(value, bool):
        return repr(value)
    if not isinstance(value, str):
        return "[redacted]"
    if parts[:1] == ("key",):
        return display_apt_key(parts[1:], value)
    if parts[:1] == ("keys",) and len(parts) >= 3 and re.fullmatch(r"\[\d+\]", parts[1]):
        return display_apt_key(parts[2:], value)
    if len(parts) == 2 and parts[0] in {"inline_fingerprints", "signed_by_fingerprints"}:
        if re.fullmatch(r"(?:[A-Fa-f0-9]{40}|[A-Fa-f0-9]{64})!?", value):
            return repr(value)
    if parts == ("inline_key",):
        if value.startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----\n") and value.rstrip().endswith("-----END PGP PUBLIC KEY BLOCK-----"):
            data = value.encode("utf-8")
            return f"[inline public key: {len(data)} bytes, SHA-256 {sha256(data).hexdigest()}]"
    if parts[:1] == ("repository",):
        return display_apt_repository(parts[1:], value)
    return "[redacted]"


def display_apt_repository(parts, value):
    """Show ordinary source metadata and known non-sensitive APT option values."""
    if parts == ("url",) and safe_apt_url(value):
        return repr(value)
    if parts == ("distribution",) and re.fullmatch(r"[A-Za-z0-9_.+/-]+", value):
        return repr(value)
    if len(parts) == 2 and re.fullmatch(r"\[\d+\]", parts[1]):
        if parts[0] in {"architectures", "components", "types"} and re.fullmatch(r"[A-Za-z0-9_.+/-]+", value):
            return repr(value)
    if len(parts) >= 2 and parts[0] == "options":
        option = parts[1].lower()
        known = {
            "architectures-add", "architectures-remove", "languages", "languages-add", "languages-remove",
            "targets", "targets-add", "targets-remove", "pdiffs", "by-hash", "snapshot", "valid-until-min",
            "valid-until-max", "check-valid-until", "check-date", "date-max-future", "trusted",
            "allow-insecure", "allow-weak", "allow-downgrade-to-insecure",
        }
        if option in known and re.fullmatch(r"[A-Za-z0-9_.,:/+@!% =~-]+", value):
            return repr(value)
    return "[redacted]"


def display_ufw_rule(value):
    """Render a complete firewall rule without exposing suspected credentials."""
    if not isinstance(value, dict) or set(value) != {"action", "rule"}:
        return "[redacted]"
    action, rule = value["action"], value["rule"]
    if action not in ("Allow", "Deny") or not isinstance(rule, str):
        return "[redacted]"
    if contains_secret(value) or re.search(r"password|secret|token|credential", rule, re.I):
        return "[redacted]"
    # Escape control characters without adding quotes around ordinary rule syntax.
    return f"{action} {ascii(rule)[1:-1]}"


def display_selected_string(path, value):
    """Show reviewable rule bodies and selected settings, not arbitrary commands."""
    root, key = path[0], path[-1]
    if root == "ssh_config":
        if all(re.fullmatch(
            r"\s*(?:HostName|User|Port|IdentityFile|IdentitiesOnly|ServerAliveInterval|"
            r"ServerAliveCountMax|ConnectTimeout|AddressFamily)\s+[A-Za-z0-9_./~:%@+-]+",
            line, re.I,
        ) for line in value.splitlines()) and value:
            return ascii(value)
    elif root == "usbguard":
        if key in {"implicit_policy", "present_device_policy"} and value in {
            "allow", "block", "reject", "keep", "apply-policy",
        }:
            return repr(value)
        if path[:2] == ("usbguard", "rules") and re.match(r"^(allow|block|reject)(?:\s|$)", value):
            if not re.search(r"password|secret|token|credential", value, re.I):
                return ascii(value)
    elif root == "cron_jobs":
        if key == "command" and re.fullmatch(r"/[A-Za-z0-9_./+-]+", value):
            return repr(value)
        if key in {"minute", "hour", "day_of_month", "month", "day_of_week"} and re.fullmatch(r"[0-9*/,-]+", value):
            return repr(value)
        if key == "scope" and value in {"user", "system"}:
            return repr(value)
    elif root == "udev":
        # Rule files may contain executable directives. Keep those opaque.
        if not re.search(r"password|secret|token|credential|(?:RUN|PROGRAM|IMPORT)\b", value, re.I):
            return ascii(value)
    return "[redacted]"


def display_preference(path, value):
    """Expose typed preferences and known presentation strings."""
    key = path[-1]
    if isinstance(value, (bool, int, float)):
        return repr(value)
    if isinstance(value, str) and (
        key in {"editor.fontFamily", "editor.cursorStyle", "editor.wordWrap",
                "editor.lineNumbers", "workbench.colorTheme", "workbench.iconTheme",
                "browser.contentblocking.category", "intl.accept_languages",
                "intl.locale.requested", "general.useragent.locale"}
        or key.startswith(("font.name.", "font.name-list.", "font.default."))
    ) and re.fullmatch(r"[A-Za-z0-9 ,._+'-]{0,250}", value):
        return repr(value)
    return "[redacted]"


def display_value(path, value):
    """Reveal understood configuration while retaining credential protection."""
    root = path[0]
    if contains_secret(value) or any(SECRET_KEY.search(part) for part in path):
        return "[redacted]"
    if root == "apt_sources":
        return display_apt_source(path, value)
    if root == "ufw" and len(path) == 2 and isinstance(value, dict):
        return display_ufw_rule(value)
    if root == "mullvad_extensions" and path[-1] == "url" and isinstance(value, str):
        return repr(value) if value.startswith("https://") and safe_apt_url(value) else "[redacted]"
    if any(SENSITIVE.search(part) for part in path):
        return "[redacted]"
    if root == "workstation" and path[:2] == ("workstation", "cosmic"):
        return display_cosmic_value(path, value)
    if root in {"mullvad_browser_prefs", "vscodium"}:
        if root == "mullvad_browser_prefs" or path[:2] == ("vscodium", "settings"):
            return display_preference(path, value)
    if isinstance(value, str):
        if root in {"ssh_config", "usbguard", "cron_jobs", "udev"}:
            return display_selected_string(path, value)
        if root == "ufw" and value in {"Allow", "Deny"}:
            return repr(value)
        return display_string(path, value)
    numeric_sysctl = root == "sysctl" and isinstance(value, int) and not isinstance(value, bool)
    enabled = root in {"usbguard", "ufw"} and path[-1] == "enabled" and isinstance(value, bool)
    return repr(value) if numeric_sysctl or enabled else "[redacted]"


def sync_expressions(source):
    """Collect AST expressions for supported top-level assignments, without evaluating others."""
    result = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            target = node.target
        else:
            continue
        if isinstance(target, ast.Name) and target.id in SYNC_FIELDS:
            result[target.id] = node.value
    return result


def sequence_changes(before, after, path):
    """Report ordered list edits without comparing redacted representations."""
    # Match by exact type/value representation, not by sanitized text.
    matcher = difflib.SequenceMatcher(a=[repr(item) for item in before],
                                      b=[repr(item) for item in after], autojunk=False)
    for tag, i, j, k, end in matcher.get_opcodes():
        if tag == "equal":
            continue
        for index in range(i, j):
            yield from changed_entries(before[index], MISSING, (*path, f"[{index + 1}]"))
        for index in range(k, end):
            yield from changed_entries(MISSING, after[index], (*path, f"[{index + 1}]"))


def changed_entries(before, after, path):
    """Yield semantic changes, including ordered sequence edits and redacted values."""
    if type(before) is type(after) and before == after:
        return
    if path[0] == "ufw" and len(path) == 2 and (
        isinstance(before, dict) or isinstance(after, dict)
    ):
        action = "Add" if before is MISSING else "Remove" if after is MISSING else "Update"
        yield (action, ".".join(path),
               "" if before is MISSING else display_value(path, before),
               "" if after is MISSING else display_value(path, after))
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in before.keys() | after.keys():
            yield from changed_entries(before.get(key, MISSING), after.get(key, MISSING),
                                       (*path, safe_label(key)))
        return
    if isinstance(before, list) and isinstance(after, list):
        if path in {("apt_packages",), ("flatpak_packages",), ("vscodium", "extensions")} and all(
            isinstance(item, str) for item in before + after
        ):
            for item in sorted(set(before) - set(after)):
                yield "Remove", ".".join(path), display_value(path, item), ""
            for item in sorted(set(after) - set(before)):
                yield "Add", ".".join(path), "", display_value(path, item)
            return
        yield from sequence_changes(before, after, path)
        return
    if before is MISSING and isinstance(after, (dict, list)):
        yield from changed_entries(type(after)(), after, path)
        if not after:
            yield "Add", ".".join(path), "", "[empty]"
        return
    if after is MISSING and isinstance(before, (dict, list)):
        yield from changed_entries(before, type(before)(), path)
        if not before:
            yield "Remove", ".".join(path), "[empty]", ""
        return
    action = "Add" if before is MISSING else "Remove" if after is MISSING else "Update"
    yield (action, ".".join(path),
           "" if before is MISSING else display_value(path, before),
           "" if after is MISSING else display_value(path, after))


MISSING = object()


def render_changes(name, entries, *, diff):
    """Render a section once, with counts or meaningful sanitized details."""
    if not entries:
        return
    if not diff:
        counts = ", ".join(
            f"{count} {label}" for action, label in (
                ("Add", "added"), ("Remove", "removed"), ("Update", "changed")
            ) if (count := sum(entry[0] == action for entry in entries))
        )
        print(f"{name}: {counts}")
        return
    print(f"{name}:")
    for action, path, previous, current in entries:
        label = path.removeprefix(name + ".")
        if action == "Update":
            detail = "changed (value hidden)" if previous == current == "[redacted]" else f"{previous} -> {current}"
            print(f"  {label}: {detail}")
        else:
            sign = "+" if action == "Add" else "-"
            value = current if action == "Add" else previous
            if path == name or (name == "ufw" and re.fullmatch(r"manual-[a-f0-9]{16}", label)
                                and value != "[redacted]"):
                print(f"  {sign} {value}")
            elif value == "[redacted]":
                print(f"  {sign} {label} (value hidden)")
            else:
                print(f"  {sign} {label}: {value}")


def report_inventory_changes(original, updated, *, diff=False):
    """Compare changed literal fields only, never emit a raw source diff."""
    old, new = sync_expressions(original), sync_expressions(updated)
    count = 0
    for name in sorted(old.keys() | new.keys()):
        if name in old and name in new and ast.dump(old[name]) == ast.dump(new[name]):
            continue
        try:
            before = ast.literal_eval(old[name]) if name in old else MISSING
            after = ast.literal_eval(new[name]) if name in new else MISSING
        except (ValueError, TypeError, SyntaxError):
            print(f"{name}: changed (nonliteral value hidden)")
            count += 1
            continue
        entries = sorted(changed_entries(before, after, (name,)))
        count += len(entries)
        render_changes(name, entries, diff=diff)
    if not count:
        print("No supported semantic changes (formatting, ordering or comments only).")


# Credentials are distinct from values redacted merely for privacy in ordinary reports.
SECRET_KEY = re.compile(
    r"password|passwd|passphrase|secret|token|credential|api[._-]?key|"
    r"private[._-]?key|preshared[._-]?key|access[._-]?key|client[._-]?secret", re.I
)
SECRET_VALUE = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----|"
    r"(?:https?|ssh|ftp)://[^/\s@]+:[^/\s@]+@|"
    r"\bBearer\s+[A-Za-z0-9._~+/-]+|"
    r"\b(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]{8,}|"
    r"(?:password|passwd|passphrase|secret|token|credential|api[._-]?key)"
    r"\s*[:=]\s*[^\s,;]+", re.I
)


def contains_secret(value):
    """Recognize common credential markers recursively; never print them."""
    if isinstance(value, dict):
        return any(SECRET_KEY.search(str(key)) or contains_secret(item)
                   for key, item in value.items())
    if isinstance(value, (tuple, list, set)):
        return any(contains_secret(item) for item in value)
    return isinstance(value, str) and bool(SECRET_VALUE.search(value))


def sensitive_changes(original, updated):
    """Find newly introduced or modified suspicious values, not unrelated existing data."""
    old, new = sync_expressions(original), sync_expressions(updated)
    blocked = {}
    for name in sorted(new):
        if name in old and ast.dump(old[name]) == ast.dump(new[name]):
            continue
        try:
            before = ast.literal_eval(old[name]) if name in old else MISSING
            after = ast.literal_eval(new[name])
        except (ValueError, SyntaxError, TypeError):
            continue
        blocked.update(find_sensitive(before, after, (name,)))
    return blocked


def find_sensitive(before, after, path):
    """Traverse changed values, retaining suspicious data only in process memory."""
    if type(before) is type(after) and before == after:
        return
    if isinstance(after, dict):
        previous = before if isinstance(before, dict) else {}
        for key, value in after.items():
            label = (*path, safe_label(key))
            if key in previous and previous[key] == value:
                continue
            if SECRET_KEY.search(str(key)):
                yield ".".join(label), value
            else:
                yield from find_sensitive(previous.get(key, MISSING), value, label)
    elif isinstance(after, (list, tuple)):
        previous = before if isinstance(before, (list, tuple)) else ()
        for index, value in enumerate(after, 1):
            if value not in previous:
                yield from find_sensitive(MISSING, value, (*path, f"[{index}]"))
    elif contains_secret(after):
        yield ".".join(path), after


def report_sensitive(values, *, show_secrets=False):
    """Ask before displaying withheld values; never write a vault or plaintext export."""
    if not values:
        return
    print(f"Sensitive settings withheld: {len(values)}")
    for key in sorted(values):
        print(f"  Withheld: {key}")
    print("Sensitive values are not imported into plaintext inventory.")
    print("To store manually: from the repository root run gpg-vault edit "
          "(or gpg-vault create if no vault exists). See docs/secrets.md.")
    print("The following settings have no automatic encrypted deployment mapping; "
          "do not add them as active deployment secrets without a supported consumer.")
    print("WARNING: displaying values exposes them to terminal scrollback and captured logs.")
    if not show_secrets and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            show_secrets = input("Display withheld values for manual vault storage? [y/N]: ").strip().lower() in {"y", "yes"}
        except (EOFError, KeyboardInterrupt):
            show_secrets = False
    if show_secrets:
        print("Manual encrypted archive data (not an active deployment configuration):")
        print(json.dumps(values, ensure_ascii=True, indent=2, default=repr))
    else:
        print("Values hidden. Use --show-secrets only in a secure terminal.")
