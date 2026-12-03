"""Verify the shared harness itself does not hide state changes or missing facts."""

import pytest


def test_operation_results_are_independent_and_callbacks_are_deferred(pyinfra_task_harness):
    """Changing one operation must not make unrelated operations report changes."""
    from pyinfra.operations import files, server
    from pyinfra.operations.util import any_changed

    first = files.put(name="first", src="fixture", dest="/tmp/fixture")
    second = files.put(name="second", src="fixture", dest="/tmp/other")
    callback = any_changed(first)
    unrelated = any_changed(second)
    server.service(name="reload", service="example", _if=callback)
    assert not callback()
    assert not unrelated()
    first.changed = True
    assert callback()
    assert not unrelated()
    assert pyinfra_task_harness.operation_results[0][3] is first


def test_strict_facts_distinguish_empty_state_from_missing_fixture(pyinfra_task_harness):
    """An explicitly empty result is valid; a missing fixture is not."""
    from pyinfra.facts.server import Command

    harness = pyinfra_task_harness
    harness.enable_strict_facts()
    harness.explicit_facts["Command", "probe"] = ""
    assert harness.host.get_fact(Command, command="probe") == ""
    with pytest.raises(AssertionError, match="Unconfigured fact: Command"):
        harness.host.get_fact(Command, command="unknown")
    assert harness.fact_requests == [("Command", "probe"), ("Command", "unknown")]


def test_legacy_fact_fallbacks_are_visible(pyinfra_task_harness):
    """Existing smoke tests can retain defaults while exposing unconfigured queries."""
    from pyinfra.facts.server import Command

    harness = pyinfra_task_harness
    assert harness.host.get_fact(Command, command="unknown") == ""
    assert harness.unexpected_facts == [("Command", "unknown")]
