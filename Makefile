PYTHON ?= python3
VENV ?= .venv
PY := $(abspath $(VENV))/bin/python
READY := $(VENV)/.aictx-ready

.PHONY: venv test impacted smoke wheel-install-check ci

$(READY): pyproject.toml Makefile
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install -e . pytest build
	touch $@

venv: $(READY)

test: venv
	$(PY) -m pytest -q

impacted: venv
	$(PY) -m aictx decision check --base $(or $(BASE),HEAD) --run $(PY) -m pytest -q

smoke: venv
	$(PY) scripts/generate-agent-docs.py --check
	$(PY) -m aictx decision check --all
	$(PY) scripts/generate-agent-integrations.py
	git diff --exit-code -- integrations .agents .claude-plugin

wheel-install-check: venv
	@set -eu; tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	unset PYTHONPATH; \
	$(PY) -m build --outdir "$$tmp"; \
	$(PYTHON) -m venv "$$tmp/env"; \
	"$$tmp/env/bin/python" -m pip install --no-deps "$$tmp"/*.whl; \
	$(PY) scripts/check-wheel.py "$$tmp"/*.whl; \
	cd "$$tmp"; mkdir repo; cd repo; git init -q; \
	cli="$$tmp/env/bin/aictx"; "$$cli" --version; "$$cli" init; \
	"$$cli" transfer start wheel --goal "Installed package"; \
	"$$cli" transfer resume wheel; \
	touch src.py test.py; \
	"$$cli" decision add sample --why "Package smoke" --file src.py --test test.py; \
	"$$cli" decision check --all; \
	"$$cli" team add work --agent-id lead --file src.py --goal "Smoke"; \
	"$$cli" team claim work --agent-id codex

ci: test smoke wheel-install-check
