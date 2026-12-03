"""VSCodium task regression tests."""

def test_vscodium_skips_installed_extension_query_for_empty_list(
    pyinfra_task_harness, monkeypatch,
):
    """An empty extension list must not query whether VSCodium is installed."""
    def unexpected_fact(*_args, **_kwargs):
        raise AssertionError("No installed-extension query is needed")

    monkeypatch.setattr(
        pyinfra_task_harness.host,
        "get_fact",
        unexpected_fact,
    )
    pyinfra_task_harness.load("vscodium.py", {
        "username": "tester",
        "vscodium": {"extensions": []},
    })

    assert not any(
        namespace == "server" and name == "shell"
        for namespace, name, _kwargs in pyinfra_task_harness.calls
    )



def test_vscodium_settings_schedule_only_drift(pyinfra_task_harness, monkeypatch):
    """Read-only check controls scheduling; unchanged settings schedule nothing."""
    harness = pyinfra_task_harness
    config = {"username": "tester", "homedir": "/home/tester",
              "vscodium": {"settings": {"editor.fontSize": 14}}}
    monkeypatch.setattr(harness.host, "get_fact", lambda *_args, **_kwargs: ["unchanged"])
    harness.load("vscodium.py", config)
    assert not harness.calls
    monkeypatch.setattr(harness.host, "get_fact", lambda *_args, **_kwargs: ["drift"])
    harness.load("vscodium.py", config)
    assert len(harness.calls) == 1
    namespace, name, kwargs = harness.calls[0]
    assert (namespace, name) == ("server", "shell")
    assert kwargs["_sudo_user"] == "tester"
    assert kwargs["commands"][0].endswith("--reconcile apply")
