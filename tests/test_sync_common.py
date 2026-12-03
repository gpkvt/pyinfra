"""Shared sync CLI and safety regression tests."""

import argparse

import pytest

from scripts.sync_common import add_sync_arguments, destination, finish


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
