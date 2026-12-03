"""Shared sync CLI and safety regression tests."""

import argparse

import pytest

from sync_common import add_sync_arguments, destination, finish, inventory_mapping, report_extensions, report_mapping


def test_sync_common_cli_and_atomic_write(tmp_path, capsys):
    """Preview is safe; writes preserve mode and reject stale destinations."""
    parser = argparse.ArgumentParser()
    add_sync_arguments(parser)
    directory = tmp_path / "group_data"
    directory.mkdir()
    path = directory / "@local.py"
    path.write_text("old\n", encoding="utf-8")
    path.chmod(0o640)
    args = parser.parse_args([])
    assert destination(args, tmp_path) == path
    finish(path, "old\n", "new\n", args.write)
    assert path.read_text() == "old\n"
    assert "Preview only" in capsys.readouterr().out
    finish(path, "old\n", "new\n", parser.parse_args(["--write"]).write)
    assert path.read_text() == "new\n"
    assert path.stat().st_mode & 0o777 == 0o640
    before = path.stat().st_mtime_ns
    finish(path, "new\n", "new\n", True)
    assert path.stat().st_mtime_ns == before
    with pytest.raises(ValueError, match="changed"):
        finish(path, "old\n", "other\n", True)
    with pytest.raises(SystemExit):
        parser.parse_args(["--write", "--dry-run"])
    link = directory / "workstation.py"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        destination(parser.parse_args(["--target", "workstation"]), tmp_path)


def test_sync_reporting_hides_values_and_reports_ids(tmp_path, capsys):
    """Report real differences, including commented-out and normalized IDs."""
    source = 'other = undefined()\nvscodium = {"extensions": ["Vendor.Tool", # "vendor.other"\n]}\n'
    before = inventory_mapping(source, "vscodium")
    report_extensions(before["extensions"], ["vendor.tool", "vendor.other"],
                      installed=2, normalize=True)
    report_mapping("Settings", {"private": "secret", "same": 1},
                   {"private": "new-secret", "added": 2, "same": 1})
    path = tmp_path / "@local.py"
    finish(path, source, source, False)
    output = capsys.readouterr().out
    assert "Add: vendor.other" in output
    assert "2 installed, 1 configured, 2 proposed, 1 added, 0 removed" in output
    assert "Normalize capitalization: 1" in output
    assert "Settings: 1 added, 0 removed, 1 changed, 1 unchanged." in output
    assert str(path) in output and "No changes." in output
    assert "secret" not in output and "private" not in output
    report_mapping("Preferences", {"browser.old": 1, "browser.update": "secret"},
                   {"browser.new": True, "browser.update": "new-secret"}, show_keys=True)
    output = capsys.readouterr().out
    assert "Add: browser.new" in output
    assert "Remove: browser.old" in output
    assert "Update: browser.update" in output
    assert "secret" not in output
