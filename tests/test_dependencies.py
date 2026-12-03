"""Regression tests for the single Python dependency manifest."""

import tomllib
from pathlib import Path
from importlib.metadata import version

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
import yaml


ROOT = Path(__file__).resolve().parents[1]
PYINFRA_REQUIREMENTS = {
    "cyclopts": SpecifierSet(">=4,<5"),
    "python-dateutil": SpecifierSet(">2,<3"),
}


def test_declared_dependencies_are_exactly_pinned_and_installed():
    """Validate actual installed versions against the single manifest."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declarations = project["project"]["dependencies"] + project["dependency-groups"]["dev"]
    pins = {}
    for declaration in declarations:
        requirement = Requirement(declaration)
        name = canonicalize_name(requirement.name)
        assert name not in pins, name
        specifiers = list(requirement.specifier)
        assert len(specifiers) == 1 and specifiers[0].operator == "==", declaration
        assert "*" not in specifiers[0].version, declaration
        pins[name] = specifiers[0].version
        assert version(name) == pins[name], declaration

    for name, supported in PYINFRA_REQUIREMENTS.items():
        assert pins[name] in supported, f"{name}=={pins[name]} is incompatible with pyinfra"


def test_dependabot_updates_the_python_manifest():
    """Retain dependency updates and reviewed compatibility constraints."""
    config = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    python = next(update for update in config["updates"] if update["package-ecosystem"] == "pip")
    assert python["directory"] == "/"
    ignored = {entry["dependency-name"]: entry["update-types"] for entry in python["ignore"]}
    for name in PYINFRA_REQUIREMENTS:
        assert "version-update:semver-major" in ignored[name]
