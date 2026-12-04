"""Regression tests for safe CI workflows and documentation coverage."""

import ast
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
FEATURE_REFERENCE = ROOT / "docs" / "feature-reference.md"
MKDOCS = ROOT / "mkdocs.yml"
DEPLOY = ROOT / "deploy.py"


CHECK_COMMANDS = {
    "pytest.yml": "make test",
    "pre-commit.yml": "make lint",
    "docs.yml": "make docs",
}


def test_actions_workflows_run_validation_on_prs_and_main():
    """Checks run on PRs and main without deploying or publishing."""
    found = {path.name for path in WORKFLOWS.glob("*.yml")}
    found.update(path.name for path in WORKFLOWS.glob("*.yaml"))
    assert found == set(CHECK_COMMANDS) | {"publish-pages.yml"}

    for filename, command in CHECK_COMMANDS.items():
        workflow = yaml.safe_load((WORKFLOWS / filename).read_text(encoding="utf-8"))
        assert "main" in workflow["on"]["push"]["branches"], filename
        assert {"pull_request", "workflow_dispatch"} <= workflow["on"].keys(), filename
        assert workflow["permissions"] == {"contents": "read"}, filename
        assert workflow["concurrency"]["cancel-in-progress"] is True, filename
        steps = [step for job in workflow["jobs"].values() for step in job["steps"]]
        assert any(step.get("uses", "").startswith("actions/checkout@") for step in steps), filename
        assert any(step.get("uses", "").startswith("actions/setup-python@")
                   and step.get("with", {}).get("python-version") == "3.12" for step in steps), filename
        assert any(step.get("run") == "uv sync --extra dev" for step in steps), filename
        required = [step for step in steps if step.get("run") == command]
        assert required and all(not step.get("continue-on-error", False) for step in required), filename
        assert all(not job.get("continue-on-error", False) for job in workflow["jobs"].values()), filename
        assert all(job.get("permissions", {"contents": "read"}) == {"contents": "read"}
                   for job in workflow["jobs"].values()), filename
        assert all("peaceiris/actions-gh-pages" not in step.get("uses", "")
                   and "pyinfra inventory.py deploy.py" not in step.get("run", "")
                   and "make deploy" not in step.get("run", "") for step in steps), filename


def test_docs_validate_distribution_uv_compatibility():
    """Exercise the old uv version with the real documentation build."""
    workflow = yaml.safe_load((WORKFLOWS / "docs.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["legacy-uv"]
    commands = [step.get("run") for step in job["steps"]]
    install = commands.index("python -m pip install uv==0.4.21")
    sync = commands.index("uv sync --extra dev")
    build = commands.index("make docs")
    assert install < sync < build
    assert not job.get("continue-on-error", False)
    assert all(not step.get("continue-on-error", False) for step in job["steps"])


def test_only_complexity_is_an_advisory_ci_check():
    """Functional validation cannot be masked by continue-on-error."""
    for filename in CHECK_COMMANDS:
        workflow = yaml.safe_load((WORKFLOWS / filename).read_text(encoding="utf-8"))
        advisory = [step.get("run") for job in workflow["jobs"].values()
                    for step in job["steps"] if step.get("continue-on-error", False)]
        assert advisory == (["make lint-advisory"] if filename == "pre-commit.yml" else [])


def test_pytest_uploads_only_sanitized_results():
    """Keep raw failure messages out of retained artifacts."""
    workflow = yaml.safe_load((WORKFLOWS / "pytest.yml").read_text(encoding="utf-8"))
    steps = [step for job in workflow["jobs"].values() for step in job["steps"]]
    uploads = [step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@")]
    assert uploads
    assert {step["with"]["path"] for step in uploads} == {
        "reports/pytest-summary.xml", "reports/coverage.xml",
    }
    assert any("pytest_report.py" in step.get("run", "") for step in steps)


def test_pages_publication_is_manual_and_builds_main_before_publishing():
    """Publication requires explicit dispatch and a main-branch checkout."""
    workflow = yaml.safe_load((WORKFLOWS / "publish-pages.yml").read_text(encoding="utf-8"))
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"] == {"group": "pages-publish", "cancel-in-progress": False}
    job = workflow["jobs"]["publish"]
    assert job["permissions"] == {"contents": "write"}
    steps = job["steps"]
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@"))
    publish = next(step for step in steps if step.get("uses", "").startswith("peaceiris/actions-gh-pages@"))
    build = next(step for step in steps if step.get("run") == "make docs")
    assert any(step.get("run") == "uv sync --extra dev" for step in steps)
    assert checkout["with"]["ref"] == "main"
    assert steps.index(checkout) < steps.index(build) < steps.index(publish)
    assert not build.get("continue-on-error", False)
    assert publish["with"]["publish_branch"] == "gh-pages"
    assert publish["with"]["publish_dir"] == "./site"


def test_readme_badges_link_to_main_branch_check_results():
    """Automatic validation workflows have live main-branch status badges."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for filename in CHECK_COMMANDS:
        url = f"https://github.com/gpkvt/pyinfra/actions/workflows/{filename}"
        assert f"{url}/badge.svg?branch=main" in readme
        assert f"]({url})" in readme
    # Manual publication does not represent an automatic main-branch check.
    assert "actions/workflows/publish-pages.yml/badge.svg" not in readme


def test_feature_reference_covers_every_task_python_module():
    """The feature reference indexes every Python module below tasks/."""
    reference = FEATURE_REFERENCE.read_text(encoding="utf-8")
    modules = sorted((ROOT / "tasks").rglob("*.py"))

    missing = [
        path.relative_to(ROOT).as_posix()
        for path in modules
        if path.relative_to(ROOT).as_posix() not in reference
    ]

    assert not missing, f"Undocumented task modules: {missing}"


def test_feature_reference_documents_static_deploy_includes():
    """Every literal task include in deploy.py appears in the feature index."""
    tree = ast.parse(DEPLOY.read_text(encoding="utf-8"))
    includes = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "include"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
    }
    reference = FEATURE_REFERENCE.read_text(encoding="utf-8")

    missing = sorted(path for path in includes if path not in reference)
    assert not missing, f"Undocumented deploy includes: {missing}"


def test_feature_reference_is_in_mkdocs_navigation():
    """The complete feature index is reachable from the published site."""
    navigation = MKDOCS.read_text(encoding="utf-8")
    assert "Feature reference: feature-reference.md" in navigation
