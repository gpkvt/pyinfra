"""Regression tests for the read-only USBGuard policy exporter."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT


def load_usbguard_sync():
    """Load the command without running its CLI."""
    spec = importlib.util.spec_from_file_location(
        "sync_usbguard", ROOT / "files/scripts/sync-usbguard.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_usbguard_sync_preview_write_and_idempotency(tmp_path, capsys, monkeypatch):
    sync = load_usbguard_sync()
    (tmp_path / "group_data").mkdir()
    (tmp_path / "deploy.py").touch()
    monkeypatch.chdir(tmp_path)
    assert sync.find_repository_root() == tmp_path
    inventory = tmp_path / "group_data/@local.py"
    original = 'hostname = "example"\nusbguard = {"enabled": True, "rules": ["block"]}\n'
    inventory.write_text(original, encoding="utf-8")
    inventory.chmod(0o640)
    rules = tmp_path / "rules.conf"
    policy = '# Persistent rules\nallow id 1234:5678 serial "abc"\nreject id 4321:8765\n'
    rules.write_text(policy, encoding="utf-8")
    daemon = tmp_path / "daemon.conf"
    daemon.write_text(
        f"RuleFile={rules}\nImplicitPolicyTarget=reject\nPresentDevicePolicy=keep\n",
        encoding="utf-8",
    )
    args = ["--daemon-config", str(daemon)]
    sync.main(args)
    assert "Preview only" in capsys.readouterr().out
    assert inventory.read_text(encoding="utf-8") == original
    sync.main([*args, "--write"])
    updated = inventory.read_text(encoding="utf-8")
    assert updated.startswith('hostname = "example"\n')
    assert "'enabled': True" in updated
    assert "'implicit_policy': 'reject'" in updated
    assert "'present_device_policy': 'keep'" in updated
    assert updated.index("allow id") < updated.index("reject id")
    assert inventory.stat().st_mode & 0o777 == 0o640
    assert rules.read_text(encoding="utf-8") == policy
    before = inventory.stat().st_mtime_ns
    sync.main([*args, "--write"])
    assert "No changes." in capsys.readouterr().out
    assert inventory.stat().st_mtime_ns == before


def test_usbguard_sync_preserves_disabled_and_unrelated_settings():
    sync = load_usbguard_sync()
    source = 'other = undefined_function()\nusbguard = {"enabled": False, "custom": 7}\n'
    result = sync.update_inventory(source, {"rules": ["allow id 1234:5678"]})
    assert result.startswith("other = undefined_function()\n")
    assert "'enabled': False" in result
    assert "'custom': 7" in result
    assert "'enabled': False" in sync.update_inventory("other = 1\n", {"rules": ["block id *:*"]})
    with pytest.raises(ValueError):
        sync.update_inventory("usbguard = {}\nusbguard = {}\n", {})


@pytest.mark.parametrize("source", ["", "# empty\n", "42 allow id 1234:5678", "match id *:*"])
def test_usbguard_sync_refuses_invalid_or_empty_rules(source):
    sync = load_usbguard_sync()
    with pytest.raises(ValueError):
        sync.parse_rules(source)


@pytest.mark.parametrize("source", [
    "RuleFolder=/etc/usbguard/rules.d",
    "ImplicitPolicyTarget=invalid",
    "PresentDevicePolicy=invalid",
    "RuleFile=relative.conf",
    "RuleFile=/one\nRuleFile=/two",
])
def test_usbguard_sync_refuses_unsupported_daemon_config(source):
    sync = load_usbguard_sync()
    with pytest.raises(ValueError):
        sync.parse_daemon_config(source)


def test_usbguard_sync_reads_protected_policy_using_sudo_only(tmp_path, monkeypatch):
    sync = load_usbguard_sync()
    policy = tmp_path / "rules.conf"

    def denied(_path, **_kwargs):
        raise PermissionError("protected")

    def run(command, **kwargs):
        assert command == ["sudo", "--", "cat", "--", str(policy)]
        assert kwargs["check"] is True
        return subprocess.CompletedProcess(command, 0, stdout="allow id 1234:5678\n")

    monkeypatch.setattr(Path, "read_text", denied)
    monkeypatch.setattr(sync.subprocess, "run", run)
    assert sync.read_policy_file(policy) == "allow id 1234:5678\n"


def test_usbguard_sync_refuses_concurrent_inventory_edit(tmp_path):
    sync = load_usbguard_sync()
    inventory = tmp_path / "@local.py"
    inventory.write_text("changed = True\n", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        sync.write_inventory(inventory, "old = True\n", "new = True\n")
    assert inventory.read_text(encoding="utf-8") == "changed = True\n"
