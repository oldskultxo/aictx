PYTHON ?= python3
VENV ?= .venv
VENV_PYTHON := $(VENV)/bin/python
VENV_PIP := $(VENV_PYTHON) -m pip
AICTX_MODULE := PYTHONPATH=src $(VENV_PYTHON) -m aictx
VENV_READY := $(VENV)/.aictx-ready
# Editable installs pick up Python edits without reinstalling build dependencies.
INSTALL_INPUTS := pyproject.toml Makefile

.PHONY: impacted check-python venv init-from-local test smoke package-check wheel-install-check ci clean-smoke clean-temp

check-python:
	@$(PYTHON) -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' || { echo "aictx requires Python >= 3.11. Run with: make test PYTHON=python3.12"; exit 1; }

$(VENV_PYTHON): | check-python
	@if [ ! -x "$(VENV_PYTHON)" ]; then $(PYTHON) -m venv $(VENV); fi

$(VENV_READY): $(VENV_PYTHON) $(INSTALL_INPUTS)
	$(VENV_PIP) install --upgrade pip
	$(VENV_PIP) install --ignore-installed -e . pytest build
	@touch $(VENV_READY)

venv: $(VENV_READY)

init-from-local:
	PYTHONPATH=src .venv/bin/python -m aictx init --repo . --yes

BASE ?= HEAD
impacted: check-python $(VENV_READY)
	$(AICTX_MODULE) decision check --base "$(BASE)" --run $(VENV_PYTHON) -m pytest -q

test: check-python $(VENV_READY)
	$(VENV_PYTHON) -m pytest -q

clean-smoke:
	rm -rf .tmp/smoke-repo
	mkdir -p .tmp/smoke-repo

clean-temp:
	rm -rf .temp .tmp

smoke: check-python $(VENV_READY) clean-smoke
	$(AICTX_MODULE) init --repo .tmp/smoke-repo --yes --no-register
	$(AICTX_MODULE) internal boot --repo .tmp/smoke-repo >/dev/null
	$(AICTX_MODULE) internal packet --task "debug failing integration" >/dev/null
	$(AICTX_MODULE) internal execution prepare --repo .tmp/smoke-repo --task "review middleware behavior" --agent-id smoke-agent --execution-id smoke-prepare --files-opened src/a.py src/b.py --files-reopened src/a.py > .tmp/smoke-repo/prepared.json
	$(AICTX_MODULE) internal execution finalize --prepared .tmp/smoke-repo/prepared.json --success --validated-learning --files-opened src/a.py src/b.py --files-reopened src/a.py --result-summary "Smoke flow completed." >/dev/null
	$(AICTX_MODULE) report real-usage --repo .tmp/smoke-repo >/dev/null

package-check: check-python $(VENV_READY)
	$(VENV_PYTHON) -m build

wheel-install-check: check-python package-check
	set -e; WHEEL_PATH="$$( $(PYTHON) -c 'import pathlib,tomllib; print("dist/aictx-" + tomllib.loads(pathlib.Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"] + "-py3-none-any.whl")' )"; \
	test -f "$$WHEEL_PATH"; \
	TMP_VENV="$$(mktemp -d)/aictx-wheel-venv"; \
	$(PYTHON) -m venv "$$TMP_VENV"; \
	"$$TMP_VENV/bin/python" -m pip install --upgrade pip; \
	"$$TMP_VENV/bin/python" -m pip install "$$WHEEL_PATH"; \
	test "$$("$$TMP_VENV/bin/aictx" --version)" = "aictx $$( $(PYTHON) -c 'import pathlib,tomllib; print(tomllib.loads(pathlib.Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"])' )"; \
	"$$TMP_VENV/bin/aictx" --help >/dev/null; \
	"$$TMP_VENV/bin/aictx" decision check --all >/dev/null; \
	TMP_REPO="$$(mktemp -d)"; \
	"$$TMP_VENV/bin/aictx" init --repo "$$TMP_REPO" --yes --no-register; \
	"$$TMP_VENV/bin/aictx" transfer start wheel --goal "Installed package" --repo "$$TMP_REPO" && \
	"$$TMP_VENV/bin/aictx" transfer resume wheel --repo "$$TMP_REPO" && \
	"$$TMP_VENV/bin/aictx" internal boot --repo "$$TMP_REPO" >/dev/null

ci: test smoke wheel-install-check
	$(VENV_PYTHON) benchmarks/continuity.py
	$(MAKE) clean-temp
