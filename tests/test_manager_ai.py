"""Regression coverage for installed AI model discovery."""

import pytest


def test_ai_setup_discovers_models_without_enabling_ai(monkeypatch, tmp_path):
    """Reuse local candidates, ignoring partial downloads and invalid headers."""
    import manager_support as support  # pylint: disable=import-outside-toplevel
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("PYINFRA_MANAGER_MODEL", raising=False)
    directory = support.model_directory()
    assert not support.installed_models()
    assert not directory.exists()
    directory.mkdir(parents=True)
    payload = b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") + bytes(8) + b"tensor"
    preferred = directory / support.MODEL_FILENAME
    preferred.write_bytes(payload)
    other = directory / "other.gguf"
    other.write_bytes(payload)
    (directory / "partial.gguf.part").write_bytes(payload)
    (directory / "bad.gguf").write_bytes(b"not a model")
    external = tmp_path / "external.gguf"
    external.write_bytes(payload)
    monkeypatch.setattr(support, "model_download_status", lambda: {"download_ready": True})
    status = support.ai_setup_status()
    assert status["model"] == str(preferred)
    assert [item["path"] for item in status["models"]] == [str(preferred), str(other)]
    assert not status["download_ready"]
    assert status["status"] == "disabled"
    assert not support.ai_preferences_path().exists()
    monkeypatch.setenv("PYINFRA_MANAGER_MODEL", str(external))
    status = support.ai_setup_status()
    assert status["model"] == str(external)
    assert status["models"][0]["size"] == len(payload)
    assert status["models"][0]["path"] == str(external)
    assert preferred.read_bytes() == payload


@pytest.mark.parametrize("accepted,expected", [
    ("-st", ["--single-turn", "-st"]),
    ("--no-conversation", ["--single-turn", "-st", "--no-conversation"]),
    ("-no-cnv", ["--single-turn", "-st", "--no-conversation", "-no-cnv"]),
])
def test_inference_retries_only_rejected_mode_options(monkeypatch, tmp_path, accepted, expected):
    """Support newer single-turn CLI options without leaking engine diagnostics."""
    import subprocess  # pylint: disable=import-outside-toplevel
    import manager_support as support  # pylint: disable=import-outside-toplevel
    model = tmp_path / "model.gguf"
    model.touch()
    executable = tmp_path / "llama-cli"
    executable.touch()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(support, "llama_command", lambda: (str(executable),))
    calls = []

    def run(command, **kwargs):
        calls.append(command[-1])
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["timeout"] <= 90
        if command[-1] == accepted:
            return subprocess.CompletedProcess(command, 0, "Inference works.", "")
        return subprocess.CompletedProcess(command, 1, "", f"error: invalid argument: {command[-1]}")

    monkeypatch.setattr(support.subprocess, "run", run)
    assert support.ai_setup_test(str(model))["status"] == "generated"
    assert calls == expected

    def fail(command, **_kwargs):
        assert command[-1] == "--single-turn"
        return subprocess.CompletedProcess(command, 7, "", "synthetic-private-28391")

    monkeypatch.setattr(support.subprocess, "run", fail)
    result = support.ai_setup_test(str(model))
    assert result["status"] == "engine-error"
    assert result["exit_code"] == 7
    assert "synthetic-private-28391" not in repr(result)
    assert result["detail"]


def test_setup_accepts_long_generated_output_but_not_startup_only(monkeypatch, tmp_path):
    """Check a real answer rather than applying the description length limit."""
    import subprocess  # pylint: disable=import-outside-toplevel
    import manager_support as support  # pylint: disable=import-outside-toplevel
    model = tmp_path / "model.gguf"
    model.touch()
    executable = tmp_path / "llama-cli"
    executable.touch()
    cache = tmp_path / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setattr(support, "llama_command", lambda: (str(executable),))
    banner = "Model information. " * 40
    output = banner + "Inference works."

    def run(command, **kwargs):
        assert kwargs["timeout"] <= 90
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(support.subprocess, "run", run)
    assert support.ai_setup_test(str(model)) == {"status": "generated", "description": ""}
    assert not list(cache.rglob("*.json"))
    assert support.local_advice("Describe a task.", model_name=str(model))["status"] == "invalid-output"
    for output in (banner, "Reply with two words: inference followed by works.", "", "   ", "invalid\x00text"):
        assert support.ai_setup_test(str(model))["status"] == "invalid-output"


