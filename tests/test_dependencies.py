"""Regression tests for the single Python dependency manifest."""

import shlex
import subprocess
import tomllib
from importlib.metadata import version
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
PYINFRA_REQUIREMENTS = {
    "cyclopts": SpecifierSet(">=4,<5"),
    "python-dateutil": SpecifierSet(">2,<3"),
}


def test_declared_dependencies_are_exactly_pinned_and_installed():
    """Validate actual installed versions against the single manifest."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declarations = project["project"]["dependencies"] + project["project"]["optional-dependencies"]["dev"]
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


@pytest.mark.parametrize(("target", "command", "extra"), [
    ("sync", ["sync"], True),
    ("hooks", ["run", "pre-commit"], True),
    ("lint", ["run", "pre-commit"], True),
    ("lint-advisory", ["run", "python", "-m", "pylint"], True),
    ("test", ["run", "python", "-m", "pytest"], True),
    ("docs", ["run", "mkdocs"], True),
    ("docs-web", ["run", "mkdocs", "build", "--strict", "--config-file", "mkdocs-web.yml"], True),
    ("compile", ["run", "python", "-m", "compileall"], True),
    ("dry-run", ["run", "pyinfra"], False),
    ("deploy", ["run", "pyinfra"], False),
])
def test_make_selects_development_extra_only_for_development_tools(target, command, extra, monkeypatch):
    """Expand Makefile recipes without running installs or deployments."""
    for variable in ("PYTHON", "PYTEST", "PRE_COMMIT", "MKDOCS", "PYINFRA", "MAKEFLAGS", "MFLAGS"):
        monkeypatch.delenv(variable, raising=False)
    result = subprocess.run(
        ["make", "-n", "-f", str(ROOT / "Makefile"), "UV=uv-test", target],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    invocations = []
    for line in result.stdout.splitlines():
        if "uv-test" not in line:
            continue
        tokens = shlex.split(line.removesuffix("\\"))
        args = tokens[tokens.index("uv-test") + 1:]
        if extra:
            assert args[1:3] == ["--extra", "dev"], args
            args = args[:1] + args[3:]
        else:
            assert "--extra" not in args, args
        invocations.append(args)
    assert any(args[:len(command)] == command for args in invocations)
