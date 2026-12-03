"""Regression tests for published documentation content."""

import runpy
from pathlib import Path

from mkdocs.config.defaults import MkDocsConfig
from mkdocs.structure.files import Files

ROOT = Path(__file__).resolve().parents[1]


def test_homepage_uses_plain_markdown_for_technical_content():
    """The homepage has no custom landing-page or dated promotional sections."""
    homepage = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    config = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")

    assert "# gpkvt/pyinfra" in homepage
    assert "## Repository contents" in homepage
    assert "## Deployment" in homepage
    assert '<div class="site-hero"' not in homepage
    assert '<section class="changelog-section"' not in homepage
    assert "Changelog: changelog.md" in config


def test_changelog_page_is_generated_from_repository_changelog(tmp_path, monkeypatch):
    """Use one source, preserve links and pick up edits on each build."""
    hook = runpy.run_path(str(ROOT / "scripts" / "mkdocs_changelog.py"))
    on_files = hook["on_files"]
    monkeypatch.setitem(on_files.__globals__, "ROOT", tmp_path)
    source = tmp_path / "CHANGELOG.md"
    config = MkDocsConfig(config_file_path=str(ROOT / "mkdocs.yml"))
    config.load_dict({"site_name": "Test", "docs_dir": str(ROOT / "docs"),
                      "site_dir": str(tmp_path / "site")})
    errors, warnings = config.validate()
    assert not errors, errors
    assert not warnings, warnings
    for heading in ("First entry", "Updated entry"):
        source.write_text(f"# {heading}\n[Releasing](docs/releasing.md)\n", encoding="utf-8")
        files = on_files(Files([]), config)
        page = files.get_file_from_path("changelog.md")
        assert page.content_string == f"# {heading}\n[Releasing](releasing.md)\n"
    assert not (ROOT / "docs" / "changelog.md").exists()
    assert "Changelog: changelog.md" in (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert "scripts/mkdocs_changelog.py" in (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
