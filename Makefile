SHELL := /usr/bin/env
.SHELLFLAGS := bash -c

ROOT_SHELL_SCRIPTS := \
	$(wildcard add-* apt-* get-* install-* rust-*) \
	adr-serial-sweep \
	bootstrap-adapters \
	bootstrap-common \
	markdownlint \
	mdformat-all \
	notdeadyet \
	python-setup
SHELL_SCRIPTS := $(sort $(ROOT_SHELL_SCRIPTS) $(wildcard bin/*.sh) \
	$(wildcard skills/*/scripts/*.sh))
# Scripts the managed sub-agents run, installed from this directory.
AGENT_SCRIPTS := $(sort $(wildcard agents/scripts/*))
SHELLCHECK ?= shellcheck
HOME_PHASE_HELPERS != awk '\
	/^[[:space:]]*SELECTED_TOOLS=[(][[:space:]]*$$/ { in_tools=1; next } \
	in_tools && /^[[:space:]]*[)][[:space:]]*$$/ { in_tools=0; next } \
	in_tools && /^[[:space:]]*[[:alnum:]_-]+[[:space:]]*$$/ { print $$1 } \
	/SELECTED_TOOLS[+][=][(]/ { \
		line=$$0; \
		sub(/^.*SELECTED_TOOLS[+][=][(]/, "", line); \
		sub(/\).*$$/, "", line); \
		if (line != "") print line; \
	} \
' bootstrap-common
HOME_PHASE_SCRIPTS := rust-entrypoint-home $(HOME_PHASE_HELPERS)
HOME_PHASE_BOUNDARY_PATTERN := ^[[:space:]]*(apt-get|apt-update-if-stale|sudo|install|realpath|ln)([[:space:]]|$$)|/etc/apt|/usr/bin/ld|update-ca-certificates|/var/lib/apt
# The dev environment builds the pinned femtologging checkout, whose
# `.cargo/config.toml` selects the mold linker on Linux. A host without mold
# cannot link that build, and Cargo takes an assigned `RUSTFLAGS` instead of
# that `rustflags` table, so an empty value keeps the platform linker. A
# developer who exports `RUSTFLAGS`, or who installs mold, keeps their own
# setting. The prefix covers the three variables that resolve the project
# environment: pytest, skills-ref, and yamllint. Interrogate and the typos
# builder run from `uv tool` environments and never build the dependency.
# Both probes are overridable, so tests can pin the host shape without
# manipulating PATH: `make UNAME_S=Darwin` or `make MOLD=`.
UNAME_S ?= $(shell uname -s)
MOLD ?= $(shell command -v mold)
FEMTOLOGGING_LINK_ENV := $(if $(filter Linux,$(UNAME_S)),\
	$(if $(RUSTFLAGS),,$(if $(MOLD),,RUSTFLAGS=)),)

PYTHON_SCRIPTS := $(sort $(wildcard hooks/*.py scripts/*.py scripts/*/*.py tests/*.py tests/vidai_mock/*.py tests/agent_install_parity/*.py))
PYTEST := $(FEMTOLOGGING_LINK_ENV) uv run --group dev python -m pytest
# The spelling gate is the shared builder, pinned to a released tag. It owns the
# Typos version, the phrase corrections, and the generated typos.toml, so this
# repository carries no spelling helper of its own.
TYPOS_CONFIG_BUILDER_VERSION ?= v0.1.3
TYPOS_CONFIG_BUILDER := uv tool run --python 3.14 \
  --from "git+https://github.com/leynos/typos-config-builder.git@$(TYPOS_CONFIG_BUILDER_VERSION)" \
  typos-config-builder
REPO_TESTS := $(sort $(wildcard tests/test_*.py))
ENTRYPOINT_TESTS := $(filter tests/test_rust_entrypoints.py,$(REPO_TESTS))
TEST_TARGETS := $(REPO_TESTS)
SKILL_DIRS ?= $(sort $(dir $(wildcard skills/*/SKILL.md)))
SKILLS_REF := $(FEMTOLOGGING_LINK_ENV) uv run --group dev skills-ref
YAMLLINT := $(FEMTOLOGGING_LINK_ENV) uv run --group dev yamllint
SKILL_YAMLLINT_CONFIG := {extends: default, rules: {line-length: disable}}
# The Markdown gate calls the linter directly. The repository's own
# `markdownlint` wrapper covers the case where nothing has installed
# markdownlint-cli2, and the shared baseline this repository is moving to
# provisions it globally.
MDLINT ?= markdownlint-cli2
# `make fmt` and `make check-fmt` call mdtablefix directly. `--git` selects the
# Markdown files Git tracks and `--include-untracked` adds the untracked files
# Git does not ignore, so a new document is formatted before it is staged.
# Both modes need mdtablefix 0.6.1 or later; CI pins the version at the
# install-mdtablefix step.
MDTABLEFIX ?= mdtablefix
MDTABLEFIX_SELECT = --git --include-untracked
MDTABLEFIX_RULES = --wrap --renumber --breaks --ellipsis --fences
NIXIE ?= nixie
# The model-checking gate. The launcher pins the FizzBee release by digest in
# the suite manifest, judges every run fail-closed, and never needs the
# network once `make fizzbee` has fetched the release.
MODEL_CHECK := uv run --script scripts/model_check_cli.py
MODEL_SUITE ?= specs/pr-readiness/suite.toml
# The VidaiMock gate. The manifest pins the release by the digest of its archive
# and of the unpacked binary; `make vidaimock` is the one networked step, and
# the gate never needs the network once it has run.
VIDAIMOCK := uv run --script scripts/vidaimock_cli.py
VIDAIMOCK_PIN ?= tests/vidai_mock/pin.toml

