.DEFAULT_GOAL := help

UV ?= uv
PYTHON ?= $(UV) run --locked python
PYTEST ?= $(PYTHON) -m pytest
PRE_COMMIT ?= $(UV) run --locked pre-commit
PYINFRA ?= $(UV) run --locked pyinfra
MKDOCS ?= $(UV) run --locked mkdocs

INVENTORY ?= inventory.py
DEPLOY ?= deploy.py
TARGET_ARGS ?= --limit @local

.PHONY: help sync lock lock-check hooks lint lint-advisory test compile docs check dry-run deploy

help:
	@echo "Available targets:"
	@echo "  sync       Install locked runtime and development dependencies"
	@echo "  lock       Refresh the dependency lockfile and requirements exports"
	@echo "  lock-check Verify the lockfile and compatibility exports"
	@echo "  hooks      Install pre-commit Git hooks"
	@echo "  lint       Run required pre-commit checks"
	@echo "  lint-advisory  Report advisory Pylint complexity findings"
	@echo "  test       Run pytest with a concise failure report"
	@echo "  docs       Build documentation in strict mode"
	@echo "  compile    Validate Python and shell syntax"
	@echo "  check      Run required checks and report advisory complexity findings"
	@echo "  dry-run    Preview deployment against selected targets"
	@echo "  deploy     Apply deployment against selected targets"

sync:
	$(UV) sync --locked --dev

lock:
	$(UV) lock
	$(UV) export --locked --no-dev --no-emit-project --no-hashes --no-annotate --no-header -o requirements.txt
	$(UV) export --locked --no-emit-project --no-hashes --no-annotate --no-header -o requirements-dev.txt

lock-check:
	$(UV) lock --check
	@set -eu; tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT; \
		$(UV) export --locked --no-dev --no-emit-project --no-hashes --no-annotate --no-header -o "$tmp/requirements.txt"; \
		$(UV) export --locked --no-emit-project --no-hashes --no-annotate --no-header -o "$tmp/requirements-dev.txt"; \
		diff -u requirements.txt "$tmp/requirements.txt"; \
		diff -u requirements-dev.txt "$tmp/requirements-dev.txt"

hooks:
	$(PRE_COMMIT) install

lint:
	$(PRE_COMMIT) run --all-files

lint-advisory:
	git ls-files -z -- '*.py' | xargs -0 -r $(PYTHON) -m pylint \
		--disable=all --enable=R0911,R0912,R0913,R0914,R0915,R0917

test:
	$(PYTEST) tests/ -q -ra --tb=short --junitxml=reports/pytest.xml \
		--cov --cov-report=term-missing --cov-report=xml:reports/coverage.xml

docs:
	$(MKDOCS) build --strict

compile:
	$(PYTHON) -m compileall -q tasks scripts files/scripts/translate.py
	bash -n files/dehydrated_hook.sh
	find files/scripts -type f ! -name '*.py' ! -path '*/__pycache__/*' -print0 | \
		xargs -0 -r -n1 bash -n

check: lock-check lint test compile docs
	@$(MAKE) lint-advisory || printf '%s\n' 'Advisory Pylint findings: review the output above.'

dry-run:
	$(PYINFRA) $(INVENTORY) $(DEPLOY) --dry --diff $(TARGET_ARGS)

deploy:
	$(PYINFRA) $(INVENTORY) $(DEPLOY) --diff $(TARGET_ARGS)
