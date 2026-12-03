"""Regression tests for dependency manifest consistency and pyinfra compatibility."""

import re
import tomllib
from pathlib import Path

from packaging.specifiers import SpecifierSet
from packaging.version import Version


ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ("pyproject.toml", "requirements.txt", "requirements-dev.txt")
# pyinfra 3.11.2 dependency constraints; review when upgrading pyinfra.
PYINFRA_REQUIREMENTS = {
    "cyclopts": SpecifierSet(">=4,<5"),
    "python-dateutil": SpecifierSet(">2,<3"),
}


def test_python_dependency_versions_are_consistent_and_pyinfra_compatible():
    """All pinned versions agree and satisfy the reviewed pyinfra compatibility ranges."""
    versions_by_manifest = {}
    for filename in MANIFESTS:
        content = (ROOT / filename).read_text(encoding="utf-8")
        pins = {}
        for package in ("pyinfra", *PYINFRA_REQUIREMENTS):
            matches = re.findall(
                rf"\b{re.escape(package)}==([0-9][0-9A-Za-z.+-]*)",
                content,
            )
            assert len(matches) == 1, f"{filename}: expected one {package} pin"
            pins[package] = Version(matches[0])
        versions_by_manifest[filename] = pins

    reference = versions_by_manifest["pyproject.toml"]
    for filename, pins in versions_by_manifest.items():
        assert pins == reference, f"{filename}: dependency pins differ"
        for package, supported in PYINFRA_REQUIREMENTS.items():
            assert pins[package] in supported, (
                f"{filename}: {package}=={pins[package]} is incompatible "
                f"with pyinfra=={pins['pyinfra']}"
            )


def test_dependabot_excludes_incompatible_major_dependency_updates():
    """Ignore major updates until pyinfra supports them."""
    config = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    for package in PYINFRA_REQUIREMENTS:
        assert f"- dependency-name: {package}" in config
    assert config.count("- version-update:semver-major") >= len(PYINFRA_REQUIREMENTS)


def test_lock_records_runtime_and_development_dependencies():
    """Require resolved package versions and integrity hashes in the tracked lock."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    packages = {package["name"]: package for package in lock["package"]}
    requirements = project["project"]["dependencies"] + project["dependency-groups"]["dev"]
    for requirement in requirements:
        name, version = requirement.split("==", 1)
        assert packages[name]["version"] == version, name
    for name, package in packages.items():
        if name == project["project"]["name"]:
            continue
        assert package["source"] == {"registry": "https://pypi.org/simple"}, name
        artifacts = [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]
        assert artifacts, name
        assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", artifact["hash"]) for artifact in artifacts), name


def test_dependency_resolution_is_limited_to_linux():
    """Keep the lock aligned with the Linux deployment platform."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["tool"]["uv"]["environments"] == ["sys_platform == 'linux'"]