# Test targets:
# - test-entrypoints: rust-entrypoint process tests using cuprum and cmd-mox.
# - test: full pytest suite for all repository tests.
# - ci: complete CI/CD gate sequence used by GitHub Actions.
# Model-checking targets:
# - fizzbee: fetch and verify the pinned checker (the one networked step).
# - model-check: the mandatory routine suite, part of `ci`.
# - model-check-extended: the routine suite plus the larger explorations.
.PHONY: all agent-script-lint clean check-fmt fmt markdownlint nixie lint typecheck syntax-check shell-syntax-check check-home-phase-boundary skill-frontmatter-lint skill-manifest-validate skill-manifest-check spelling test-entrypoints test ci interrogate fizzbee model-check model-check-extended vidaimock vidai-mock-check df12-ansible parity-check cyclopts-floor

all: ci

# Every gate `make ci` runs. CI supplies the Markdown gate with the
# markdownlint-cli2 action, which brings its own linter, so the workflow sets
# CI_SKIP_MARKDOWNLINT=1 rather than repeating the list and letting the two
# drift apart when a gate is added here.
CI_GATES := check-fmt markdownlint lint typecheck model-check vidai-mock-check parity-check test
ifeq ($(CI_SKIP_MARKDOWNLINT),1)
CI_GATES := $(filter-out markdownlint,$(CI_GATES))
endif

ci: $(CI_GATES)
	+$(MAKE) spelling

clean:
	@echo "clean: nothing to clean"

check-fmt:
	$(MDTABLEFIX) --check $(MDTABLEFIX_SELECT) $(MDTABLEFIX_RULES)

fmt:
	$(MDTABLEFIX) --in-place $(MDTABLEFIX_SELECT) $(MDTABLEFIX_RULES)
	$(MDLINT) --fix "**/*.md"

# Each gate is one command that discovers its own file list. Piping a producer
# into a checker reports the checker's status, so without pipefail a producer
# that fails, or that matches nothing, hands the checker an empty list and the
# gate passes having examined no file. scripts/gate_runner_cli.py raises
# instead, naming the gate, and fails when its tool is not installed.
markdownlint:
	@uv run --script scripts/gate_runner_cli.py markdownlint \
		--linter '$(MDLINT)'

# Not part of `ci`: nixie renders through an external Mermaid CLI (merman-cli or
# mmdc plus Chromium), which the CI runner does not provide.
nixie:
	@uv run --script scripts/gate_runner_cli.py nixie \
		--validator '$(NIXIE)'

# The installed wrapper is self-contained. Check its exact embedded module
# alongside the ordinary Python sources, even on a syntax-only gate run.
define extract_observer
directory=$$(mktemp -d) || exit 1; \
trap 'rm -f "$$directory/observer.py"; rm -rf "$$directory/__pycache__"; rmdir "$$directory"' EXIT; \
bash -ec 'source ./notdeadyet; printf "%s" "$$observer"' > "$$directory/observer.py" || exit 1; \
test -s "$$directory/observer.py" || exit 1
endef

