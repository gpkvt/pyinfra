"""Read-only APT repository discovery and conservative portability checks."""

import re
from pathlib import Path
from urllib.parse import urlsplit
from hashlib import sha256

from sync_common import contains_secret
from sync_inventory import assignment

KEYRING = re.compile(r"/(?:etc/apt/keyrings|usr/share/keyrings)/[A-Za-z0-9_.-]+\.(?:gpg|asc|key)")
TOKEN = re.compile(r"[A-Za-z0-9_.+/-]+")
DISTRO_KEYRINGS = {
    "/usr/share/keyrings/debian-archive-keyring.gpg",
    "/usr/share/keyrings/ubuntu-archive-keyring.gpg",
    "/usr/share/keyrings/pop-archive-keyring.gpg",
}


def public_url(value, *, https_only=False):
    """Reject credentials, query strings, fragments and unsafe source syntax."""
    if not isinstance(value, str) or not re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::[0-9]+)?/[A-Za-z0-9._~+/-]*", value):
        return False
    parsed = urlsplit(value)
    return (not https_only or parsed.scheme == "https") and not contains_secret(value)


def source_definition(url, suite, components, architectures, types, key):
    """Represent only options supported without weakening APT verification."""
    if not public_url(url) or not TOKEN.fullmatch(suite):
        return None
    if not all(TOKEN.fullmatch(value) for value in components + architectures):
        return None
    if not types or not set(types) <= {"deb", "deb-src"}:
        return None
    if not KEYRING.fullmatch(key):
        return None
    return {
        "key": {"path": key},
        "repository": {
            "url": url.rstrip("/"), "distribution": suite,
            "components": components, "architectures": architectures, "types": types,
        },
    }


def list_sources(text):
    """Yield supported traditional definitions; do not broaden unknown options."""
    for line in text.splitlines():
        line = line.partition("#")[0].strip()
        match = re.fullmatch(r"(deb(?:-src)?)\s+\[([^\]]+)\]\s+(\S+)\s+(\S+)(?:\s+(.*))?", line)
        if not match:
            continue
        kind, raw_options, url, suite, components = match.groups()
        options = {}
        for item in raw_options.split():
            key, separator, value = item.partition("=")
            if not separator or key in options or key not in {"signed-by", "arch"}:
                break
            options[key] = value
        else:
            definition = source_definition(
                url, suite, (components or "").split(),
                options["arch"].split(",") if options.get("arch") else [],
                [kind], options.get("signed-by", ""),
            )
            if definition:
                yield definition


def deb822_sources(text):
    """Read simple enabled Deb822 stanzas, refusing unrepresentable fields."""
    allowed = {"types", "uris", "suites", "components", "architectures", "signed-by", "enabled"}
    for paragraph in re.split(r"\n\s*\n", text):
        fields = {}
        for line in paragraph.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            key, separator, value = line.partition(":")
            key = key.lower()
            if line[0].isspace() or not separator or key not in allowed or key in fields:
                break
            fields[key] = value.strip()
        else:
            if fields.get("enabled", "yes").lower() != "yes":
                continue
            urls = fields.get("uris", "").split()
            suites = fields.get("suites", "").split()
            for url in urls:
                for suite in suites:
                    definition = source_definition(
                        url, suite, fields.get("components", "").split(),
                        fields.get("architectures", "").split(),
                        fields.get("types", "").split(), fields.get("signed-by", ""),
                    )
                    if definition:
                        yield definition


def discover_sources(apt_dir=Path("/etc/apt")):
    """Read standard source files, without reading key material or writing APT state."""
    paths = [apt_dir / "sources.list", *sorted((apt_dir / "sources.list.d").glob("*.list")),
             *sorted((apt_dir / "sources.list.d").glob("*.sources"))]
    for path in paths:
        if path.is_file():
            parse = deb822_sources if path.suffix == ".sources" else list_sources
            yield from parse(path.read_text(encoding="utf-8"))


def distro_source(definition):
    """Recognize only distribution archive keyrings on known archive domains."""
    key = definition["key"]["path"]
    domain = urlsplit(definition["repository"]["url"]).hostname or ""
    if key not in DISTRO_KEYRINGS:
        return False
    domains = {
        "/usr/share/keyrings/debian-archive-keyring.gpg": "debian.org",
        "/usr/share/keyrings/ubuntu-archive-keyring.gpg": "ubuntu.com",
        "/usr/share/keyrings/pop-archive-keyring.gpg": "system76.com",
    }
    suffix = domains[key]
    return (domain == suffix or domain.endswith("." + suffix)
            or (suffix in {"ubuntu.com", "system76.com"} and domain == "apt.pop-os.org"))


def source_id(definition):
    """Stable identity includes suite and trust configuration, not local filenames."""
    repo = definition["repository"]
    return (repo["url"].rstrip("/"), repo["distribution"],
            tuple(sorted(repo.get("components", []))),
            tuple(sorted(repo.get("architectures", []))),
            definition["key"]["path"])


def repository_indexes(definition):
    """Return APT policy URI/suite-component pairs for binary packages."""
    repo = definition["repository"]
    if "deb" not in repo.get("types", ["deb"]):
        return set()
    suite = repo["distribution"]
    return {(repo["url"].rstrip("/"), suite + "/" + component)
            for component in repo.get("components", [])} or {(repo["url"].rstrip("/"), suite)}


def key_urls(values):
    """Require an explicitly supplied HTTPS signing-key download URL per keyring."""
    urls = {}
    for value in values:
        path, separator, url = value.partition("=")
        if not separator or not KEYRING.fullmatch(path) or not public_url(url, https_only=True):
            raise ValueError("Invalid APT signing-key mapping")
        if path in urls and urls[path] != url:
            raise ValueError("Conflicting APT signing-key mapping")
        urls[path] = url
    return urls


def source_plan(source, definitions, *, sync=False, urls=None):
    """Preserve existing entries and return additions and reproducible index pairs."""
    existing, _ = assignment(source, "apt_sources")
    existing = existing if existing is not None else {}
    if not isinstance(existing, dict):
        raise ValueError("apt_sources must be a mapping")
    known = {}
    for name, definition in existing.items():
        identity = source_id(definition)
        known.setdefault(identity, []).append((name, definition))
    additions = {}
    usable = set()
    missing = 0
    for definition in definitions:
        if distro_source(definition):
            usable.update(repository_indexes(definition))
            continue
        identity = source_id(definition)
        if identity in known:
            for _, current in known[identity]:
                if current.get("enabled", True) and current["key"].get("url"):
                    usable.update(repository_indexes(current))
            continue
        missing += 1
        url = (urls or {}).get(definition["key"]["path"])
        if not sync or not url:
            continue
        name = "imported-" + sha256(repr(identity).encode()).hexdigest()[:16]
        if name in existing or name in additions:
            continue
        definition = {**definition, "key": {**definition["key"], "url": url}, "enabled": True}
        additions[name] = definition
        known[identity] = [(name, definition)]
        usable.update(repository_indexes(definition))
    print(f"APT sources: {missing} missing, {len(additions)} proposed.")
    if missing > len(additions):
        print("Warning: missing sources require --sync-sources and explicit --key-url mappings.")
    for name in sorted(additions):
        print(f"  Add APT source: {name}")
    return additions, usable
