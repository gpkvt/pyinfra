"""Regression tests for the read-only UFW synchronization utility."""

import ast
import runpy
import subprocess

import pytest

from conftest import ROOT


def load_sync():
    """Load the standalone utility without invoking its CLI."""
    return runpy.run_path(str(ROOT / "scripts/sync-ufw.py"))


def test_ufw_sync_excludes_managed_and_transient_rules(tmp_path, monkeypatch, capsys):
    """Only import manual rules; keep comments and avoid repeated writes."""
    sync = load_sync()
    group = tmp_path / "group_data"
    group.mkdir()
    (tmp_path / "deploy.py").touch()
    profiles = tmp_path / "files/ufw"
    profiles.mkdir(parents=True)
    (profiles / "local").write_text("[LocalSend]\nports=53317/tcp\n")
    inventory = group / "@local.py"
    original = 'other = undefined()\nufw = {\n    "ssh": "Allow",  # keep SSH\n}\n'
    inventory.write_text(original)
    (group / "workstation.py").write_text(
        'ufw = {"web": {"action": "Allow", "rule": "443/tcp"}}\n'
        'samba = {"allowed_networks": ["192.0.2.0/24"]}\n'
    )
    (group / "example.py.example").write_text('ufw = {"ssh": "Deny"}\n')
    monkeypatch.chdir(tmp_path)

    def cli(command, **kwargs):
        assert command == ["sudo", "--", "env", "LC_ALL=C", "ufw", "show", "added"]
        assert kwargs["check"]
        return subprocess.CompletedProcess(command, 0, stdout=(
            "Added user rules (see 'ufw status' for running firewall):\n"
            "ufw allow in 22/tcp\nufw allow to any port 443 proto tcp\n"
            "ufw allow from 192.0.2.0/24 to any port 445 proto tcp\n"
            "ufw allow 445/tcp\n"
            "ufw allow LocalSend\nufw deny 22/tcp comment 'manual rule'\n"
            "ufw deny in 22/tcp\nufw limit 2222/tcp\n"
        ))

    monkeypatch.setattr(subprocess, "run", cli)
    sync["main"]([])
    assert inventory.read_text() == original
    output = capsys.readouterr().out
    assert "1 to import, 5 managed/excluded, 1 duplicates, 1 unsupported/skipped" in output
    assert "+ Deny 22/tcp comment" in output
    assert "manual rule" in output
    assert "value hidden" not in output
    assert "+ Allow 445/tcp" not in output
    sync["main"](["--write"])
    updated = inventory.read_text()
    assert "# keep SSH" in updated
    assert updated.startswith("other = undefined()")
    mapping = ast.literal_eval(ast.parse(updated).body[1].value)
    assert mapping["ssh"] == "Allow"
    assert len(mapping) == 2
    assert {"action": "Deny", "rule": "22/tcp comment 'manual rule'"} in mapping.values()
    before = inventory.stat().st_mtime_ns
    sync["main"](["--write"])
    assert inventory.stat().st_mtime_ns == before
    assert "No changes." in capsys.readouterr().out


def test_ufw_sync_rejects_dynamic_inventory_and_preserves_noop():
    """Never evaluate computed rules or overwrite unrelated configuration."""
    sync = load_sync()
    with pytest.raises(ValueError):
        sync["literal_config"]("ufw = get_rules()", "ufw")
    with pytest.raises(ValueError):
        sync["literal_config"]("ufw = {}\nufw.update(extra)", "ufw")
    assert sync["update_inventory"]("other = True\n", []) == "other = True\n"
    updated = sync["update_inventory"]("other = True\n", [{"action": "Deny", "rule": "80/tcp"}])
    assert len(sync["literal_config"](updated, "ufw")[0]) == 1
    assert sync["rule_identity"]("Allow", "in from any to any port 22 proto tcp") == (
        "allow", ("22/tcp",),
    )


def test_ufw_diff_groups_rules_and_protects_credentials(capsys):
    """Render a complete rule per addition, not individual hashed fields."""
    from sync_common import report_inventory_changes  # pylint: disable=import-outside-toplevel
    sync = load_sync()
    original = "ufw = {}\n"
    updated = sync["update_inventory"](original, [
        {"action": "Allow", "rule": "from 192.0.2.0/24 to any port 22 proto tcp"},
        {"action": "Deny", "rule": "8080/tcp"},
        {"action": "Allow", "rule": "443/tcp comment password=test-credential-123"},
    ])
    report_inventory_changes(original, updated, diff=True)
    output = capsys.readouterr().out
    assert "+ Allow from 192.0.2.0/24 to any port 22 proto tcp" in output
    assert "+ Deny 8080/tcp" in output
    assert "test-credential-123" not in output
    assert "value hidden" in output


@pytest.mark.parametrize("rule,excluded", [
    ("allow 445/tcp", True),
    ("allow 445", True),
    ("allow 139/tcp", True),
    ("allow 137/udp", True),
    ("allow 138/udp", True),
    ("allow 137,138/udp", True),
    ("allow 440:450/tcp", True),
    ("allow Samba", True),
    ("allow microsoft-ds", True),
    ("allow in on eth0 to any port 445 proto tcp", True),
    ("allow from 2001:db8::/64 to any port 445 proto tcp", True),
    ("allow from 192.0.2.0/24 to any app Samba", True),
    ("deny 445/tcp", False),
    ("deny Samba", False),
    ("allow 445/udp", False),
    ("allow 1445/tcp", False),
    ("allow 443/tcp comment 'Samba 445'", False),
    ("allow out 445/tcp", False),
    ("allow from any port 445 to any port 443 proto tcp", False),
])
def test_samba_allowance_is_not_imported(rule, excluded):
    """Match destination service and protocol, not comments or source ports."""
    selected, counts = load_sync()["select_rules"]("ufw " + rule, set(), set())
    assert bool(selected) is not excluded
    assert counts["managed"] == int(excluded)


def test_existing_samba_rule_is_preserved():
    """Excluding new Samba allowances must not remove configured rules."""
    sync = load_sync()
    original = "ufw = {'existing': {'action': 'Allow', 'rule': '445/tcp'}}\n"
    selected, _ = sync["select_rules"]("ufw allow 445/tcp", set(), set())
    assert sync["update_inventory"](original, selected) == original
