# ADR 0002 — Subagent manifest and loader

**Status:** Accepted **Date:** 2026-07-06

## Context

Downstream provisioning (the `agent_tools` Ansible role) must render the same
managed subagent contracts for multiple providers — Codex CLI, Claude Code, and
goose. Each provider requires a different native configuration format, but the
underlying model choices, sandbox modes, tool grants, and load-bearing
instruction prose must remain consistent across all of them.

Without a shared source of truth, each provider's rendering can drift
independently. Hard-coding expected values inside tests creates the same
problem: a model choice or directive can be weakened in the manifest and no
test will catch the regression. Over time, this silent drift degrades the
provisioned agents in ways that are difficult to attribute to a specific change.

## Decision

Publish a single provider-neutral manifest at `agents/subagents.yml` as the
public source of truth for the managed subagent definitions. Each entry carries
a shared `description` and `instructions` body alongside per-provider blocks
that downstream tooling renders into provider-native configuration files.

Introduce a small PyYAML-backed loader helper at `tests/subagent_manifest.py`
that reads the manifest with `yaml.safe_load` and performs structural
validation. The loader's public surface (`load_subagent_entries`,
`load_subagent_entry`, `load_provider`) raises typed errors (`OSError`,
`yaml.YAMLError`, `TypeError`, `LookupError`) at every structural boundary so
that a malformed manifest fails loudly. Deployment-contract regression tests
(`tests/test_subagent_definitions.py`) source their assertions directly from
the loader so any weakening of a model choice, sandbox mode, tool grant, or
directive surfaces as a test failure. A second suite
(`tests/test_subagent_manifest.py`) exercises the loader's typed-error contract
directly.

Adopt PyYAML (`pyyaml>=6.0.3`) as a development-only dependency for this
purpose, declared in the `[dependency-groups] dev` array of `pyproject.toml`.

### Addendum: provider inheritance semantics

**Date:** 2026-09-02

The manifest intentionally relies on provider-specific inheritance instead of
flattening every managed subagent to an isolated per-role registry. Claude Code
uses explicit per-role `mcpServers` allow-lists so the manifest can state the
minimum tool set directly: CodeGraph for every managed subagent, with Firecrawl
and DeepWiki only on the journeyman. Codex omits `mcp_servers`, and goose omits
`extensions`, so both providers inherit the complete credentialed parent
registry or session extension set that already exists in the host environment.

That choice keeps the secret-bearing parent configuration in one place and
avoids duplicating or serializing it into per-agent files. It also means Codex
and goose may expose additional parent MCPs beyond the minimum contract, so the
docs and tests must describe the inheritance boundary explicitly instead of
implying a narrower allow-list than the renderer actually enforces.

### Addendum: Natural Philosopher research tools

**Date:** 2026-10-24

This addendum extends the 2026-09-02 Claude access boundary for the
`natural-philosopher` role. Its evidence-led design remit in
[ADR 0004](adr-0004-natural-philosopher-for-evidence-led-step-design.md)
includes finding and comparing source material before proposing hypotheses,
evidence criteria, and delivery steps. CodeGraph supports repository research;
Firecrawl and DeepWiki support research across external documentation. The
Claude provider block may therefore include the Firecrawl and DeepWiki servers
and their matching `mcp__firecrawl__*` and `mcp__deepwiki__*` patterns
alongside the role's existing access, as it does for `journeyman`.

This role-specific extension qualifies the earlier statement that Firecrawl and
DeepWiki are available only to `journeyman`: those tools are now available to
both roles, while other managed subagents retain their existing access. This
addendum does not grant Firecrawl or DeepWiki to other roles. The parent client
must still provision each server and its credentials; these allow-list entries
do not provide credentials or expand the role's design-only authority.

### Addendum: Antigravity, declared scripts and a second renderer

**Date:** 2026-12-23

The manifest has two further keys. A subagent may carry an `agy` provider block
for Google Antigravity, and the document may carry an optional top-level
`agent_tools_subagent_scripts` list of the scripts that the subagents run. The
header comment of `agents/subagents.yml` defines both.

The playbook is no longer the only renderer. `scripts/agent_install/` renders
the manifest on hosts that Ansible does not manage, as
[ADR 0009](adr-0009-ansible-free-subagent-installer.md) records.

## Consequences

**Positives:**

- A single manifest is the authoritative source for all provider renderings;
  per-provider drift is structurally prevented.
- Tests fail loudly when a deployment contract is weakened, making regressions
  easy to attribute to a specific change.
- Typed errors from the loader localize manifest mistakes to the precise
  structural boundary that is violated.

**Costs and trade-offs:**

- A new development dependency (PyYAML) is introduced. It is not a runtime
  dependency, but it must be kept up to date alongside other dev tooling.
- The regression tests are coupled to the manifest's YAML shape and key names;
  a schema change requires updating both the manifest and the loader.
- The loader performs a degree of structural validation that a dedicated schema
  tool (for example a JSON Schema validator) could otherwise provide in a more
  declarative and maintainable form.
