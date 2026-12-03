"""Run selected real pyinfra tasks against an isolated temporary home."""

import getpass
import grp
import os
import re
import subprocess

import pytest

from conftest import ROOT


def run_deployment(inventory, deploy, home, *, dry=False):
    """Run the actual CLI without sudo or the normal host inventory."""
    command = ["pyinfra", str(inventory), str(deploy), "-y"]
    if dry:
        command.append("--dry")
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "LC_ALL": "C",
        "NO_COLOR": "1",
        "PYTHONPATH": str(ROOT),
    }
    result = subprocess.run(
        command, cwd=ROOT, env=env, capture_output=True, text=True,
        check=False, timeout=60,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    return output


def assert_no_changes(output):
    """Require the actual pyinfra summary, not just unchanged file contents."""
    plain = re.sub(r"\x1b\[[0-9;]*m", "", output)
    # pyinfra's results table reports Success (changed operations) and No Change.
    rows = [line for line in plain.splitlines()
            if re.match(r"\s*(?:\[@local\]|@local)\s+\d+", line)]
    assert rows, f"No pyinfra results row found:\n{plain}"
    fields = re.findall(r"\d+", rows[-1])
    assert len(fields) >= 3, rows[-1]
    assert int(fields[0]) == 0, rows[-1]


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_real_cosmic_deployment_is_read_only_in_preview_and_idempotent(tmp_path, mode):
    """Exercise the real COSMIC task, file operations and dry-run preparation."""
    home = tmp_path / "home"
    home.mkdir()
    inventory = tmp_path / "inventory.py"
    deploy = tmp_path / "deploy.py"
    deploy.write_text(
        "from pyinfra import local\n"
        f"local.include({str(ROOT / 'tasks/workstation/cosmic/appearance.py')!r})\n",
        encoding="utf-8",
    )
    config = {
        "homedir": str(home),
        "username": getpass.getuser(),
        "usergroup": grp.getgrgid(os.getgid()).gr_name,
        "workstation": {"cosmic": {"enabled": True, "appearance": {"enabled": True, "mode": mode}}},
    }
    inventory.write_text(f"ci = [('@local', {config!r})]\n", encoding="utf-8")
    target = home / ".config/cosmic/com.system76.CosmicTheme.Mode/v1/is_dark"
    expected = b"true\n" if mode == "dark" else b"false\n"

    run_deployment(inventory, deploy, home, dry=True)
    assert not (home / ".config").exists()
    run_deployment(inventory, deploy, home)
    assert target.read_bytes() == expected
    assert target.stat().st_mode & 0o777 == 0o644
    before = target.stat().st_mtime_ns
    output = run_deployment(inventory, deploy, home)
    assert_no_changes(output)
    assert target.stat().st_mtime_ns == before

    target.write_bytes(b"drift\n")
    run_deployment(inventory, deploy, home, dry=True)
    assert target.read_bytes() == b"drift\n"
    run_deployment(inventory, deploy, home)
    assert target.read_bytes() == expected
    assert_no_changes(run_deployment(inventory, deploy, home))
