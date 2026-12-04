"""Regression tests for the shared documentation page layout."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"

INTRO_PAGES = (
    "architecture.md",
    "configuration.md",
    "deployment.md",
    "development.md",
    "docker.md",
    "feature-reference.md",
    "index.md",
    "pyinfra-manager.md",
    "secrets.md",
    "system.md",
    "samba.md",
    "tasks.md",
    "tasks-overview.md",
    "templates.md",
    "upstream.md",
)


def test_technical_pages_have_consistent_introductions():
    """Every technical guide starts with a concise, structured introduction."""
    for page in INTRO_PAGES:
        content = (DOCS / page).read_text()
        assert '<div class="page-intro" markdown>' in content, page
        assert '<div class="page-intro-grid">' in content, page
        assert content.count("page-intro-item") >= 3, page


def test_shared_page_intro_styles_are_responsive():
    """The shared intro component has desktop and mobile layouts."""
    stylesheet = (DOCS / "stylesheets" / "extra.css").read_text()
    intro = re.findall(r"(?m)^\s*\.page-intro\s*\{([^}]+)\}", stylesheet)
    grid = re.findall(r"(?m)^\s*\.page-intro-grid\s*\{([^}]+)\}", stylesheet)
    assert len(intro) == len(grid) == 1
    assert "grid-template-columns: minmax(0, 1fr);" in intro[0]
    assert "grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr));" in grid[0]
