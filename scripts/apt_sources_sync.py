"""Read-only APT repository discovery and conservative portability checks."""

import re
import os
import subprocess
import tempfile
import stat
from pathlib import Path
from urllib.parse import urlsplit
from hashlib import sha256

from sync_common import contains_secret
from sync_inventory import assignment, read_command

KEYRING = re.compile(r"/(?:etc/apt/keyrings|usr/share/keyrings)/[A-Za-z0-9_.-]+\.(?:gpg|asc|key)")
TOKEN = re.compile(r"[A-Za-z0-9_.+/-]+")
DISTRO_ORIGINS = {
    "debian": {"Debian", "Debian-Security"},
    "ubuntu": {"Ubuntu"},
    "pop": {"Ubuntu", "pop-os-release", "system76"},
}
INDEX_LINE = re.compile(r"\s*-?\d+\s+(https?://\S+)\s+(\S+)\s+\S+\s+Packages\s*$")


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


def distribution_indexes(policy, os_id, codename):
    """Classify current distribution indexes using APT release metadata.

    Origin is a portability hint, not a substitute for APT authentication.
    """
    origins = DISTRO_ORIGINS.get(os_id, set())
    result = set()
    index = None
    for line in policy.splitlines():
        match = INDEX_LINE.fullmatch(line)
        if match:
            index = (match.group(1).rstrip("/"), match.group(2))
        elif index and line.strip().startswith("release "):
            fields = dict(item.split("=", 1) for item in line.strip()[8:].split(",") if "=" in item)
            if (codename and fields.get("o") in origins
                    and fields.get("n") in {codename, codename + "-security", codename + "-updates",
                                            codename + "-backports", codename + "-proposed"}):
                result.add(index)
            index = None
        elif not line.strip().startswith("origin "):
            index = None
    return result


def local_distribution_indexes():
    """Use the host's OS identity and release codename without executing shell files."""
    policy = read_command("env", "LC_ALL=C", "apt-cache", "-o", "Dir::Cache::pkgcache=",
                          "-o", "Dir::Cache::srcpkgcache=", "policy")
    release = os.freedesktop_os_release()
    return distribution_indexes(policy, release.get("ID", ""),
                                release.get("VERSION_CODENAME", release.get("UBUNTU_CODENAME", "")))


def public_key_material(path):
    """Read a bounded keyring and validate public OpenPGP packets using isolated GnuPG."""
    try:
        with Path(path).open("rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            data = stream.read(1024 * 1024 + 1)
        if not data or len(data) > 1024 * 1024:
            return None
        # Reject keybox files, secret packets and non-public packet types. GPG
        # validates the structure below; no key is imported into a real keyring.
        with tempfile.TemporaryDirectory(prefix="pyinfra-apt-key-") as home:
            command = ["gpg", "--no-options", "--homedir", home, "--batch", "--no-tty"]
            packets = subprocess.run(
                [*command, "--list-packets"], input=data, capture_output=True, timeout=15, check=True,
                env={**os.environ, "LC_ALL": "C"},
            ).stdout
            tags = re.findall(rb"^:([^:\n]+):", packets, re.MULTILINE)
            if not tags or b"public key packet" not in tags or not set(tags) <= {
                b"public key packet", b"public sub key packet", b"user ID packet",
                b"signature packet", b"user attribute packet",
            }:
                return None
            shown = subprocess.run(
                [*command, "--with-colons", "--show-keys"], input=data,
                capture_output=True, timeout=15, check=True,
            ).stdout
        fingerprints = sorted({line.split(b":")[9].decode("ascii")
                               for line in shown.splitlines() if line.startswith(b"fpr:")})
        if not fingerprints or not all(re.fullmatch(r"[A-F0-9]{40}|[A-F0-9]{64}", item)
                                       for item in fingerprints):
            return None
        # ASCII armor is stored directly; binary keys are represented by hex
        # so the existing literal inventory writer can commit both atomically.
        armored = data.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----")
        if (path.endswith(".asc") and not armored) or (path.endswith(".gpg") and armored):
            return None
        return {"public_data": data.hex(), "fingerprints": fingerprints}
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        return None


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


def source_plan(source, definitions, *, sync=False, urls=None, distro_indexes=()):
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
    usable = set(distro_indexes)
    missing = 0
    cached_keys = {}
    for definition in definitions:
        indexes = repository_indexes(definition)
        if indexes and indexes <= set(distro_indexes):
            continue
        identity = source_id(definition)
        if identity in known:
            for _, current in known[identity]:
                if current.get("enabled", True) and (current["key"].get("url") or current["key"].get("public_data")):
                    usable.update(repository_indexes(current))
            continue
        missing += 1
        url = (urls or {}).get(definition["key"]["path"])
        if not sync:
            continue
        path = definition["key"]["path"]
        if url:
            material = {"url": url}
        else:
            if path not in cached_keys:
                cached_keys[path] = public_key_material(path)
            material = cached_keys[path]
        if not material:
            continue
        name = "imported-" + sha256(repr(identity).encode()).hexdigest()[:16]
        if name in existing or name in additions:
            continue
        definition = {**definition, "key": {**definition["key"], **material}, "enabled": True}
        additions[name] = definition
        known[identity] = [(name, definition)]
        usable.update(repository_indexes(definition))
    print(f"APT sources: {missing} missing, {len(additions)} proposed.")
    if missing > len(additions):
        print("Warning: some sources were not imported; use --sync-sources, or review unsupported or unreadable public keys.")
    for name in sorted(additions):
        print(f"  Add APT source: {name}")
    return additions, usable
