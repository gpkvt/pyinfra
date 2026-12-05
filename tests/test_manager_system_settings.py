"""Regression coverage for repository-independent system setting catalogs."""
import pytest

import manager


def test_supported_locales_uses_generatable_utf8_names(tmp_path):
    """Do not offer unsupported or malformed locale names."""
    supported = tmp_path / "SUPPORTED"
    supported.write_text(
        "en_US.UTF-8 UTF-8\nnl_NL.UTF-8 UTF-8\nen_US ISO-8859-1\n"
        "bad/locale.UTF-8 UTF-8\ninvalid UTF-8\n", encoding="utf-8",
    )
    assert manager.supported_locales(supported) == ["C.UTF-8", "en_US.UTF-8", "nl_NL.UTF-8"]
    assert manager.supported_locales(tmp_path / "missing") == ["C.UTF-8"]


def test_system_choices_in_arbitrary_host_data(monkeypatch, tmp_path):
    """Scope names do not affect catalogs; preserve existing remote-only values."""
    monkeypatch.setattr(manager, "ROOT", tmp_path)
    monkeypatch.delenv("PYINFRA_MANAGER_INVENTORY", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    data = tmp_path / "host_data"
    data.mkdir()
    target = data / "custom-node.py"
    source = "timezone = 'Remote/Zone' # preserve\nlocale = 'remote.UTF-8'\nfeature = {'timezone': 'custom'}\n"
    target.write_text(source, encoding="utf-8")
    calls = []

    def zones():
        calls.append("timezone")
        return {"UTC", "Europe/Amsterdam"}

    monkeypatch.setattr(manager, "available_timezones", zones)
    monkeypatch.setattr(manager, "supported_locales", lambda: ["C.UTF-8"])
    rows = {row["path"]: row for row in manager.setting_catalog()}
    assert rows["timezone"]["kind"] == "choice"
    assert rows["timezone"]["value"] == "Remote/Zone"
    assert "Remote/Zone" in rows["timezone"]["choices"]
    assert rows["locale"]["value"] == "remote.UTF-8"
    assert rows["feature.timezone"]["kind"] == "text"
    assert calls == ["timezone"]
    edit = {"id": "host_data/custom-node.py:timezone", "expected": "Remote/Zone", "present": True}
    assert not manager.save_settings([dict(edit, value="Remote/Zone")])
    assert not (tmp_path / "state").exists()
    with pytest.raises(manager.ManagerError, match="supported"):
        manager.save_settings([dict(edit, value="Unknown/Zone")])
    assert target.read_text(encoding="utf-8") == source
    assert manager.save_settings([dict(edit, value="Europe/Amsterdam")])
    assert target.read_text(encoding="utf-8") == source.replace("Remote/Zone", "Europe/Amsterdam")