def test_model_discovery_respects_empty_override_and_aliases(monkeypatch, tmp_path):
    """An override remains authoritative; aliases do not hide the recommended file."""
    import manager_support as support  # pylint: disable=import-outside-toplevel
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("PYINFRA_MANAGER_MODEL", "")
    directory = support.model_directory()
    directory.mkdir(parents=True)
    model = directory / support.MODEL_FILENAME
    model.write_bytes(b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") + bytes(8) + b"tensor")
    (directory / "alias.gguf").symlink_to(model)
    monkeypatch.setattr(support, "model_download_status", lambda: {"download_ready": True})
    status = support.ai_setup_status()
    assert status["model"] == ""
    assert status["override"]
    assert status["status"] == "disabled"
    assert len(status["models"]) == 1
    assert status["models"][0]["recommended"]
    assert not status["download_ready"]


@pytest.mark.parametrize("diagnostic,expected", [
    ("error: unable to load model", "unable to load model"),
    ("ggml: failed to allocate buffer", "insufficient memory"),
    ("error while loading shared libraries", "required engine library"),
    ("error: permission denied", "permission denied"),
    ("error: invalid argument: --no-display-prompt", "unsupported CLI argument"),
    ("unexpected engine failure", "check model compatibility"),
])
def test_setup_reports_actionable_failure_without_raw_engine_logs(monkeypatch, tmp_path, diagnostic, expected):
    """Keep useful synthetic failure categories while omitting untrusted text."""
    import subprocess  # pylint: disable=import-outside-toplevel
    import manager_support as support  # pylint: disable=import-outside-toplevel
    model = tmp_path / "model.gguf"
    model.touch()
    executable = tmp_path / "llama"
    executable.touch()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(support.shutil, "which", lambda name: str(executable) if name == "llama" else None)

    def fail(command, **_kwargs):
        assert command[:2] == [str(executable), "cli"]
        assert "--single-turn" in command
        assert "--no-conversation" not in command
        return subprocess.CompletedProcess(command, 1, "", diagnostic + " synthetic-private-74129")

    monkeypatch.setattr(support.subprocess, "run", fail)
    result = support.ai_setup_test(str(model))
    assert result["status"] == "engine-error"
    assert result["exit_code"] == 1
    assert "code 1" in result["detail"]
    assert expected in result["detail"]
    assert "synthetic-private-74129" not in repr(result)
    ordinary = support.local_advice("synthetic", model_name=str(model))
    assert ordinary["status"] == "engine-error"
    assert "detail" not in ordinary
    assert "synthetic-private-74129" not in repr(ordinary)


def test_setup_accepts_colored_answer_without_relaxing_ordinary_validation(monkeypatch, tmp_path):
    """Formatting sequences must not make a valid synthetic response fail."""
    import subprocess  # pylint: disable=import-outside-toplevel
    import manager_support as support  # pylint: disable=import-outside-toplevel
    model = tmp_path / "model.gguf"
    model.touch()
    executable = tmp_path / "llama-cli"
    executable.touch()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(support, "llama_command", lambda: (str(executable),))
    output = "\x1b[32mInference works.\x1b[0m"

    def run(command, **_kwargs):
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(support.subprocess, "run", run)
    assert support.ai_setup_test(str(model)) == {"status": "generated", "description": ""}
    assert support.local_advice("Describe a task.", model_name=str(model))["status"] == "invalid-output"
    output = "\x1b[32mInference works.\x1b[0m\x00"
    assert support.ai_setup_test(str(model))["status"] == "invalid-output"
