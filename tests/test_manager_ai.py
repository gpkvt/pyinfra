"""Regression coverage for installed AI model discovery."""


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


def test_inference_retries_only_rejected_mode_options(monkeypatch, tmp_path):
    """Retry explicit option failures, not model-loading errors."""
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
        if command[-1] == "--single-turn":
            return subprocess.CompletedProcess(command, 1, "", "error: invalid argument: --single-turn")
        assert command[-1] == "-st"
        return subprocess.CompletedProcess(command, 0, "Inference works.", "")

    monkeypatch.setattr(support.subprocess, "run", run)
    assert support.ai_setup_test(str(model))["status"] == "generated"
    assert calls == ["--single-turn", "-st"]


def test_setup_accepts_long_output_without_relaxing_description_limits(monkeypatch, tmp_path):
    """CLI banners and longer answers must not trigger the description length limit."""
    import subprocess  # pylint: disable=import-outside-toplevel
    import manager_support as support  # pylint: disable=import-outside-toplevel
    model = tmp_path / "model.gguf"
    model.touch()
    executable = tmp_path / "llama-cli"
    executable.touch()
    cache = tmp_path / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setattr(support, "llama_command", lambda: (str(executable),))
    output = "Model information. " * 40 + "Local inference works."

    def run(command, **kwargs):
        assert kwargs["timeout"] <= 90
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(support.subprocess, "run", run)
    assert support.ai_setup_test(str(model)) == {"status": "generated", "description": ""}
    assert not list(cache.rglob("*.json"))
    assert support.local_advice("Describe a task.", model_name=str(model))["status"] == "invalid-output"

    for output in ("", "   ", "invalid\x00text"):
        assert support.ai_setup_test(str(model))["status"] == "invalid-output"