syntax-check:
	@$(extract_observer); python3 -m py_compile $(PYTHON_SCRIPTS) "$$directory/observer.py"

shell-syntax-check:
	@bash -n $(SHELL_SCRIPTS)
	@for script in $(AGENT_SCRIPTS); do bash -n "$$script" || exit 1; done

agent-script-lint:
	@test -n "$(AGENT_SCRIPTS)" || { echo 'agent-script-lint: no scripts found' >&2; exit 1; }
	@command -v $(SHELLCHECK) >/dev/null || { echo 'agent-script-lint: $(SHELLCHECK) is not installed' >&2; exit 1; }
	@$(SHELLCHECK) $(AGENT_SCRIPTS)

check-home-phase-boundary:
	@awk 'BEGIN { forbidden = "$(HOME_PHASE_BOUNDARY_PATTERN)" } /^[[:space:]]*#/ { next } $$0 ~ forbidden { printf "%s:%d:%s\n", FILENAME, FNR, $$0; found=1 } END { exit found ? 1 : 0 }' $(HOME_PHASE_SCRIPTS)

# Interrogate measures docstring presence over the Python files it scans under
# INTERROGATE_TARGETS (it skips some path prefixes by default, so check a new
# file against the verbose report). Add a new Python directory to the targets.
# No `--python` pin: a managed interpreter would be downloaded, and a PyO3
# build could link it.
INTERROGATE_VERSION ?= 1.7.0
INTERROGATE_TARGETS ?= scripts tests skills
# Level 2 prints a MISSED row per undocumented definition, which the
# `interrogate` target fails on: the rounded percentage alone passes a lone gap.
INTERROGATE_FLAGS ?= -vv --fail-under 100
INTERROGATE = uv tool run \
	--from 'interrogate==$(INTERROGATE_VERSION)' interrogate

# Interrogate rounds its percentage to one decimal, so `--fail-under 100` alone
# passes a lone gap in a large repository; fail on any MISSED row as well.
interrogate: ## Enforce complete Python docstring coverage
	@$(extract_observer); \
	report="$$($(INTERROGATE) $(INTERROGATE_FLAGS) $(INTERROGATE_TARGETS) "$$directory/observer.py")"; \
	  status=$$?; \
	  printf '%s\n' "$$report"; \
	  test "$$status" -eq 0 || exit "$$status"; \
	  if printf '%s\n' "$$report" | grep -q '| *MISSED *|'; then \
	    printf '%s\n' 'interrogate: undocumented definitions remain; see the MISSED rows above' >&2; \
	    exit 1; \
	  fi

lint: interrogate syntax-check shell-syntax-check agent-script-lint check-home-phase-boundary skill-manifest-check

skill-frontmatter-lint:
	@set -euo pipefail; for skill_dir in $(SKILL_DIRS); do \
		skill_file="$${skill_dir%/}/SKILL.md"; \
		echo "yamllint $$skill_file frontmatter"; \
		awk 'NR == 1 { if ($$0 != "---") exit 1; print; next } $$0 == "---" { found = 1; print; exit } { print } END { if (!found) exit 1 }' "$$skill_file" | $(YAMLLINT) -d '$(SKILL_YAMLLINT_CONFIG)' -; \
	done

skill-manifest-validate:
	@set -eu; for skill_dir in $(SKILL_DIRS); do \
		echo "skills-ref validate $$skill_dir"; \
		$(SKILLS_REF) validate "$$skill_dir"; \
	done

skill-manifest-check: skill-frontmatter-lint skill-manifest-validate

typecheck: syntax-check
	@echo "typecheck: no static type checker configured (ran syntax-check)"

# The source is this checkout's own dictionary rather than the published copy
# on `main`, so a pull request that edits the shared base is gated against the
# base it proposes. `--scope all` keeps the whole tracked tree in the scan, as
# the retired recipe did.
spelling:
	@$(TYPOS_CONFIG_BUILDER) gate \
		--repository . \
		--source data/typos-oxendict-base.toml \
		--scope all

