"""Tests for deploying user scripts and system-wide command links."""

import hashlib
import subprocess
import sys

from conftest import ROOT


def test_scripts_are_synced_without_sudo_and_links_use_sudo(pyinfra_task_harness):
    """User-owned scripts stay in home while /usr/local/bin links use privilege."""
    pyinfra_task_harness.load("scripts.py", {
        "username": "tester",
        "usergroup": "users",
    })

    sync = next(
        kwargs for namespace, name, kwargs in pyinfra_task_harness.calls
        if namespace == "files" and name == "sync"
    )
    assert sync["src"] == "files/scripts/"
    assert sync["dest"] == "/home/tester/scripts/"
    assert sync["delete"] is False
    assert sync["user"] == "tester"
    assert sync["group"] == "users"
    assert sync["mode"] == "750"
    assert sync["_sudo"] is False

    expected = {
        str(path.relative_to(ROOT / "files/scripts"))
        for path in (ROOT / "files/scripts").rglob("*")
        if path.is_file()
    }
    links = [
        kwargs for namespace, name, kwargs in pyinfra_task_harness.calls
        if namespace == "files" and name == "link"
    ]

    assert len(links) == len(expected)
    assert {
        kwargs["target"].removeprefix("/home/tester/scripts/")
        for kwargs in links
    } == expected
    assert all(kwargs["_sudo"] is True for kwargs in links)
    assert all(kwargs["path"].startswith("/usr/local/bin/") for kwargs in links)


def test_retired_sync_cleanup_only_removes_exact_managed_copy(pyinfra_task_harness, tmp_path):
    """Check and apply against disposable files; preserve local edits and unrelated links."""
    module = pyinfra_task_harness.load("scripts.py")
    path = tmp_path / "sync-usbguard.py"
    link = tmp_path / "command"
    content = b"legacy utility\n"
    digest = hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()
    path.write_bytes(content)
    link.symlink_to(path)
    command = [sys.executable, "-c", module._CLEANUP_SYNC, str(path), str(link), digest]  # pylint: disable=protected-access
    assert subprocess.check_output([*command, "check"], text=True).strip() == "drift"
    assert path.exists() and link.is_symlink()
    path.write_bytes(b"local edit")
    assert subprocess.check_output([*command, "apply"], text=True).strip() == "preserve"
    assert path.exists() and link.is_symlink()
    path.write_bytes(content)
    assert subprocess.check_output([*command, "apply"], text=True).strip() == "removed"
    assert not path.exists() and not link.is_symlink()
    assert subprocess.check_output([*command, "check"], text=True).strip() == "unchanged"
    path.write_bytes(content)
    other = tmp_path / "unrelated"
    other.touch()
    link.symlink_to(other)
    assert subprocess.check_output([*command, "apply"], text=True).strip() == "unchanged"
    assert path.exists() and other.exists() and link.is_symlink()
