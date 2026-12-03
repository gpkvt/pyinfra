"""APT source synchronization must preserve trust and reject unreproducible packages."""

from apt_sources_sync import discover_sources, key_urls, source_plan
from sync_inventory import assignment, merge_additions
from test_sync_inventory import load

import pytest


def test_discovery_and_explicit_key_mapping(tmp_path):
    """Import supported list and Deb822 definitions without reading keys."""
    directory = tmp_path / "sources.list.d"
    directory.mkdir()
    (directory / "vendor.list").write_text(
        "deb [signed-by=/etc/apt/keyrings/vendor.asc arch=amd64] https://vendor.example/deb stable main\n"
        "deb [trusted=yes signed-by=/etc/apt/keyrings/vendor.asc] https://bad.example/deb stable main\n"
    )
    (directory / "other.sources").write_text(
        "Types: deb\nURIs: https://other.example/deb\nSuites: stable\nComponents: main\n"
        "Signed-By: /etc/apt/keyrings/other.gpg\n\n"
        "Types: deb\nURIs: https://disabled.example/deb\nSuites: stable\nComponents: main\n"
        "Signed-By: /etc/apt/keyrings/disabled.gpg\nEnabled: no\n"
    )
    definitions = list(discover_sources(tmp_path))
    assert len(definitions) == 2
    assert source_plan("", definitions)[0] == {}
    urls = key_urls(["/etc/apt/keyrings/vendor.asc=https://vendor.example/key.asc"])
    added, usable = source_plan("", definitions, sync=True, urls=urls)
    assert len(added) == 1
    assert usable == {("https://vendor.example/deb", "stable/main")}
    updated = merge_additions("", "apt_sources", added)
    assert assignment(updated, "apt_sources")[0] == added
    assert source_plan(updated, definitions, sync=True, urls=urls) == ({}, usable)
    with pytest.raises(ValueError):
        key_urls(["/etc/apt/keyrings/vendor.asc=https://user:secret@vendor.example/key"])


def test_policy_requires_reproducible_candidate(monkeypatch):
    """Accept only indexes for the actual candidate, not an older available version."""
    apt = load("apt")
    query = apt["repository_candidates"]
    monkeypatch.setitem(query.__globals__, "read_command", lambda *_args:
                        "tool:\n  Candidate: 2\n  Version table:\n"
                        "     2 500\n        500 https://vendor.example/deb stable/main amd64 Packages\n"
                        "     1 500\n        500 https://deb.debian.org/debian stable/main amd64 Packages\n")
    assert query({"tool"}, {("https://deb.debian.org/debian", "stable/main")}) == set()
    assert query({"tool"}, {("https://vendor.example/deb", "stable/main")}) == {"tool"}