# `model-check` does not fetch the checker: a gate that downloaded its own
# tool would pass or fail on the network. It fails, naming `make fizzbee`,
# when the pinned release is absent or is not the pinned bytes.
fizzbee: ## Fetch and verify the pinned FizzBee release
	@$(MODEL_CHECK) install --suite $(MODEL_SUITE)

# The gate clears MODEL_CHECK_ONLY, which the launcher reads as `--only`, so an
# inherited subset cannot shrink it; a subset run exits non-zero in any case.
model-check: ## Run the mandatory model-checking suite
	@env -u MODEL_CHECK_ONLY $(MODEL_CHECK) check --suite $(MODEL_SUITE)

# Runs the routine suite as well, so it can never be run instead of it.
model-check-extended: ## Run the routine suite and the larger explorations
	@env -u MODEL_CHECK_ONLY $(MODEL_CHECK) check --suite $(MODEL_SUITE) --tier extended

# `vidai-mock-check` does not fetch the binary either: it runs the behavioural
# suite for the `vidai-mock` skill against the pinned release and fails, naming
# `make vidaimock`, when the binary is absent or is not the pinned bytes.
vidaimock: ## Fetch and verify the pinned VidaiMock release
	@$(VIDAIMOCK) install --pin $(VIDAIMOCK_PIN)

# The suite lives under tests/vidai_mock, which the `test` target's
# `tests/test_*.py` wildcard never reaches, so `make ci` runs it exactly once,
# here. It fails (never skips) when the pinned binary is missing.
vidai-mock-check: ## Validate the vidai-mock skill against the pinned VidaiMock
	@$(PYTEST) tests/vidai_mock -v

# `parity-check` compares `install-sub-agents` with the playbook's modules at a
# pinned df12-ansible commit. It never fetches: like the gates above it fails,
# naming `make df12-ansible`, when the checkout is absent.
df12-ansible: ## Fetch and verify the pinned df12-ansible commit
	@uv run --script scripts/df12_ansible_cli.py install

#
# The suite runs outside the project environment: ansible-core supports fewer
# Python releases than this repository does, so both are pinned here. The
# version is the one df12-ansible's CI installs.
ANSIBLE_CORE_VERSION ?= 2.20.5
PARITY_PYTHON ?= 3.13
PARITY_PYTEST = uv run --no-project --python $(PARITY_PYTHON) \
	--with 'ansible-core==$(ANSIBLE_CORE_VERSION)' --with pytest \
	--with 'pyyaml>=6.0.4' --with 'tomlkit>=0.13,<1' \
	python -m pytest --confcutdir=tests/agent_install_parity

parity-check: ## Compare install-sub-agents with the playbook
	@$(PARITY_PYTEST) tests/agent_install_parity -v

# The published Cyclopts examples declare `cyclopts>=4.3,<5`, while the dev
# group resolves the newest compatible release. This runs the contract tests
# against the declared floor so a lower bound the examples no longer support
# fails here rather than in a consumer that pinned it. It is not in
# `CI_GATES`: the workflow runs it as its own named step, so its log records
# the installed version.
CYCLOPTS_FLOOR ?= 4.3.0

cyclopts-floor:
	@uv run --group dev --with 'cyclopts==$(CYCLOPTS_FLOOR)' python -c \
		"import cyclopts; print('cyclopts', cyclopts.__version__)"
	@uv run --group dev --with 'cyclopts==$(CYCLOPTS_FLOOR)' \
		python -m pytest tests/test_scripting_standards_cyclopts_examples.py -v

# The tests build the pinned femtologging checkout, whose `.cargo/config.toml`
# selects the mold linker on Linux. A host without mold cannot link that build,
# and Cargo takes an assigned `RUSTFLAGS` instead of that `rustflags` table, so
# an empty value keeps the platform linker. A developer who exports `RUSTFLAGS`,
# or who installs mold, keeps their own setting.
FEMTOLOGGING_LINK_ENV := $(if $(filter Linux,$(shell uname -s)),\
	$(if $(RUSTFLAGS),,$(if $(shell command -v mold),,RUSTFLAGS=)),)

test:
	@$(PYTEST) $(TEST_TARGETS) -v

test-entrypoints:
	@$(PYTEST) $(ENTRYPOINT_TESTS) -v
