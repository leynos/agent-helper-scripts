# ADR 0009 — A second renderer of the subagent manifest, held to the first

**Status:** Accepted **Date:** 2026-12-23

## Context

[ADR 0002](adr-0002-subagent-manifest-and-loader.md) made
`agents/subagents.yml` the source of the managed subagents, rendered downstream
by the `df12.agent_configs` Ansible modules. Hosts that Ansible does not manage
had only `install-sub-agents`, which wrote two Codex agents from inline copies
that had drifted from the manifest.

Running the Ansible modules from the installer would require ansible-core and a
collection checkout on every host.

## Decision

`install-sub-agents` renders the manifest itself, with a small Python package
under `scripts/agent_install/`, for claude, codex, droid and agy. It needs only
`uv`.

Its writers reproduce the playbook's deterministic writers byte for byte.
`make parity-check` holds them to that: it runs the subagent provisioning tasks
taken from the `agent_tools` role, with the collection's real modules, at the
df12-ansible commit in `tests/agent_install_parity/pin.toml`, and compares the
resulting files with the installer's. Lifting the tasks from the role also
covers the mapping from manifest fields to module parameters. The gate fetches
nothing and fails, rather than skips, without the checkout.

In Codex's `config.toml`, which belongs to the user, only the registry entries
of managed agents are enforced. Feature flags, agent limits and the warning
suppression are defaults, added when a key is missing, so the user's choice
wins. Writes take the sibling lock that the playbook's modules take.

The playbook does not manage agy, so its format follows the
[published documentation](https://antigravity.google/docs/subagents/). The
installer writes no `tools` list, because an unknown tool name can hang an agy
subagent.

## Consequences

- One command installs the agents and their scripts on an unmanaged host, and
  running it on a playbook-managed host leaves the shared files unchanged.
- The rendering exists twice. A change to the modules or the role reaches this
  repository when the pin moves, not before.
- The playbook's writers leave some control characters and line separators
  unescaped, which makes a file invalid or changes a value. The installer
  escapes them, so its output differs from the playbook's for those characters
  only.
- The playbook's writers turn a list nested directly in a list into a string,
  and an empty mapping in a list into null. The installer writes both as they
  are, at any depth, so its front matter differs from the playbook's for those
  shapes only.
- Like the playbook role, it refuses a script source that resolves outside its
  checkout, and a script path that a write would redirect. The pinned role
  predates the scripts step, so the parity gate does not compare the two yet.
- The installer is stricter than the playbook in five ways: it rejects a value
  of the wrong type that Ansible would coerce, it validates the whole manifest
  before writing anything, it refuses a Factory Droid file that is a symlink,
  where the playbook writes through the link, it refuses a key written twice in
  one mapping, where Ansible warns and keeps the last, and it refuses a Codex
  agent registered under the name of an `[agents]` setting, which the playbook
  would write over that setting.
- It refuses a Codex `config.toml` that is not valid TOML. Earlier releases
  could produce one, by appending a second `[features]` table; the installer
  removes that block before parsing, but only if the block is unedited.

## Addendum (2026-12-24): the role's scripts are now compared

The parity pin moved to `d8a8db7476570274443dd2b8f3ea8a6c76242d5f`, whose role
installs declared scripts. The statement above that the pinned role predates
the scripts step, so that the parity gate does not compare the two, no longer
applies. The installer now reserves the names of the executables the role owns.
The parity gate compares the files in `~/.local/bin`, their modes and the
retired ones, and checks the reserved names against the role's own lists.
