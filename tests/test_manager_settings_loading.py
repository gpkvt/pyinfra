"""Regression coverage for independent and resilient settings discovery."""
import ast

import pytest

import manager
import manager_support


@pytest.fixture(name="data_directory")
def data_directory_fixture(monkeypatch, tmp_path):
    """Use a disposable project and no real AI preferences."""
    monkeypatch.setattr(manager, "ROOT", tmp_path)
    monkeypatch.delenv("PYINFRA_MANAGER_INVENTORY", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("PYINFRA_MANAGER_MODEL", "")
    directory = tmp_path / "group_data"
    directory.mkdir()
    return directory


def test_ai_catalog_accepts_keyword_dictionary_keys(monkeypatch, data_directory):
    """A valid key such as proton.pass is not a valid Python expression."""
    path = data_directory / "node.py"
    source = "proton = {'pass': True, 'vpn': False, 'class': 'test'}\n"
    path.write_text(source, encoding="utf-8")
    calls = []

    def describe(expression, subject, cache_only):
        ast.parse(expression)
        assert subject == "configuration setting"
        assert cache_only
        calls.append(expression)
        return {"status": "cached", "description": "Optional feature"}

    monkeypatch.setattr(manager, "local_description", describe)
    rows = {row["path"]: row for row in manager.description_catalog("settings")}
    assert rows["proton.pass"]["value"] is True
    assert rows["proton.class"]["value"] == "test"
    assert rows["proton.vpn"]["description"] == "AI suggestion: Optional feature"
    assert calls == ["proton.vpn"]
    assert path.read_text(encoding="utf-8") == source


@pytest.mark.parametrize("broken", [b"private = 'synthetic-private-9427'\nvalue = (", b"\xff"])
def test_invalid_file_does_not_hide_other_settings(data_directory, broken):
    """Show safe per-file errors, not source contents or example substitutes."""
    invalid = data_directory / "bad.py"
    invalid.write_bytes(broken)
    (data_directory / "bad.py.example").write_text("feature = True\n", encoding="utf-8")
    valid = data_directory / "good.py"
    valid.write_text("enabled = False\n", encoding="utf-8")
    rows = manager.setting_catalog()
    errors = [row for row in rows if row["scope"] == "group_data/bad.py"]
    assert len(errors) == 1
    assert errors[0]["kind"] == "readonly"
    assert not errors[0]["editable"]
    assert errors[0]["value"] is None
    assert errors[0]["description"]
    assert "synthetic-private-9427" not in repr(rows)
    assert any(row["path"] == "enabled" and row["editable"] for row in rows)
    with pytest.raises(manager.ManagerError, match="Unknown"):
        manager.save_settings([{"id": "group_data/bad.py:feature", "expected": True,
                                "value": False, "present": True}])
    edit = {"id": "group_data/good.py:enabled", "expected": False,
            "value": True, "present": True}
    assert manager.save_settings([edit])
    assert not manager.save_settings([dict(edit, expected=True)])
    assert invalid.read_bytes() == broken
    assert valid.read_text(encoding="utf-8") == "enabled = True\n"


def test_invalid_example_does_not_hide_real_configuration(data_directory):
    """Ignore invalid defaults, never ignore a valid local value."""
    (data_directory / "node.py.example").write_text("feature = (\n", encoding="utf-8")
    (data_directory / "node.py").write_text("feature = False\n", encoding="utf-8")
    rows = manager.setting_catalog()
    assert any(row["kind"] == "readonly" and row["label"] == "Example unavailable" for row in rows)
    row = next(row for row in rows if row["path"] == "feature")
    assert row["editable"] and row["value"] is False
    assert manager.save_settings([{"id": row["id"], "expected": False, "value": True, "present": True}])


def test_unicode_comments_are_preserved(data_directory):
    """AST uses byte columns; Unicode text preceding comments must not truncate them."""
    target = data_directory / "node.py"
    target.write_text("name = 'éééééé'  # keep\nother = True  # another\n", encoding="utf-8")
    rows = {row["path"]: row for row in manager.setting_catalog()}
    assert rows["name"]["description"] == "keep"
    assert rows["other"]["description"] == "another"


def test_keyword_regression_with_real_ai_context(monkeypatch, data_directory):
    """Exercise real syntax sanitization with fake local inference, no engine needed."""
    (data_directory / "node.py").write_text("proton = {'pass': True, 'vpn': True}\n", encoding="utf-8")
    monkeypatch.setattr(manager_support, "model_status", lambda: {"status": "ready"})

    def advice(prompt, cache_only=False):
        assert cache_only
        assert "vpn" in prompt
        return {"status": "not-cached", "description": ""}

    monkeypatch.setattr(manager_support, "local_advice", advice)
    rows = manager.description_catalog("settings")
    assert {row["path"] for row in rows} == {"proton.pass", "proton.vpn"}


def test_settings_work_without_any_example_file(data_directory):
    """Real data is sufficient for discovery, editing and unchanged saves."""
    target = data_directory / "node.py"
    source = "feature = {'enabled': False, 'name': 'demo'}\nlabel = 'local'  # Local comment\n"
    target.write_text(source, encoding="utf-8")
    rows = {row["path"]: row for row in manager.description_catalog("settings")}
    assert set(rows) == {"feature.enabled", "feature.name", "label"}
    assert all(row["editable"] for row in rows.values())
    assert rows["label"]["description"] == "Local comment"
    assert rows["feature.name"]["description"] == ""
    edit = {"id": rows["feature.enabled"]["id"], "expected": False, "value": True, "present": True}
    assert manager.save_settings([edit])
    assert not manager.save_settings([dict(edit, expected=True)])
    assert target.read_text(encoding="utf-8") == source.replace("False", "True")
    assert not list(data_directory.glob("*.example"))


def test_description_generation_propagates_safe_failure_detail(monkeypatch, data_directory):
    """A rejected description explains why without returning raw output."""
    (data_directory / "node.py").write_text("feature = True\n", encoding="utf-8")

    def describe(source, subject, cache_only=False):
        assert source == "feature"
        assert subject == "configuration setting"
        if cache_only:
            return {"status": "not-cached", "description": ""}
        return {"status": "invalid-output", "description": "",
                "detail": "Generated answer has 501 characters; limit is 500"}

    monkeypatch.setattr(manager, "local_description", describe)
    assert manager.description_catalog("settings", cache_only=False, report_status=True) == {
        "description_catalog": True, "status": "invalid-output",
        "detail": "Generated answer has 501 characters; limit is 500",
    }
