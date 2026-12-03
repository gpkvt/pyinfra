"""Regression tests for pinned runtime dependencies."""

from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet


ROOT = Path(__file__).resolve().parents[1]


def test_cyclopts_pin_matches_pyinfra_dependency_range():
    """Keep cyclopts on the supported 4.x line required by pyinfra."""
    requirements = (ROOT / "requirements.txt").read_text().splitlines()

    cyclopts = next(
        requirement for requirement in requirements
        if requirement.startswith("cyclopts==")
    )

    requirement = Requirement(cyclopts)
    pins = list(requirement.specifier)
    assert len(pins) == 1 and pins[0].operator == "=="
    assert pins[0].version in SpecifierSet(">=4,<5")


def test_python_dateutil_pin_matches_pyinfra_dependency_range():
    """Keep python-dateutil below 3 as required by pyinfra."""
    requirements = (ROOT / "requirements.txt").read_text().splitlines()

    dateutil = next(
        requirement for requirement in requirements
        if requirement.startswith("python-dateutil==")
    )

    requirement = Requirement(dateutil)
    pins = list(requirement.specifier)
    assert len(pins) == 1 and pins[0].operator == "=="
    assert pins[0].version in SpecifierSet(">2,<3")
