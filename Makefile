PYTHON ?= python3
VENV ?= .venv
NPM_CACHE ?= $(CURDIR)/.npm-cache
PIP_CACHE_DIR ?= $(CURDIR)/.pip-cache

.PHONY: install test lint typecheck run worker build-tracker tracker-check clean

install:
	$(PYTHON) -m venv $(VENV)
	PIP_CACHE_DIR=$(PIP_CACHE_DIR) $(VENV)/bin/pip install --upgrade pip
	PIP_CACHE_DIR=$(PIP_CACHE_DIR) $(VENV)/bin/pip install -e ".[dev]"
	cd web && npm install --no-audit --no-fund --cache $(NPM_CACHE)

test:
	$(PYTHON) -m pytest -q
	cd web && npx vitest run

lint:
	$(PYTHON) -m ruff check .
	cd web && npx tsc --noEmit

typecheck:
	cd web && npx tsc --noEmit

build-tracker:
	$(PYTHON) -m pulse.tracker_build

tracker-check:
	$(PYTHON) -m pulse.tracker_build --check

run:
	$(PYTHON) -m pulse.cli serve

worker:
	$(PYTHON) -m pulse.cli worker

clean:
	rm -rf .pytest_cache .ruff_cache .coverage
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	rm -rf web/.next web/node_modules/.cache
