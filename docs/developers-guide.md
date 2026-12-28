# Developers' Guide

This guide documents how the helper bootstrap is structured and what
maintainers must preserve when changing it. For user-facing bootstrap
configuration, see [docs/users-guide.md](users-guide.md).

## Bootstrap authority boundary

The Rust bootstrap is split by authority boundary:

1. The system phase configures APT repositories, APT packages,
   certificates, and optional global linker state.
2. The home phase clones `agent-helper-scripts` into a managed local checkout
   and executes the remaining helper scripts from that checkout.

This keeps non-cacheable system mutations separate from warm-cache-friendly
`$HOME` mutations while preserving branchable, inspectable helper logic.

The phase dispatcher is `rust-entrypoint`. It reads `RUST_ENTRYPOINT_PHASE` and
runs one of these modes:

- `system`
  - Runs `rust-entrypoint-system`.
  - Must not depend on durable warm `$HOME` state.
  - May mutate `/etc`, `/usr`, `/var/lib/apt`, APT repositories, packages,
    certificates, and linker state.
- `home`
  - Runs `rust-entrypoint-home`.
  - Must keep durable side effects under `$HOME`.
  - Must not run package-manager commands, use privilege escalation, or mutate
    machine-level package state.
- `both`
  - Runs `system` and then `home`.
  - Preserves the old one-shot bootstrap behaviour.

## Mandatory prerequisites

- `git` is required for the cloning-based helper bootstrap model.
- The system phase installs `git` automatically when it is missing, using
  `sudo` on non-root machines.
- If `HELPER_TOOLS_REPO_DIR` already exists and is not a Git checkout, the
  bootstrap treats that as an error and exits rather than deleting the path.

## Managed helper checkout

The home phase owns the durable helper checkout. It uses the shared variables
from `bootstrap-common`:

- `HELPER_TOOLS_REPO_URL`
  - Default: `https://github.com/leynos/agent-helper-scripts.git`
  - Controls the Git remote used by the managed helper checkout.
- `HELPER_TOOLS_REPO_BRANCH`
  - Default: `main`
  - Controls which branch `rust-entrypoint-home`, `install-hooks`, and
    `install-skills` fetch and reset to.
- `HELPER_TOOLS_REPO_NAME`
  - Default: derived from `HELPER_TOOLS_REPO_URL`
  - Used to derive the default clone path when no explicit directory override
    is provided.
- `HELPER_TOOLS_REPO_DIR`
  - Default: `${HOME}/git/${HELPER_TOOLS_REPO_NAME}`
  - Controls the filesystem path of the managed helper checkout.
  - `install-hooks` and `install-skills` respect this value, so the helper
    chain reuses a single checkout.

The system phase deliberately does not mutate `HELPER_TOOLS_REPO_DIR`. It
creates a temporary sparse checkout, uses it to run repository-owned system
helpers, and removes it on exit. This prevents a fresh system-layer bootstrap
from modifying a warm `$HOME` cache.

## Repository scratch sidecar boundary

The primary checkout remains the repository's coordination anchor and source of
committed changes. Linked Git worktrees belong under the repository-named
`<repository>.worktrees` sidecar, where Git worktree state remains managed by
the worktree workflow. Repository-specific experiments, recovery artefacts,
evidence and reproducible caches belong under the separate
`<repository>.scratch` sidecar. Short-lived process scratch that does not need
to survive a command or session belongs in the system temporary directory.

The [scratch layout contract](../skills/scratch/references/layout.md) is
authoritative for category placement, `scratch.toml` metadata, provenance,
retention and cleanup decisions. `git scratch`, from git-donkey, writes that
manifest; a change to its format or commands must be reflected in the contract
and the skill. `tests/test_scratch_skill_commands.py` runs the skill's
documented commands. It skips where `git scratch` is not installed, or where
process inspection holds a step. CI installs git-donkey at a pinned commit and
sets `REQUIRE_GIT_SCRATCH=1`, under which a missing or outdated command fails,
and so does a promotion, migration or removal that process inspection blocks.
Those tests pass `--reviewed-pid` only for the user's `systemd --user` and
`(sd-pam)` processes. Leave the variable unset on a host where other processes
of the same user cannot be inspected.

The `pr-babysitting` review workflow uses the same sidecar for its delivery
ledger and retained evidence: `active/pr-<number>-review/` holds coordination
state, ownership and unposted drafts, and `evidence/pr-<number>-review/` holds
retained logs and captures. See the
[review index reference](../skills/pr-babysitting/references/review-index.md#find-or-recover-the-ledger-and-index)
for recovery and retention rules.

## Bootstrap flags

The supported user-facing flags are documented in
[docs/users-guide.md](users-guide.md). Maintainers should preserve these
behavioural contracts:

- `RUST_ENTRYPOINT_PHASE`
  - Defaults to `both`.
  - Controls only the wrapper dispatch, not the selected helper list.
- `WITH_ADD_REPOSITORIES`
  - Defaults to `1`.
  - Controls whether `rust-entrypoint-system` runs `add-repositories`.
- `WITH_AI_TOOLING`
  - Defaults to `0`.
  - Adds `get-ai-tooling` to the selected helper list.
- `WITH_LETA_WORKSPACE_ADD`
  - Defaults to `1`.
  - Controls whether `get-github-tooling` runs `leta workspace add .`.
  - Should be disabled for generic warm-home seed images.
- `UBUNTU_APT_MIRROR`
  - Defaults to `http://mirror.math.princeton.edu/pub/ubuntu/`.
  - Controls the Ubuntu mirror written by the system phase.
- `WITH_TRACE`
  - Defaults to `0`.
  - Enables Bash xtrace in deployment entrypoints and helper scripts.
  - Keep tracing opt-in so normal bootstrap logs do not leak environment
    values.

## Helper package metadata

`install-required-apt-packages` reads package declarations from helper script
comments:

```bash
# requires-apt-packages: gh ripgrep fd-find
```

Metadata rules:

- Package names are whitespace-separated after the colon.
- Multiple metadata lines are allowed.
- Comma-separated package lists are not supported.
- Duplicate package names are deduplicated before installation.

`rust-entrypoint-system` runs this helper after `add-repositories`, so
repository-provided packages such as `gh` are available from configured APT
sources before the home phase starts.

Optional system packages such as `kopia`, `glow`, and best-effort Linux tracing
packages are also installed by `rust-entrypoint-system`. Root execution no
longer installs `sudo` as a convenience package; system-phase helpers detect
whether `sudo` is required at their call sites.

## Configuration patterns

### Test a helper branch

```bash
export HELPER_TOOLS_REPO_BRANCH=feature-branch
raw_url="https://raw.githubusercontent.com/leynos/agent-helper-scripts"
curl -fsSL "$raw_url/refs/heads/feature-branch/rust-entrypoint" \
  | bash -euo pipefail
```

### Reuse a non-default checkout path

```bash
export HELPER_TOOLS_REPO_DIR="$HOME/git/agent-helper-scripts-sandbox"
export HELPER_TOOLS_REPO_BRANCH=feature-branch
```

### Enable optional AI tooling

```bash
export WITH_AI_TOOLING=1
```

### Run phases explicitly

```bash
RUST_ENTRYPOINT_PHASE=system bash rust-entrypoint
RUST_ENTRYPOINT_PHASE=home bash rust-entrypoint
```

## Architectural rationale

The cloning-based approach replaces repeated repository-owned `curl | bash`
invocations with a managed checkout. That change was made so that:

- helper scripts execute from a known local tree after bootstrap starts,
- branch-specific helper changes are easy to test with one environment
  variable,
- repository-owned binaries and wrapper scripts can be installed from the same
  checkout,
- helper sub-scripts share one checkout path instead of drifting into multiple
  independent clones.

The phase split adds a second boundary: system helpers use a temporary
checkout, while home helpers use the durable managed checkout. Keep that
distinction visible when adding new bootstrap behaviour.

## Script responsibilities

### `notdeadyet`

The shared progress convention, external-owner mode and accepted sampled launch
estimate are recorded in
[ADR 0011](adrs/adr-0011-notdeadyet-progress-convention.md).

Keep the wrapper directly copyable. The Rust bootstrap installs this one file.
Bash snapshots its process identity and clock. It waits only for the
short-lived launcher to detach the relay before replacing itself with the
compiler. This lets the compiler reap all its children without waiting for a
relay that itself awaits compiler exit. The launcher closes inherited jobserver
and lease descriptors before starting Python under a two-second GNU `timeout`.
A Bash relay polls a private pipe every 200 ms until Python signals readiness.
If the compiler exits first, the relay stops at the next timeout. A stalled
interpreter therefore cannot hold the caller's standard error open. After
readiness the relay continues to check compiler completion between reads. It
bounds each diagnostic line write to 100 ms. At compiler exit, a final
`/bin/cat` drain allows up to 400 ms for late statistics, even if the detached
reporter stops responding. Compiler streams bypass this relay. Python checks
descriptors again before detaching. A pidfd tracks completion. The process
start time must match the wrapper sample to protect against PID reuse before
the pidfd opens. The observer compares the executable mapping, initial stack
and argument region in the wrapper's procfs statistics to detect replacement
without matching command text. It excludes observed pre-launch delays. The
monotonic clock is read after each successful image read. A first sample that
sees the compiler gives a conservative elapsed origin, but omits time since
`exec`; a prior wrapper sample is retained when the image changes. Because
procfs and clock reads cannot make the `exec` instant observable between
samples, delayed sampling can over- or undercount actual runtime. For example,
if the observer sees the wrapper at second 10, the wrapper executes the
compiler at second 12 and the observer resumes at second 13, the elapsed origin
is second 10. The five-millisecond retry interval cannot bound scheduling
delays. Use elapsed seconds for progress diagnostics only. Later pulses
accumulate from the selected origin. If the two images are indistinguishable,
reporting stays silent until exit. The clock uses Linux boot time throughout.
Verbose startup errors are bounded.

When composing with Buildlimits, set `RUSTC_HEARTBEAT_OWNER=external` so
`notdeadyet` uses `exec` with the original command and standard input. The
outer owner must supply both progress and cache composition. The wrapper starts
no observer and inserts no sccache layer. The
[`test_external_owner` case](../tests/test_notdeadyet.py) pins this boundary.

Sourcing the script exposes the Python module in the `observer` shell variable
without running the wrapper. The monitor builds a typed `Pulse` from the launch
sample, bounded interval, label and verbose settings. It supplies the reporter
with separate UTC and boot clocks. Only the boot clock measures elapsed time.
Each delayed wake produces one pulse before another full wait.

The wrapper and observer handle failures at these boundaries.

- Missing `timeout` or unreadable wrapper identity disables reporting.
  Bootstrap failure or timeout permits a bounded verbose warning from the
  background shell. The compiler runs independently.
- Bash reads `/proc/uptime` before launch. An unreadable clock sends a dash
  through the observer's private input. This means no timing sample.
- Invalid observer arguments fail parsing. An invalid interval selects 45
  seconds instead. The reporting thread renders clamp and fallback notices
  before its first wait.
- Descriptor enumeration errors abort observer setup. Individual close failures
  are ignored because the enumeration can include its own closed descriptor.
  Failed setup or detachment raises an error at the observer boundary. A failed
  fork also closes the compiler handle.
- A missing launch sample, three consecutive sampling errors or completion
  before launch detection returns `None`. This suppresses elapsed pulses while
  allowing verbose composition notices.
- The observer gives each nonblocking pipe write up to 100 ms to finish.
  Completion takes the same lock as active pulses, so an in-flight pulse
  finishes or times out before the observer emits statistics. A statistics
  timeout or launch error permits a verbose notice. The observer bounds both
  worker joins and exits even when stderr remains blocked.

The Bash policy units are `use_external_owner`, `select_compiler_chain`,
`extract_crate_label` and `launch_observer`. Cache selection writes a
caller-owned composition map containing a compiler, optional cache command and
fixed decision. `render_compiler_chain` renders that decision separately. Cache
settings never appear in its output. `snapshot_wrapper` reads the configured
procfs and uptime paths, writes a process and clock snapshot to its caller's
result variable, and returns failure when the wrapper identity cannot be
captured. `render_observer_options` writes the caller-owned option array from
the named configuration, rendered message and selected compiler. The launcher
receives the snapshot, configuration name, message and compiler command as
separate inputs. `relay_diagnostics` delegates parent-liveness checks,
individual line delivery and final draining to `parent_is_alive`,
`deliver_relay_line` and `drain_relay`. The startup-notice policy lives in
`relay_with_startup_notice`: it emits the bounded verbose notice only when
observer startup fails while the compiler is still alive. A timed-out line is
dropped while the next line remains eligible for delivery. Any other delivery
error ends the relay for that invocation. The compiler continues.

The embedded observer has five logical units with narrow function boundaries.
Process sampling uses `image_identity` and `await_launch`. Supervision uses
`detach_and_confirm_observer`, `detach_observer` and `prepare_observer`.
Scheduling and presentation use `Pulse`, `report` and `announce`. Diagnostic
transport uses `write_bytes` and `announce_readiness`. `monitor_request`
returns a `MonitorResult` that explicitly requests optional statistics only
after a ready observer completes. The entry point then starts the statistics
worker. `query_statistics` obtains the bounded command result, and
`deliver_statistics` writes the result or the fixed failure notice. The
composition root calls preparation, supervision and monitoring, then always
releases its handle.

These functions remain together in the installed file because the Rust
bootstrap copies one executable into unrelated projects. Extracting runtime
modules would require changing that installation contract. Function boundaries
and injected seams provide separation without adding runtime file discovery or
packaging. The embedded source loader extracts the installed bytes for tests,
so validation covers the same program a standalone installation executes.

`tests/test_notdeadyet_boundaries.py` exercises cache and label selection by
sourcing the wrapper and injects descriptor and handshake operations. It tests
relay recovery through a deadline-producing helper and explicit statistics
failure. External-owner replacement and observer launch use end-to-end
lifecycle tests because their contract includes process identity, signal
delivery and actual descriptor EOF. No temporary stdin files are created.

Exercise the embedded functions with `tests/test_notdeadyet_properties.py`.
`tests/notdeadyet_support.py` loads the Python observer embedded in the
single-file wrapper for monitor, clock and output tests. The wrapper supplies
the configured interval to Python, which owns both the 45-second default and
the invalid-value fallback. After the monitor returns, the entry point requests
optional statistics separately. `make syntax-check` and `make interrogate`
extract that same embedded module into temporary files. The lifecycle tests
inject failed and stalled interpreters and delayed launches. The direct Rust
and Cargo smoke tests keep shared compiler admission.

The standalone wrapper tests under `tests/` cover these boundaries.

- `test_notdeadyet_lifecycle.py` checks compiler streams, exit status and
  signals.
- `test_notdeadyet_diagnostics.py` exercises missing samples, cache notices and
  bounded delivery to stalled readers.
- `test_notdeadyet_monitor.py` checks the boot clock and UTC pulse timestamps.
- `test_notdeadyet_managed_process.py` checks stalled helpers and managed
  compilation. Its `test_real_managed_compiler_emits_heartbeat` case needs both
  `build-limits-rustc` and `rustc` on `PATH`. If either is missing, that case
  skips with `managed Rust admission and rustc are required`.
- `test_notdeadyet_statistics_ordering.py` checks that an in-flight pulse
  finishes before completion and cache statistics.
- `test_notdeadyet_child_reaping.py` checks that a compiler can reap its own
  children without waiting for the relay.
- `test_notdeadyet_output_snapshot.py` captures the rendered diagnostics.
- `test_notdeadyet_interval_arguments.py` checks the fallback for intervals
  that look like command-line options.

### Paired Buildlimits host acceptance

The default test job skips the cross-repository checks. Before merging a change
to the shared progress convention, run both suites manually on the proposed
pair and record the results against both commit IDs. Check out the exact
Buildlimits and agent-helper-scripts SHAs recorded by the paired PR and prepare
each repository's development environment. The Buildlimits host checks need
Linux with a user systemd manager. From the clean checkouts, run:

```sh
(cd "$B" && BUILD_LIMITS_HOST_ACCEPTANCE=1 \
  BUILDLIMITS_PROGRESS_WRAPPER="$A/notdeadyet" \
  .venv/bin/python -m pytest -q tests/test_progress_transport.py)
(cd "$A" && BUILDLIMITS_CONTRACT_PYTHON="$B/.venv/bin/python" \
  .venv/bin/python -m pytest -q tests/test_notdeadyet_buildlimits_contract.py)
```

Set `B` and `A` to the Buildlimits and agent-helper-scripts checkout paths. The
first command runs the adapter transport tests, including their opt-in systemd
case. The second runs the standalone wrapper comparisons against the
Buildlimits interpreter. Keep both checkouts on the pinned revisions while
recording the results so the paired evidence identifies the tested code.

### `rust-entrypoint`

- Dispatches to `rust-entrypoint-system`, `rust-entrypoint-home`, or both based
  on `RUST_ENTRYPOINT_PHASE`.

### `bootstrap-common`

- `clone_or_update_helper_tools_repo`
  - Ensures the target helper checkout exists.
  - Defaults to `HELPER_TOOLS_REPO_DIR`.
  - Fetches and resets to `HELPER_TOOLS_REPO_BRANCH` for existing clones.
  - Performs sparse checkout for repository-owned helper files and the
    `skills` tree.
- `install_helper_script`
  - Installs repository-owned helper executables from the managed checkout into
    `${HOME}/.local/bin`.
- `install_helper_symlink`
  - Installs a repository-owned helper as an absolute symlink into
    `${HOME}/.local/bin`.
  - Resolves a relative `HELPER_TOOLS_REPO_DIR` before creating the link.
- `apply_helper_sparse_paths <checkout_dir>`
  - Applies the shared `HELPER_TOOLS_SPARSE_PATHS` selection to an existing
    checkout.
  - Uses `git sparse-checkout set --skip-checks` on Git 2.37 or newer and the
    no-cone initialization path on older Git.
  - `clone_or_update_helper_tools_repo` applies it through this wrapper.
- `apply_helper_sparse_paths_with_extra <checkout_dir> [extra_paths...]`
  - Merges caller paths with the shared selection and applies the same
    Git-version and cone-mode handling.
  - `install-skills` and `install-hooks` use it to keep their own paths and the
    sweep modules together.
- `fs_symlink` (from `bootstrap-adapters`)
  - The guarded `ln -sfn` adapter used by `install_helper_symlink`.
- `build_selected_tools`
  - Builds the home helper list.
  - Adds `get-ai-tooling` when `WITH_AI_TOOLING=1`.
- `package_scripts_for_tools`
  - Selects `get-*` and `install-*` scripts for APT metadata scanning.
- `needs`
  - Returns true when the named command is absent from `PATH`.
  - Used as a lightweight guard: `if needs <cmd>; then ...; fi`.

### `get-python-tooling`

- Installs Python tools with `uv tool install`.
- Installs the `adr-serial-sweep` symlink with `install_helper_symlink`.
- Warms the sweep's PEP 723 interpreter and dependencies with
  `uv run --script ... --help` before installing the launcher.
- Runs with `set -euo pipefail`, so a failed warm-up or symlink creation fails
  a direct invocation instead of leaving a broken command visible.

### `rust-entrypoint-system`

- Configures Ubuntu APT sources using `UBUNTU_APT_MIRROR`.
- Installs hard bootstrap prerequisites.
- Clones a temporary sparse helper checkout without mutating
  `HELPER_TOOLS_REPO_DIR`.
- Runs `add-repositories` when enabled.
- Installs APT packages declared by selected helper script metadata.
- Installs optional system packages.
- Runs certificate updates.
- Applies `WITH_MOLD_LD_OVERRIDE` when requested.

### `rust-entrypoint-home`

- Updates shell profile PATH blocks and the current process PATH.
- Clones or updates `HELPER_TOOLS_REPO_DIR`.
- Installs user-level bootstrap tools.
- Runs the selected home helpers.
- Reapplies the shared sparse selection after the home helpers run. The
  installers normally merge the selection through the shared helper, but their
  direct fallbacks replace it when `bootstrap-common` is unavailable.
- Exits with status 1 when `scripts/adr_serial_sweep_cli.py` is absent after
  the restore, before the Kopia snapshot step.
- Performs Kopia repository connect, restore, and snapshot work when
  `KOPIA_BUCKET` is set.
- Must not run package-manager commands, privilege escalation, or mutate
  machine-level package state.

### `get-rust-tooling` Whitaker install

- `install_whitaker_tooling` does nothing unless `WITH_WHITAKER` is set.
- It installs `whitaker-installer` at `WHITAKER_INSTALLER_VERSION`, default
  `0.2.9`, with `cargo binstall --locked --no-confirm`.
- It always runs the installer with `--no-source-fallback`. 0.2.9 is the first
  release with the flag, so an override must name 0.2.9 or later. When a
  published lint library or Dylint tool archive is missing, the installer fails
  instead of compiling it.
- `--experimental` is added only when `WITH_WHITAKER_EXPERIMENTAL` is set.
- A failed download or a refused install prints the existing "Whitaker is not
  currently available" warning and lets the bootstrap continue, because
  Whitaker is optional in a developer environment.
- The estate's rule is that the lint suite is a rolling release that is never
  pinned, the installer is pinned to an exact version, and nothing is built
  from source. CI provisions Whitaker only through shared-actions'
  `install-whitaker`. This script is a developer-environment bootstrap that CI
  never runs, and concordat's `whitaker-provisioning` rule names it as an
  exemption for that route. It still follows the version pin and the
  no-source-build clause.
- `tests/test_get_rust_tooling_whitaker.py` extracts the function and drives it
  with stubbed `cargo` and `whitaker-installer`, asserting the commands it
  builds.

### `install-hooks`

- Reuses the managed helper checkout path when `HELPER_TOOLS_REPO_DIR` is
  exported.
- Sources `bootstrap-common` when it is present and merges its `hooks` and
  `bin` paths with the shared selection through
  `apply_helper_sparse_paths_with_extra`; falls back to a direct
  `git sparse-checkout set` when the helper is unavailable.
- Fetches the requested helper branch before copying hook files.
- Copies repository hook files into `~/.claude/hooks`; it no longer registers
  any hook in Claude Code settings. The post-turn quality stop hook moved to
  its own project: <https://github.com/leynos/post-turn-quality-stop-hook>.

### `install-skills`

- Sources `bootstrap-common` when it is present. The helper checkout is first
  narrowed to `skills` for the clone or update, then `skills` and `agents` are
  reapplied with the shared selection through
  `apply_helper_sparse_paths_with_extra`. Without the helper it falls back to a
  direct `git sparse-checkout set skills agents`; that fallback does not
  restore the shared paths, so the checkout may lack
  `scripts/adr_serial_sweep_cli.py`.
- Sets `skills` and `agents` together, replacing the previous separate
  `git sparse-checkout add agents` step.
- Clones or updates the `rust-skill`, `python-skill`, `rescript-skill` and
  `typescript-skill` catalogues with sparse checkouts and copies their skills.
- Moves an existing catalogue checkout to the default branch currently
  advertised by the remote; a stale local `origin/HEAD` is not trusted.
- Fetches the default branch into `FETCH_HEAD` without rewriting existing
  remote-tracking refs, so a stale ref that alone retains an old commit
  survives a refused update.
- Deepens a shallow catalogue checkout with `fetch --unshallow` before the
  ancestry check, still without rewriting remote-tracking refs.
- Refuses a catalogue checkout with uncommitted tracked changes or commits that
  are neither on the remote default branch nor the tip of a current remote
  branch, naming the checkout and the remedy.
- Splits those duties across four internal helpers: `read_remote_catalogue_refs`
  reads the remote's advertised refs, `advertised_default_branch` resolves the
  default from that output, `is_remote_branch_tip` decides whether a commit is
  currently published, and `require_safe_catalogue_update` refuses unsafe
  checkouts. `tests/test_install_skills_properties.py` exercises the resulting
  invariant over generated repository states.
- Uses the existing `~/.agents/skills` directory when present, with
  `~/.codex/skills` as the fallback. Also copies to `~/.claude/skills`.
- Reuses the managed helper checkout path when `HELPER_TOOLS_REPO_DIR` is
  exported.
- Keeps both `skills` and `agents` in the managed checkout's sparse paths,
  adding `agents` to older skills-only checkouts before copying skills. The
  retained `agents/subagents.yml` supplies provider-neutral role definitions to
  workflow skills that consult the manifest; agent definitions are not copied
  into the user skill directories.
- Delivers the `vidai-mock` skill from the managed helper checkout. The
  installer no longer clones the standalone `leynos/vidai-mock-skill`
  repository: it was copied after the helper checkout's own skills, so the
  older copy would have overwritten the shipped skill on every run.
- Delivers the `nextest` skill from the managed helper checkout for the same
  reason. The `leynos/nextest-skill` clone was removed because its
  `copy_skills` call also ran after the helper checkout's own skills, so the
  external copy won on every run.

### `vendor_tagged_guides` and `vendor_tagged_guides_cli`

The vendoring tool is a package and a front end.
`scripts/vendor_tagged_guides/` holds the conversion and imports nothing beyond
the standard library, so its behaviour can be tested without a subprocess, a
network, or a checkout of the upstream repository. The package splits the work
by concern: `config` validates an import, `masking` finds protected text,
`links` rewrites destinations, `note` inserts the provenance record,
`exemptions` adds Markdown-lint exemptions, `pipeline` composes them, and
`filesystem` names the inspections, reads, writes, and restores they perform.
The public API is re-exported by the package's `__init__`.
`scripts/vendor_tagged_guides_cli.py` is a PEP 723 script that adds the command
line and the only process boundary in the tool.

The two halves have different interpreter requirements. The core package
imports nothing beyond the standard library, so it runs under Python 3.13 or
later, like the rest of the repository. The front end's PEP 723 header requires
Python 3.14 or later, and `uv run --script` selects that interpreter even when
the checkout's own Python is older. A caller that imports the package therefore
does not inherit the front end's requirement.

The core exposes a frozen `VendorConfig` dataclass, a `VendorError`, and a
`VENDOR_ERRORS` tuple of the errors a caller may report, following the same
shape as `gate_runner.GATE_ERRORS`. `validate` checks the configuration before
the first file is written. Both `validate` and `vendor` take an optional
`filesystem` argument, defaulting to `LocalFileSystem`, which performs each
operation through `pathlib`. A test supplies a subclass that records a write or
fails one read, write, or restore, so a failure reaches the code under test
through the boundary instead of replacing `Path` methods for the whole process.
Validation only inspects and resolves paths; it never writes or removes a file.
Before the first write, `vendor` records each output's previous bytes from the
path's own mode, so an output that is a symbolic link is refused and an
inspection failure is reported rather than read as an absent file. `convert`
rewrites one document. `long_lines` and `insert_exemptions` decide where the
consumer's Markdown gate needs a bounded MD013 exemption. `vendor` composes
them. It validates the configuration and converts every mapping before it
writes any output, so a source that cannot be converted leaves the consumer's
directory untouched. It then writes each mapping, optionally runs an injected
`format_files` callable, inserts exemptions, runs the formatter again, and
refuses the result unless the second formatting pass changed nothing. The
fixed-point check is what makes a rerun at the same tag reproducible. Once
writing has begun, a failure attempts to restore the previous outputs, but
restoration is best effort rather than guaranteed: every remaining output is
still attempted, and a restore that fails is reported together with the
original failure.

Conversion masks fenced code, inline code, comments, and footnotes before it
looks for links, so none of their contents can be rewritten. Inline links and
link reference definitions keep their label, angle delimiter, title, and
fragment; only the destination changes. A destination that is relative to the
upstream source directory becomes a `blob` URL at the pinned tag, a trailing
slash becomes a `tree` URL, and an image becomes a `raw.githubusercontent.com`
URL. A definition used by a reference-style image is rewritten as an image
source, whether the image writes the label in full, collapsed, or shortcut
form; when a link shares the same definition, the image form wins because a
`blob` URL renders as a broken image while a `raw` URL still resolves when
followed as a link. An unterminated inline destination is not an inline image,
so `![alt](unterminated` falls back to the shortcut reference `![alt]`; an
empty destination, `![alt]()`, stays inline. A destination naming another file
in the mapping becomes the local output filename instead, so the vendored
guides link to each other rather than to the upstream tag. The note is inserted
below the first level-one heading outside protected text, so a heading inside a
fence, an HTML comment, an inline code span, or a footnote definition is not
chosen; a source that already carries the note is refused, so the note cannot
stack.

The front end names the command with Cyclopts and runs the consumer's formatter
through cuprum rather than `subprocess`. Cyclopts derives each environment name
from the option's flag, not its Python parameter, so the variables are
`VENDOR_TAGGED_GUIDES_TAG`, `VENDOR_TAGGED_GUIDES_REPOSITORY`,
`VENDOR_TAGGED_GUIDES_SOURCE`, `VENDOR_TAGGED_GUIDES_OUTPUT`,
`VENDOR_TAGGED_GUIDES_MAP`, `VENDOR_TAGGED_GUIDES_PROJECT`,
`VENDOR_TAGGED_GUIDES_SOURCE_PATH`, `VENDOR_TAGGED_GUIDES_LINE_LENGTH`,
`VENDOR_TAGGED_GUIDES_CODE_LINE_LENGTH`, `VENDOR_TAGGED_GUIDES_FORMAT`, and
`VENDOR_TAGGED_GUIDES_FORMATTER`; in particular the list is `_MAP`, not
`_MAPPING`, and the boolean is `_FORMAT`, not `_RUN_FORMATTER`. The list value
splits on whitespace and the boolean accepts `true` or `false`. The default
formatter is the repository's `mdtablefix` invocation; `--formatter` and
`--no-format` replace or disable it. A missing executable and a non-zero status
both leave the front end as one diagnostic line, like the gate runner's own
boundary.

The exemption pass assumes the shared Markdown baseline: non-strict MD013, with
headings and tables excluded from the length check, and the prose limit applied
outside fenced code. `--line-length` and `--code-line-length` move the two
limits, for a consumer whose baseline differs in the numbers; they do not make
the tool understand an arbitrary Markdown-lint configuration, and the other
assumptions stay fixed.

The front end takes these options:

- `--tag`: the upstream revision every relative link is pinned to.
- `--repository`: the upstream project in `owner/name` form.
- `--source`: the directory holding the upstream files, resolved from the
  caller's working directory.
- `--source-path`: the same directory relative to the upstream repository root;
  defaults to `docs`, and the pinned links are built from it.
- `--output`: the directory the converted files are written to; defaults to
  `docs`.
- `--map SRC=OUT`: repeatable; one file to convert and the bare filename to
  write. At least one mapping is required.
- `--project`: the display name in the note; defaults to the repository name.
- `--line-length`: the prose limit the exemption pass applies; defaults to 80.
- `--code-line-length`: the limit it applies inside fenced code; defaults to
  120.
- `--no-format`: skip the formatter when the output is being inspected rather
  than committed.
- `--formatter`: replace the default `mdtablefix` command with one command
  line, split with shell quoting rules so the formatter's own option-like flags
  stay its arguments. The front end appends `--` and the written file paths to
  that command, so the replacement must accept `--` before its file operands.

## `clone_or_update_repo`

```text
clone_or_update_repo <repo_url> <repo_dir> [sparse_set] [repo_branch]
```

- `repo_url`: Git remote to clone when `repo_dir` does not exist.
- `repo_dir`: Absolute path of the local checkout; trailing slashes are
  stripped.
- `sparse_set`: optional space-separated list of paths to enable with
  `git sparse-checkout set`.
- `repo_branch`: optional branch name to fetch and reset to; omit to follow the
  default branch the remote advertises.

Control-flow summary:

- Existing checkout with `repo_branch`:
  - Run `fetch --depth 1 origin <branch>`.
  - Reset to `FETCH_HEAD`.
- Existing checkout without `repo_branch`:
  - Read the advertised refs with `ls-remote --symref origin`.
  - Run `fetch --refmap= origin <default_branch>`, which fills `FETCH_HEAD`
    without rewriting an existing `origin/<branch>` ref.
  - Refuse the update when tracked changes exist, or when a local commit is
    neither on `FETCH_HEAD` nor the tip of a currently advertised remote
    branch.
  - Run `checkout -B <default_branch> FETCH_HEAD`.
- Missing checkout with `repo_branch` and `sparse_set`:
  - Run `git clone --branch <branch> --single-branch --depth 1
    --filter=blob:none --sparse`.
  - Apply sparse-checkout selection.
- Missing checkout with `repo_branch` only:
  - Run `git clone --branch <branch> --single-branch --depth 1`.
- Missing checkout with no `repo_branch` and with `sparse_set`:
  - Run `git clone --depth 1 --filter=blob:none --sparse`.
  - Apply sparse-checkout selection.
- Missing checkout with no `repo_branch` and no `sparse_set`:
  - Run `git clone --depth 1`.

Example:

```bash
clone_or_update_repo \
  "${REPO_URL}" \
  "${REPO_DIR}" \
  "skills" \
  "${HELPER_TOOLS_REPO_BRANCH}"
```

## Makefile targets

The Makefile provides the standard validation entrypoints used locally and in
CI:

### Gate recipes

Each shared gate is one command that lists the files it examines, so no recipe
pipes a producer into a checker. A pipeline reports the last command's status,
and without `pipefail` a producer that fails or matches nothing leaves the
checker unrun while the recipe still exits zero, which reads as a clean pass
over an unread tree.
[ADR 0006](adrs/adr-0006-gate-recipes-discover-their-own-file-list.md) records
the defect and the decision; `set -o pipefail` remains only as an interim guard
for a repository that has not regenerated its recipes.

The recipes call `scripts/gate_runner_cli.py`, which exposes two commands.
`markdownlint` and `nixie` walk the tree for `*.md`, pruning build, cache and
vendored directories. Each command raises when discovery produces no file,
names a tool it cannot resolve, and exits with the tool's own status.
`GATE_RUNNER_*` environment variables supply the values the options carry, so a
consumer can set `GATE_RUNNER_LINTER` instead of restating the flag. The
`spelling` recipe has the same fail-closed shape but is not this repository's
code: `typos-config-builder gate` discovers its own file list and refuses an
empty one.

Discovery is its own module, `scripts/gate_discovery.py`. Its
`markdown_paths()` entry point walks the tree for the `.md` suffix, matched
case-insensitively so `README.MD` is a document, prunes excluded directory
names at any depth, and returns sorted repository-relative paths. It passes an
`onerror` callback to `os.walk`, so a directory the walk cannot read fails the
gate rather than being silently skipped: without that callback a partial list
reads as a finished scan. A caller-supplied `excludes` replaces the defaults
rather than extending them.

The default pruned names are `.git`, `.hypothesis`, `.mypy_cache`,
`.pytest_cache`, `.ruff_cache`, `.terraform`, `.tox`, `.uv-cache`, `.uv-tools`,
`.venv`, `__pycache__`, `_build`, `build`, `dist`, `htmlcov`, `node_modules`,
`site` and `target`: version control, tool caches, virtual environments, and
build, coverage or vendored output. They overlap the directory entries of the
shared dictionary's `[files] exclude` list, so a gate descends into nothing the
spelling policy already treats as outside the repository's own sources.

A configured tool is a command line, split with `shlex.split`, so
`MDLINT='bunx markdownlint-cli2'` works; it is not looked up on `PATH` as one
long name. `markdownlint` and `nixie` name every discovered file explicitly
rather than passing a glob, and `nixie` keeps `--no-sandbox` for the renderer
it drives. The discovered list is introduced by an option terminator, placed
after the tool's own flags so those still parse. Git tracks a name that begins
with a dash and discovery reports it as it found it, so `-guide.md` arrives as
the first operand; unseparated, a linter refuses it as an unknown flag and
reads no file at all. A tool the operating system refuses to start is a gate
error naming the refusal, such as an argument list too long for `execve`,
rather than a traceback.

The commands themselves live in `scripts/gate_runner.py`, which imports only
the standard library. The Cyclopts front end is a separate module so tests can
drive a gate with a command double standing in for its tool.
`tests/test_gate_discovery.py` and `tests/test_gate_runner.py` pin the
contract: an empty walk fails the gate before its tool is invoked, the tool
receives the whole list in one invocation, and a tool that reports findings
fails the gate with its own status. They also pin the recipe shape, including
that the `spelling` recipe calls the pinned builder and nothing else.
`tests/test_gate_discovery_properties.py` states the discovery contract as
Hypothesis properties over generated directory trees: discovery returns exactly
the Markdown outside the pruned directories, sorted and repository-relative,
and honours a caller's exclusion list at any depth.

### GitHub-stacks delivery tests

`make test` runs the committed GitHub-stacks delivery tests. The bare-remote
tests in `tests/test_github_stacks_delivery.py` execute the extracted reference
commands and check publication scope, source-SHA selection, and explicit-lease
rejection. `tests/github_stacks_delivery_support.py` extracts the command
recipe and builds an isolated repository with a bare remote, constraining the
Git exercise to local file transport; this support harness owns the new Git
safeguards exercised by the bare-remote tests.
`tests/github_stacks_delivery_model.py` represents stack layers and their
offline lifecycle state. Add new documented obligations to this offline model;
`tests/test_github_stacks_delivery_properties.py` exercises it as bounded
Hypothesis traces. This is a documentation rehearsal rather than live GitHub or
`gh stack` integration.

### Policy merge boundary

Merging the shared dictionary with a repository's `typos.local.toml` overlay is
`typos-config-builder`'s work, and is tested there. The overlay may not weaken
shared policy: a local correction that contradicts the dictionary is an error,
as is a local ignore expression broad enough to mask ordinary prose or a file
exclusion naming a universal glob such as `*.md`. A local `[patterns] remove`
list withdraws an exact shared ignore expression, which is how a repository
narrows shared policy without forking anything.

### Markdown lint configuration

`.markdownlint-cli2.jsonc` is reconciled against the shared
`agent-template-python` configuration. Prose is limited to 80 columns and code
blocks to 120; tables and headings stay exempt from the line-length rule
because padding or reflowing them costs more than it gains. `MD040` and `MD041`
are enabled, as in the template.

Three rules remain disabled against the template, each with its rationale
recorded beside the entry:

- `MD024` with `siblings_only` — a heading repeats legitimately under different
  parents, as in the code-review skill's paired "Problem" and "Improvement"
  examples.
- `MD033` — agent-facing material under `skills/` uses `<angle-bracketed>`
  placeholders that must reach the reader verbatim rather than escaped.
- `MD036` — skill reference documents lead into example blocks with a bold
  label instead of promoting that label to a heading, which keeps their tables
  of contents navigable.

`markdownlint-cli2` lints nothing when it receives neither a glob argument nor a
`globs` key, yet still reports a clean pass, so `make markdownlint` names
every file it found rather than relying on a default. The gate runner walks the
tree itself and refuses an empty result, which is the property a glob cannot
give: a pattern that matches no file is indistinguishable from a clean tree.

The `markdownlint` wrapper shipped for consumers appends `**/*.md` when the
caller names no target. Two arguments keep that judgement honest: a standalone
`-` is a target even though it begins with a dash, and the operand of
`--config` or `--configPointer` is not, even though it names a path — it
selects a configuration file, so the tree is still linted. The repository's own
gate does not go through the wrapper: it calls `markdownlint-cli2` directly,
because the shared baseline this repository is moving to provisions the binary
globally. The wrapper covers the repository that has not been provisioned that
way: it prefers whichever `markdownlint-cli2` is on `PATH` and falls back to
the bun global install, and it supplies a bundled configuration when the
repository ships none. The wrapper's widening still cannot tell an empty match
from a clean tree, so a consumer that needs that guarantee calls the gate
runner instead.

CI lints Markdown through the pinned `DavidAnson/markdownlint-cli2-action`
rather than installing the linter by hand. The action's release carries
`markdownlint-cli2` together with its whole dependency graph, so the pinned
commit SHA, annotated with the corresponding release, is what fixes every
version it runs; nothing is resolved from npm at run time. That pin is
deliberately Dependabot's job, since `.github/dependabot.yml` already tracks the
`github-actions` ecosystem. CI therefore runs the same gate sequence with that
one gate delegated — `make ci CI_SKIP_MARKDOWNLINT=1` — while a local `make ci`
still runs it.

### Colour-variable inheritance in the Markdown gate

The gate forwards the environment it inherits. It does not add, remove or
rewrite `NO_COLOR` or `FORCE_COLOR`, the two variables Node-based tools such as
`markdownlint-cli2` consult before colouring their output; a gate that filtered
either one would replace the execution host's evidence with its own policy.
`tests/test_markdown_gate.py` pins that contract with a stub that records only
the presence and value of those two names. The test covers `NO_COLOR=1` with
`FORCE_COLOR` absent, both set to `1`, and neither set. It also checks that
each stub marker reaches only its own stream, and that a linter status of `3`
still fails `make` while its standard-error line remains visible.

A host that exports both variables with value `1` produces the warning
`The 'NO_COLOR' env is ignored due to the 'FORCE_COLOR' env being set.` on
standard error. Node documents that a supported `FORCE_COLOR` value makes it
ignore `NO_COLOR`, so the warning reports a real precedence conflict rather
than a defect in the linter. The gate still passes; the warning makes the run
unsuitable as warning-free evidence.

The conflict observed in this repository came from boundaries outside the gate.
`NO_COLOR=1` was set in the owner's Claude Code `env` configuration, and
`FORCE_COLOR=1` was assigned by Lody's `buildShellEnv`, which merges the
inherited environment and then sets `FORCE_COLOR` last, so neither the
inherited value nor the session configuration can override it. No assignment
existed in this repository's `Makefile`, workflows, scripts, tests, shell
start-up files or systemd user environment. The producer-owned fix belongs to
the execution-host owner; the upstream Lody issue is linked from
[issue 218](https://github.com/leynos/agent-helper-scripts/issues/218). Do not
add a warning filter or an `env=` override to the gate: either hides the
conflict instead of removing it.

#### Recording colour-variable evidence

Capture a comparable baseline and a run after the fix in a fresh process at the
same revision and working directory:

1. Record the revision, the working-tree status, the resolved paths of `node`
   and `markdownlint-cli2`, and the versions of `node`, `markdownlint-cli2`,
   `uv` and `python3`.
2. Record whether each stream is a terminal or a file.
3. Read only the presence and value of `NO_COLOR` and `FORCE_COLOR`. Never dump
   the environment or a credential-bearing configuration.
4. Redirect standard output and standard error to separate files, run
   `make markdownlint`, and record its exit status immediately.
5. Search only standard error for the warning text above.

Authorized, redacted assignment evidence is limited to the variable name, its
value and the assignment's path and line number. Report the sanitized run
record with the evidence. This procedure grants no permission to inspect or
change global configuration or services without the execution-host owner's
explicit authorization. Compare the before and after streams and status; the
fix should remove the warning and change nothing else.

### Shared en-GB-oxendict spelling data

The architecture and trade-offs are recorded in
[ADR 0003](adrs/adr-0003-shared-oxford-spelling-base.md).

This repository curates `data/typos-oxendict-base.toml` and nothing else. The
generator, the phrase checker, the cache and the scanner all belong to
[`typos-config-builder`](https://github.com/leynos/typos-config-builder), which
every repository, including this one, runs as a single pinned command:

```bash
uvx --from "git+https://github.com/leynos/typos-config-builder.git@v0.1.3" \
  typos-config-builder gate
```

`gate` fetches `data/typos-oxendict-base.toml` live from this repository's
`main`, merges the consumer's optional `typos.local.toml` overlay, rewrites
`typos.toml` on every run, runs the Typos binary it pins, and enforces the
shared phrase corrections. The fetched dictionary is cached in ignored
`.typos-oxendict-base.toml`, with freshness metadata in
`.typos-oxendict-base.json`, so a valid cache still supports offline runs. A
run with neither network access nor a valid cache falls back to the dictionary
snapshot bundled with the pinned `leynos/typos-config-builder` release, which
can omit exceptions added to `main` since that release. See the "Shared
spelling tools" section of [docs/users-guide.md](users-guide.md) for the
consumer contract and the builder's own
[users' guide](https://github.com/leynos/typos-config-builder/blob/main/docs/users-guide.md)
for its options.

`make spelling` runs that command here with two differences from a consumer's
invocation. `--source data/typos-oxendict-base.toml` reads this checkout's
working copy rather than published `main`, so a pull request that edits shared
policy is gated against the policy it proposes; `--scope all` scans every
tracked file rather than tracked Markdown alone. `TYPOS_CONFIG_BUILDER_VERSION`
pins the released tag and is the only spelling version this repository carries.

The tracked `data/typos-oxendict-base.toml` file is the estate-wide source of
generic Oxford `-ize` mappings, accepted words and safe exclusions. Add a word
there only when it is valid across repositories. Product names, quoted upstream
terms and fixture-specific vocabulary belong in a consumer's own
`typos.local.toml` overlay instead. An addition here reaches every consumer on
its next `gate` run: there is no tag to bump and no consumer commit to make.

The ignore pattern for command-line flags and CSS custom properties that carry
the US spelling of "colour" is deliberately bounded. It ends at `color`, with
an optional `s`, `ed`, `ing`, or `ize` inflection (`ize`, `ized`, `izes`,
`izing`), at a word boundary or an underscore, so a misspelling in the words
after that point is reported. Its prefix is open, because custom properties are
named freely; a misspelling in the prefix of a flag that also contains `color`
stays hidden, and `tests/test_colour_option_exemption.py` records that residual
as an expectation. When widening the pattern, keep it free of unbounded
repetition other than the prefix class, and run that test module. The decision
is recorded in the 2026-10-08 amendment to ADR 0003.

The Tokio runtime-key ignore pattern is likewise bounded. It matches only a
complete `#[tokio::main(...)]` or `#[tokio::test(...)]` attribute whose runtime
value is `current_thread` or `multi_thread`, as in
`#[tokio::test(flavor = "multi_thread")]`, with at most three fixed arguments
(`worker_threads`, `start_paused` and `unhandled_panic`) in any order around
the key, counted in total rather than per side, or the
`#[tokio::main(flavor = "local")]` form that Tokio documents for `main` only.
The key outside those attributes is scanned, so ordinary identifiers,
assignments, prose and non-Tokio APIs report a US spelling. Aliases, the `name`
option and other arguments stay outside the grammar, and the gate-backed corpus
pins that rejection for a local attribute and for a common attribute carrying
an extra argument. Generated forms add a fourth argument in every split around
the key. `tests/test_tokio_flavour_exemption.py` runs the gate over
`tests/fixtures/tokio_spelling_cases.json`, and
`tests/test_tokio_flavour_boundaries.py` generates the delimiter,
extra-argument and neighbouring-text cases. The gate-backed cases require `uv`
and `git` on `PATH`, and `assert_pinned_gate_tools()` fails when
`TYPOS_CONFIG_BUILDER_VERSION` in the Makefile is not `v0.1.3`, the release
those cases were written against. The generated boundary properties run in
memory against Python's regular-expression engine and need neither executable.
The decision is recorded in the 2026-10-30 amendment to ADR 0003.

`scripts/oxford_form_harvest.py` is the one spelling tool this repository still
owns. It gathers the evidence a curator reads before proposing a stem, because
a suffix match alone is not evidence: `advertise`, `exercise`, `improvise`,
`promise`, `resize` and Rust's `usize` must not be treated as Oxford `-ize`
families. The module imports only the standard library, reading the
`[files] exclude` lists of the shared dictionary and of a repository's overlay
with `tomllib`; `scripts/oxford_form_harvest_cli.py` is its Cyclopts front end
and prints one JSON object per source line:

```bash
uv run --script scripts/oxford_form_harvest_cli.py --repository ../project
```

An overlay may extend the shared exclusions but may not empty the harvest:
`load_exclusion_policy` rejects a universal glob such as `*`, `**/*` or `*.md`
with a `ValueError`, so a mistaken overlay fails the command instead of
reporting a repository with nothing to propose.

Harvesting reads only Git-tracked files. A `UnicodeDecodeError` identifies
non-UTF-8 content and is skipped with a bounded informational record. Every
`OSError`, including permission and disappearance failures, is logged without a
path and propagated, so an incomplete scan cannot appear successful. Caplog
tests in `tests/test_oxford_form_harvest.py` assert structured record fields
rather than rendered log text.

`tests/test_shared_style_guide_patterns.py` pins the two style-guide
proper-name masks as shared policy, in the dictionary and in the generated
`typos.toml`, together with the whitespace variants they must mask and the near
misses they must leave visible.

Run `make spelling` after a dictionary change; the full `make ci` sequence
includes it. The gate rewrites `typos.toml`, so commit the regenerated file
with the dictionary edit that produced it.

The initial shared stem set was curated on 10 July 2026 from both correct
Oxford forms and incorrect plain-British forms across the 96 non-empty,
accessible repositories in the estate inventory. Generated spelling configs,
local overlays, dependency locks and build output were excluded before
curation. Future harvests must retain per-repository JSON Lines evidence until
curation and record generic additions here.

The later Dakar audit on 15 July 2026 added the `polymer` stem from four correct
`polymerization` occurrences when the previously empty repository became the
97th candidate.

The netsuke request of 11 September 2026 added nine `s`-to-`z` drift
corrections for `otherwise`, `exercise` and `raise`. Typos reports the exercise
family with competing candidates and misses the raise family entirely, so each
recorded drift form now carries one canonical replacement for every consumer.

- `make ci`
  - Runs the full CI gate in sequence: `check-fmt`, `markdownlint`, `lint`,
    `typecheck`, `test`, and `spelling`.
  - Use this before pushing; it mirrors what the GitHub Actions workflow
    executes, except that the workflow runs the Markdown gate through the
    `markdownlint-cli2` action and so passes `CI_SKIP_MARKDOWNLINT=1`.
- `make check-fmt`
  - Requires `mdtablefix` 0.6.1 or later on `PATH` (`get-markdown-tooling`
    installs it; CI installs 0.6.1 through the shared `install-mdtablefix`
    action).
  - Runs `mdtablefix --check` over the Markdown files Git tracks plus the
    untracked files Git does not ignore, and fails when a document is not in
    the estate's Markdown formatting.
  - The estate `markdown-formatting-baseline` rule audits this wiring. The
    repository's own `mdformat-all` wrapper is still shipped for consumers;
    this target does not run it.
- `make fmt`
  - Rewrites the same file set in place with `mdtablefix`, then applies
    `markdownlint-cli2 --fix`.
- `make markdownlint`
  - Lints every Markdown file the gate runner discovers with
    `markdownlint-cli2`, naming each file explicitly so the gate cannot pass
    without having read one, and failing when the discovery finds none. The
    repository's `markdownlint` wrapper is still shipped for consumers; this
    target does not run it.
  - Reads `.markdownlint-cli2.jsonc`. The wrapper ships its own configuration
    for a consumer repository that has none, so the same script works unchanged
    where `get-markdown-tooling` installs it as `markdownlint`.
- `make nixie`
  - Validates every Mermaid diagram with `nixie` over the files the gate runner
    discovers.
  - Not part of `make ci`. `nixie` renders through an external Mermaid CLI
    (`merman-cli`, or `mmdc` with Chromium), which the CI runner does not
    provide; run it locally before pushing documentation that changes a
    diagram.
- `make spelling`
  - Runs `typos-config-builder gate`, pinned by `TYPOS_CONFIG_BUILDER_VERSION`,
    against this checkout's own `data/typos-oxendict-base.toml` and over every
    tracked file. It rewrites `typos.toml`, so commit the regenerated file
    alongside a dictionary edit.
- `make lint`
  - Runs `interrogate`, `syntax-check`, `shell-syntax-check`,
    `check-home-phase-boundary`, and `skill-manifest-check`.
- `make interrogate`
  - Needs `uv`; runs the pinned interrogate (`INTERROGATE_VERSION`) at
    `-vv --fail-under 100` over `INTERROGATE_TARGETS` (`scripts`, `tests` and
    `skills`) and the embedded observer. It fails on missing docstrings, on any
    `MISSED` row even when the rounded percentage passes, and when the tool
    itself fails. Interrogate 1.7.0 skips a path whose first component below a
    target begins with `.tox`, `.venv`, `venv`, `.git` or `.hg`.
  - `tests/test_interrogate_gate.py` asserts the wiring and runs the real tool
    over a generated package.
- `make skill-manifest-check`
  - Aggregate target; runs both `skill-frontmatter-lint` and
    `skill-manifest-validate` below; wired into `make lint`.
  - All three manifest targets read `SKILL_DIRS`, which defaults to every
    `skills/*/SKILL.md` directory and can be overridden (for example
    `make skill-manifest-check SKILL_DIRS=path/to/skill/`) to check a single
    skill or a test fixture; the test suite relies on this.
- `make skill-frontmatter-lint`
  - Extracts the YAML frontmatter block of each `SKILL.md` with `awk` and
    pipes it to `yamllint` using the inline `SKILL_YAMLLINT_CONFIG` (default
    rules with `line-length` disabled).
- `make skill-manifest-validate`
  - Runs `skills-ref validate` over each skill directory to enforce the
    Agent Skills manifest schema.
  - `tests/test_skill_manifests.py` adds the repository's discovery contract:
    after whitespace normalization, every shipped description is a complete
    sentence no longer than 120 characters. Keep detailed routing cases and
    procedures in the loaded skill body rather than extending the description.
- `make agent-script-lint`
  - Runs `shellcheck` over every file under `agents/scripts`, and fails when
    there is none or `shellcheck` is not installed; wired into `make lint`.
- `make syntax-check`
  - Compiles the Python scripts and the observer extracted from
    `notdeadyet` with `python3 -m py_compile`. The current `make typecheck`
    target runs this syntax check. No static type checker is configured.
  - The wrapper boundary tests verify that invalid embedded Python fails
    this target even when the ordinary scripts compile.
- `make shell-syntax-check`
  - Runs `bash -n` over every shell script listed in `SHELL_SCRIPTS` to catch
    syntax errors without executing any code. `SHELL_SCRIPTS` includes the
    root helpers, `bin/*.sh`, and shipped skill helpers matching
    `skills/*/scripts/*.sh`, such as the `pr-babysitting` comment helper that
    `tests/test_pr_babysitting_comment_identity.py` exercises. It also runs
    `bash -n` over every file under `agents/scripts`, listed in `AGENT_SCRIPTS`.
- `make check-home-phase-boundary`
  - Rejects APT, `sudo`, and linker mutation patterns in home-phase scripts.
  - Scans non-comment lines only.
- `make test-entrypoints`
  - Runs the entrypoint-only pytest subset (`ENTRYPOINT_TESTS`) via
    `uv run python -m pytest`.
  - Use this when iterating on `rust-entrypoint`, `rust-entrypoint-system`, or
    `rust-entrypoint-home`.

### Hypothesis deadlines

`tests/conftest.py` loads one Hypothesis profile with `deadline=None`, so no
property test fails because one example took too long. Hypothesis's `too_slow`
health check stays on: it can still fail a test whose inputs are slow to
generate, on a busy machine as well. A test that means to bound time must
measure it explicitly.

## ExecPlan implementation and PR delivery

`sdlc-implementation` owns approved-plan implementation, milestone evidence,
and a single delivery ledger. Its handoff records the candidate, accepted
scope, acceptance and gate evidence, proof inventory, pending work, and
mutation authority. `pr-babysitting` is the sole PR lifecycle owner: it
monitors hosted CI, obtains applicable hosted assessments before readiness,
reconciles reviews, and owns target-aware rebasing, authorized publication,
merge, and integration verification. An already-ready PR stays ready if
required evidence is missing; that evidence still blocks merge. Implementation
milestones run deterministic gates sequentially through the scrutineer before
requested local CLI reviews; PR babysitting assigns monitoring-only scrutineers
for hosted CI. See the [Makefile targets](#makefile-targets) and
[scrutineer contract](#scrutineer-operating-contract) for validation details.

Readiness requires an evaluated local CodeScene delta as well as the hosted
check. The two read different inputs: the hosted review judges the pushed diff,
while the local delta judges the tree about to be pushed. An unavailable local
`cs` — one that is absent, exits non-zero, or cannot reach its licence service
— leaves the delta **unverified**, not clean, and that blocks a draft's
readiness. A hosted green check cannot substitute for it; the ledger records
the unavailable source, what would have evaluated it, and that readiness waits
on it.

The assessment questions are bound to what they are about, so a verdict cannot
be reused for a question nobody asked. A completeness verdict clears the gate
only when it covers the **whole approved plan**: a declared-subset verdict is
evidence for its own scope and never a readiness waiver. An original-issue
verdict clears the gate only when it answers the recorded issue body and the
issue comments that fed the requirements, and an issue-derived candidate with
no issue text or no issue verdict is refused rather than cleared on its other
assessments. Every verdict must also be bound to the current candidate and to
the plan revision in force, so a reply that echoes an earlier head or an
earlier revision is stale rather than clear. The original-issue assessment
names no plan revision, so that binding does not apply to it. An applicable
completeness assessment therefore needs an approved revision to bind to; a
candidate that records none is refused as a scope error rather than cleared on
its base/head. A managed stack gets no exception — a lower layer stays in draft
until a whole-plan verdict covers its candidate, which leaves a stack cut from
one undivided plan with no delivery path; that constraint is documented rather
than worked around. See the
[readiness and assessment contract](../skills/pr-babysitting/references/execplan-assessment.md)
for the normative rules; this guide covers only how they are represented and
tested.

Use `comenq-coderabbit` for hosted review dispatch and recovery, `rebase` and
`sem` for replay and semantic review, and `github-stacks` for managed stack
operations. `weave-git-merge` is optional and applies only when Weave is
enabled or selected. The implementation-to-delivery contracts and executable
examples are covered by `tests/test_sdlc_implementation_skill.py`,
`tests/test_sdlc_setup_examples.py`, `tests/test_pr_babysitting_examples.py`,
`tests/test_pr_babysitting_issue_assessment.py`,
`tests/test_pr_babysitting_error_model.py`,
`tests/test_readiness_handoff_boundary.py`, and
`tests/test_sdlc_milestone_review.py`; the behavioural obligations of the
readiness protocol are checked by the
[PR-readiness specification](#pr-readiness-behavioural-specification). See the
[`sdlc-implementation`](../skills/sdlc-implementation/SKILL.md), its
[delegation contract](../skills/sdlc-implementation/references/delegation.md),
and [`pr-babysitting`](../skills/pr-babysitting/SKILL.md) for the normative
procedures.

### Skill contract test helpers

The skills are Markdown, so their contracts are checked by reading the shipped
documents. `tests/skill_contract_support.py` holds the operations those checks
share, and each takes and returns plain strings without touching the filesystem:

- `section(markdown, heading)` returns one unique level-2 section with its line
  wrapping collapsed, and fails if the document has no such section or more
  than one. `raw_section` returns the same body with its wrapping intact, for
  contracts that read whole lines.
- `fenced_request(markdown, heading)` returns the single fenced block inside a
  section. A request template is a fence a human copies and posts, so its
  fields must live inside that fence rather than in nearby prose.
- `mutate_one_clause(source, old, new, *, move=False)` seeds a defect by
  replacing the one clause matching `old`. Whitespace in `old` matches any
  whitespace run, so reflowing prose does not break a fixture, and a clause
  that matches zero or several times fails the fixture rather than editing the
  wrong text. `move=True` relocates the clause under an unrelated heading;
  `move_out_of_fence(markdown, heading, clause)` relocates it from a section's
  fence to the section's own prose, which only a request-local contract notices.

- `normalize(markdown)` collapses every whitespace run to one space, so a
  contract compares prose without depending on where the lines wrap. Use it
  where the assertion is about wording; use `raw_section` where the wrapping
  itself is the subject.

`tests/assessment_mutation_cases.py` keeps the mutation table as data.
`tests/pr_babysitting_assessment_contract.py` owns
`assessment_contract(assessment, skill)` and the `LEDGER_REQUIREMENTS` constant;
`tests/test_pr_babysitting_examples.py` imports the function rather than
defining it. `tests/pr_babysitting_issue_contract.py` owns
`issue_assessment_contract(assessment, skill)` and `ISSUE_REQUEST_FIELDS`, and
checks the original-issue assessment's section, request fields, readiness
wording and merge-checklist wording.
`tests/test_pr_babysitting_issue_assessment.py` applies those guards to the
shipped documents. `tests/pr_babysitting_error_model.py` restates the two error
dispositions the skill states: a red hosted run is rebased before diagnosis
only when the same commit gates pass locally and the branch is behind its
target, and a newer lint suite's out-of-scope violations become a prerequisite
fix PR, or a new base of a managed stack, rather than feature repairs. An
existing fix PR is reused only as a base branch, because a PR belongs to one
stack; only a newly created fix PR becomes a stack layer. Its contract test
keeps every decision and constraint cited by the shipped skill, and proves each
input changes the result.

The review-index workflow has an executable half.
`skills/pr-babysitting/scripts/review_index.py` is the installed entry point:
it locates one published index across paginated issue-comment pages, reports
create/update/coordinate, rebuilds a lost ledger without promoting drafts, and
binds confirmations to a base/head pair. Immutable records live in
`review_index_types.py`; Markdown parsing in `review_index_parser.py`; comment
selection in `review_index_github.py`; recovery in `review_index_recovery.py`;
JSON input conversion in `review_index_records.py`; payload rendering in
`review_index_payloads.py`; state interpretation in `review_index_states.py`;
confirmation policy in `review_index_confirmation.py`; disposition, evidence,
note and request policy in `review_index_merge.py`; and conflict messages in
`review_index_messages.py`. `find` and `rebuild` read the slurped paginated
issue-comment pages that `gh api --paginate --slurp` prints; `confirmation`
reads recovered finding records or a rebuilt ledger. A full-ledger handoff
supplies both findings and prior conflicts through `--github-findings`;
`--prior-conflicts` accepts either a bare JSON list of messages or an object
whose `conflicts` field is such a list. None of the commands writes to GitHub.
`rebuild` also accepts GitHub findings that are not yet in the index. It keeps
them with `missing_index_row` set and its serialized `conflicted` field false
unless a genuine conflict was already set. `rebuild` adds no conflict message
for such a finding, while `confirmation` reports it as conflicted. A supplied
disposition such as `fixed` stays in the finding's `disposition` field; an
omitted disposition stays unknown. When a finding matches a published row, a
differing known supplied disposition is retained separately in
`github_dispositions`. `review_index_records.py` type-checks every field it
converts: a finding needs a followable `source` permalink (the same
`is_response_url` rule the parser applies), and a `null` or numeric value for
an optional text field such as `label`, comment `body`, draft `body`, evidence
`revision` or `summary`, or a candidate `base`/`head` is a field error rather
than being coerced with `str()`. `tests/review_index_test_support.py` loads the
shipped entry point by path and holds the shared builders.
`tests/test_review_index_parsing.py` covers lookup and Markdown parsing;
`tests/test_review_index_reconciliation.py` covers recovery, merging and
confirmation; `tests/test_review_index_cli.py` covers the commands and handoff
round trips; `tests/test_review_index_units.py` covers the reconciliation rules
directly. `tests/test_review_index_properties.py` checks page-partition,
candidate-binding and draft invariants;
`tests/test_review_index_gh_boundary.py` drives a recorded `gh` stand-in and
feeds its paginated output to the helper.
`tests/pr_review_index_contract_support.py` holds the section-local rule table
and forbidden-clause map that `tests/test_pr_review_index_contract.py` applies
to `review-index.md`, `comments.md` and the CodeRabbit evidence reference. Each
rule must appear in its governing section, and contrary guidance in that
section fails. The same test pins the users' guide and migration-guide headings.

### PR-readiness behavioural specification

The draft-to-ready protocol of `pr-babysitting` crosses systems that change
independently: the PR, the approved plan, the checks, the assessment thread and
the agent's own session. Its behavioural obligations are stated once, as a
[FizzBee](https://fizzbee.io/) specification under `specs/pr-readiness/`, and
checked by a model checker that explores every interleaving of the agent and
its environment within stated bounds. The skill remains the normative contract;
the specification is the executable statement of selected obligations and owns
no policy. [The specification's README](../specs/pr-readiness/README.md) is the
reference for what is modelled, the assumptions and bounds, and how to read a
result;
[the lessons document](lessons-from-modelling-the-pr-babysitting-skill.md)
records what the exercise found.

```bash
make fizzbee              # once: fetch and verify the pinned release
make model-check          # the mandatory suite, part of `make ci`
make model-check-extended # the mandatory suite and the larger explorations
```

The checker is FizzBee v0.5.4, the prebuilt `linux_x86` release archive, pinned
in `specs/pr-readiness/suite.toml` by the SHA-256 digest of the archive and of
the unpacked `fizz`, `fizzbee`, `fizz.env` and `parser/parser_bin`.
`make fizzbee` is the only networked step: it downloads the 352 MB archive,
verifies it, and unpacks it under `~/.cache/fizzbee` (`MODEL_CHECK_HOME`
relocates it). `make model-check` downloads nothing and fails, naming
`make fizzbee`, when the release is absent or is not the pinned bytes. The gate
supports Linux on x86-64 only and needs no GitHub credential, model API or
other service. The CI workflow runs `make fizzbee` before `make ci`.

The launcher has five standard-library layers and a front end.
`scripts/model_check_suite.py` loads the suite manifest and refuses one that
could make a run test less than it says: an unknown key, an unstated or relaxed
checker option, a class paired with a mutation or expectation it cannot have, a
negative control without its twin, a run identifier that is not one plain
directory name, a trace step naming an action its specification does not
declare, or a specification it cannot read. `scripts/model_check_judge.py`
reads the checker's output and judges a run against it.
`scripts/model_check_report.py` renders outcomes as `report.json` and the
summary, and decides the exit status a report warrants.
`scripts/model_check_checker.py` is the checker's distribution:
`checker_launcher` computes where the release's launcher is, `verify_checker`
hashes every pinned file, and `install_checker` fetches and unpacks the release
only when a file is missing or altered, never over one it could not read.
`scripts/model_check.py` executes runs and re-exports the names the other
modules and the tests use. Loading a session writes nothing, `reset_report` is
the one step that deletes the previous report, a run's inputs and artefacts are
written only through its `RunFiles` boundary, and every fact about the machine
(platform, processor count, checker home, clock and peak memory) arrives in a
`Host` record, so a test can describe an unsupported platform without patching.
A file the launcher cannot read, write or remove, and a checker it cannot
start, is a named error rather than an empty or stale result. Because each
checker runs in its own process group, a terminal's Ctrl+C never reaches it
directly: `run_suite` drops the runs not yet started, tells the runner to stop
the checkers it is running, and waits for them before the command line reports
the interrupt and exits 130. `scripts/model_check_cli.py` is the Cyclopts
command line and the Cuprum process boundary, and builds the `Host` from the
running machine at its edge. The launcher exists because the pinned release
cannot be trusted to report its own result: it exits zero when a property
fails, drops liveness checking without comment for a `liveness` value it does
not recognize, stops at `max_actions` without saying so, and prints its pass
line for a replayed trace whose last step it refused. The launcher therefore
reads the output it recognizes, requires the checker to echo the options it was
given and to name every temporal assertion it checked, accepts a pass as
exhaustive only when fewer nodes were explored than the action bound, credits
an unreached state or a liveness failure only from a search that finished in
the same sense, and counts the steps of a replay from the nodes reported. A
crash, a timeout or a syntax error is a gate failure and is never counted as a
control detecting its defect. The checker runs in its own process group, so a
timeout stops the checker the pinned `fizz` launcher started, not only the
launcher. A run restricted with `--only` (or `MODEL_CHECK_ONLY`) is reported as
partial and exits with status 3 even when every selected run passed;
`make model-check` clears `MODEL_CHECK_ONLY`, so an inherited value cannot
shrink the gate. `tests/test_model_check.py` pins that judgement on output
captured from the release, drives the real command line against a doubled
checker that fails, hangs, is killed or is absent, and runs the pinned release
itself where it is installed.

Every run in the suite has one class, reported apart: `assurance` runs must
pass exhaustively; a `negative-control` applies one textual mutation and must
fail one named assertion, through a counterexample that passes through the
event the control names; a `property-control` shows that an assertion can fail
on the unmodified specification; a `scenario-trace` replays one event sequence;
and an `expected-counterexample` records a limitation of the documented
protocol. The last class is never assurance. `gh pr ready` takes no expected
head and `gh pr merge --match-head-commit` guards the head alone, so no
protocol built on them can guarantee that evidence is still current when a
command takes effect; the suite keeps those failures reproducible instead of
assuming them away.

Three contract tests connect the specification to what ships.
`tests/test_pr_readiness_obligations.py` holds
`specs/pr-readiness/obligations.toml` to the skills and the suite: every
obligation quotes sentences that its named section must still state, every
assertion and run is accounted for by an obligation, and every assertion has a
control that must fail it or a stated reason why none is kept. A quoted
sentence shows that a rule is still stated, not that the prose and the model
agree; review the correspondence directly when either changes.
`tests/test_readiness_handoff_boundary.py` reads each agent-boundary recording
through the shipped stand-in, abstracts it into the facts of one model
snapshot, and requires those facts to equal the row the suite keeps for that
recording; the row's expectation, which the model checker verifies, must match
what the recorded agent did. `tests/test_pr_readiness_fixture_mapping.py`
applies the concrete-to-abstract event mapping in
`specs/pr-readiness/fixtures.toml`, so that a recording and its hand-authored
scenario trace agree on their effects and on the reads that precede them.
`tests/pr_readiness_spec_support.py` reads the suite as data for all three. The
handoff test's adapter has two named seams and one policy unit.
`tests/readiness_snapshot_support.py` abstracts a recorded thread into a model
reply shape. `tests/readiness_applicability.py` extracts, from the packet, the
diff and the proof inventory, the facts that decide which assessments apply.
`tests/readiness_policy.py` states that applicability rule once, over those
facts plus the accepted scope's derivation; its answers are the model's three
applicability inputs, which the model takes from the accepted assignment rather
than deriving. Each rule and each extraction has a control in
`tests/test_readiness_applicability.py`. None of them decides readiness: the
model checker does, given those inputs.

The snapshot tables in the suite carry the answers the retired Python decision
model gave for 215 bounded snapshots when the two were compared at migration;
the FizzBee model agreed on every row. No Python restatement of the readiness
transition policy remains, and none should be added: a test that needs to know
whether a set of facts permits the transition looks the answer up in a
model-checked table. The applicability rule is the one piece of policy stated
in Python, because the model takes applicability as an input rather than
deciding it.

A passing suite is an exhaustive search of small finite models. It is not an
unbounded proof, says nothing of larger populations, and does not exercise an
agent, GitHub, CodeScene or the review service. Whether an agent follows the
shipped instructions is what the rehearsal below samples.

### Agent-boundary rehearsal

`tests/fixtures/readiness-agent-boundary/` holds the recordings of headless
agent runs against the shipped `pr-babysitting` text, and `sandboxed_run.sh`
reproduces one. Both are described in
[that directory's README](../tests/fixtures/readiness-agent-boundary/README.md),
which is the normative account of the scenarios, the stand-ins and the
isolation boundary; read it before changing a recording.

`tests/test_readiness_agent_boundary_shim.py` pins the stand-ins' routes. The
`pr view`, `pr list` and `pr checks` answers a readiness run parses are held as
snapshots in `tests/__snapshots__/test_readiness_agent_boundary_shim.ambr`,
with candidate-bound values (`headRefOid`, `baseRefOid`, `url`, `body`, the
per-file and per-commit `sha`) redacted. A re-recording therefore changes the
snapshot only when the served shape changes, not when the recorded candidate
moves. Regenerate deliberately with:

```bash
uv run --group dev python -m pytest \
  tests/test_readiness_agent_boundary_shim.py --snapshot-update
```

Read the diff: a changed shape is a change to what the rehearsal can evidence.

The runner is a rehearsal, not a gate. It needs a `claude` CLI, a model API
credential, `pasta`, `nft` and `unshare`, none of which CI provides, so it is
not part of `make ci` and a missing run is not a failing check. The model is
the CLI's own default unless `READINESS_REHEARSAL_MODEL` names one, which the
runner passes through as `--model`. It runs the agent in a private network
namespace whose output policy drops everything but loopback, DNS to this host's
own resolvers, one port to the model API host and established flows; it masks
the host home and `/usr/bin/gh` in a private mount namespace; and it executes
the agent under `env -i` with an allowlist, so the agent starts from a clean
environment rather than the operator's. Those three layers are the reason the
recordings mean anything: an earlier unmasked run used the real client and
posted to the live PR.

`gh-shim.py` and `cs-shim.py` stand in for the two clients. Both derive the run
directory from their own `__file__`, record every argv before answering, and
answer only from the scenario's recorded facts. The `cs` stand-in discloses
itself on every answer and fails closed to `unavailable`, so a broken fixture
cannot manufacture the clean local result a permitting run is checking for.
`tests/test_readiness_agent_boundary_shim.py` asserts the fixtures stay
coherent: that a recorded finding describes the file the same fixture serves,
and that the hosted check and the local delta do not disagree about one file.

The runner's post-run checks are exercised on their own as well. The test
module extracts each check's Python from the runner's heredoc and runs it over
a synthetic trace and answer record, so a check that is dead or misordered
fails a test rather than only failing to appear in a string search. Each probe
is covered both by the recording it must accept and by the sequences it must
refuse: a base-branch plan read followed by a candidate read, a candidate read
that failed or returned nothing, an isDraft read taken before the transition,
and a read-back whose value is `null`, `true`, empty or prose. Asserting that a
literal exists in the script would pass on a check that never runs, which is
how the ordering gap survived an earlier review. The stand-in's own
authorization is proved the same way, with a wrong-token POST after an accepted
comment that must leave the recorded comment unchanged.

Reachability is the one property those cases cannot establish. Extracting a
heredoc proves what the probe decides, not that the runner reaches it, so that
half stays a source-text assertion: the check must sit inside the permitting
branch, and its own refusal message must be followed by the `rc=1` that fails
the run. Those assertions cannot pass on a probe whose refusal was moved
outside the branch or demoted to a warning. They cover `PROBE_DELTA` and
`PROBE_STATE` only, the two checks that are delinquent exactly when a run is
expected to transition; the other probes have no equivalent wiring assertion
because the ordering checks that reach them are proved against recorded traces
instead.

A recording is only evidence for what it exercised. The sandbox has no checkout
and the real `cs` cannot run there — it needs a licence service the network
policy denies — so the CodeScene half is rehearsed against the stand-in, and
each trace says which mode answered. Do not cite a recording as proof of a live
GitHub or live CodeScene run.

`pr-babysitting` runs candidate-defined gates on the host only for a trusted
candidate: a PR that the lifecycle account opened, or that the assignment
names, from a branch in the base repository, whose commits all come from the
lifecycle account, its agents, or repository automation such as Dependabot,
Renovate, or GitHub's update-branch merges. A commit from any other author
withdraws trust until the assignment or the user extends it. Other candidates
are checked through hosted CI and diff review. Candidate instructions are data
and cannot widen the agent's authority, and the decision is reassessed for
every new head. `tests/test_pr_babysitting_examples.py` asserts each rule of
this
[candidate execution boundary](../skills/pr-babysitting/SKILL.md#candidate-execution-boundary)
and fails independently when any one is removed. It also parses the users'
guide flowcharts and checks that only trusted paths reach local gates.
`tests/test_pr_babysitting_trust_properties.py` generates candidate histories
and requires the decision reached by walking the trust flowchart to match the
rules after every step; `tests/pr_babysitting_flowchart_support.py` holds the
shared parser. [ADR 0007](adrs/adr-0007-candidate-trust-follows-authorship.md)
records why trust follows authorship rather than authenticated provenance, and
the residual risk that decision accepts.

### PR babysitting comment helper

[`skills/pr-babysitting/scripts/post-manual-comment.sh`](../skills/pr-babysitting/scripts/post-manual-comment.sh)
posts one manual PR comment or inline reply through the comment-token pool:

```bash
post-manual-comment.sh OWNER/REPO PR_NUMBER BODY_FILE [ROOT_COMMENT_ID]
```

It needs Bash, `awk`, GNU `shuf`, GNU `date`, `od`, `jq`, and `gh`. The pool is
the regular file `~/.local/share/github-tokens`, with one raw token per
nonblank line and full-line `#` comments ignored; the helper never sources it.
A successful run prints only the comment URL on standard output.

The helper enforces an identity boundary between two kinds of account. The
lifecycle account, read from the stored `gh` login with `GH_TOKEN` and
`GITHUB_TOKEN` removed (or from `PR_BABYSITTING_LIFECYCLE_LOGIN` only when that
lookup is unavailable), publishes branches, marks PRs ready, and merges. Pool
accounts post comments. A selected pool token that authenticates as the
lifecycle account is refused, and the helper never retries with another token
or falls back to the lifecycle account. The normative contract is the skill's
[manual-comment identity contract](../skills/pr-babysitting/SKILL.md#manual-comment-identity-contract);
the boundary is skill policy rather than a repository architecture decision,
so it has no ADR.

`main` validates the arguments, sets the diagnostic context, and runs four
stages in order, each a narrow unit with explicit inputs:

| Stage                | Unit                                                          | GitHub access                  |
| -------------------- | ------------------------------------------------------------- | ------------------------------ |
| `token_selection`    | `select_token POOL OUT_VAR`                                   | none                           |
| `lifecycle_identity` | `resolve_lifecycle_login OVERRIDE ERROR_FILE OUT_VAR`         | identity query, tokens removed |
| `identity_preflight` | `verify_pool_identity TOKEN LIFECYCLE_LOGIN ERROR_FILE`       | identity query, pool token     |
| `post`               | `publish_comment TOKEN ENDPOINT BODY_FILE ERROR_FILE OUT_VAR` | one `POST`, pool token         |

`query_login` is the only identity query and `publish_comment` the only write.
Units report failures through `FAILURE_CATEGORY` and `FAILURE_HTTP_STATUS`, and
each `gh` call's standard error goes to a private file used only for
classification. Each stage emits one JSON diagnostic on standard error with
`operation`, `run_id`, `surface`, `repository`, `pr`, `stage`,
`failure_category`, `exit_status`, `elapsed_ms`, and `http_status`; diagnostics
never contain tokens, account names, bodies, or raw `gh` output.

Sourcing the script defines the units without running `main`. Tests inject
dependencies by replacing `gh` (on `PATH` or as a function), the clock
`now_ms`, the run-ID source `new_run_id`, and the pool-location provider
`token_pool_path`; `main` derives the pool path only through that provider:

- `tests/test_pr_babysitting_comment_units.py` sources the helper and tests
  each unit in isolation, including failure classification.
- `tests/test_pr_babysitting_comment_identity.py` runs the whole helper
  against offline `gh` and `shuf` doubles from
  `tests/pr_babysitting_comment_test_support.py`, and snapshots the diagnostics
  for each outcome with a fixed clock and run ID.
- `tests/test_pr_babysitting_comment_identity_properties.py` property-tests
  routing, retry, body-preservation, and redaction invariants with Hypothesis.

## Subagent manifest

`agents/subagents.yml` is the provider-neutral source of truth for the managed
subagents (`wyvern`, `scribe`, `alchemist`, `scrutineer`, `journeyman`,
`artisan`, and `natural-philosopher`). For the user-facing description of what
each subagent does and how downstream provisioning renders the manifest, see the
`## Sub-agent definitions` section in [docs/users-guide.md](users-guide.md).
This section covers the test-loader concerns and, for the `scrutineer`
subagent, its operating contract.

The manifest expresses MCP access according to each provider's inheritance
model. Claude Code provider blocks use named `mcpServers` allow-lists: every
managed subagent gets CodeGraph, and only the journeyman and
natural-philosopher get Firecrawl and DeepWiki as well. Codex provider blocks
omit `mcp_servers`, so the custom agent inherits the parent's complete,
credentialed registry rather than flattening a partial replacement into its
agent file. Goose provider blocks omit `extensions`, which makes the recipe
inherit the parent session's extensions. The resulting contract keeps Claude
access explicit while allowing Codex and goose to inherit any other parent MCPs
that are already configured.

An `agy` provider block configures Antigravity. `enabled` defaults to `true`,
so an entry without the block is installed there; `model` is `inherit`, `flash`
or `pro`, and is omitted when unset. No other key is accepted.

The optional top-level `agent_tools_subagent_scripts` list declares the scripts
that the subagents run. Each entry has a unique `name` matching
`^[a-z][a-z0-9-]*$`, a `kind` of `executable` (the default) or `library`, and a
`state` of `present` (the default) or `absent`; any other field is an error. A
missing key or an empty list declares none, and a key with no value is an
error. The header comment of `agents/subagents.yml` is the schema reference.

Claude `tools` lists must include exactly one `mcp__<server>__*` pattern for
each declared `mcpServers` entry. Keep these lists synchronized: naming a
server alone does not include its tools in an explicit tool allow-list. The
definition tests pin both built-in tool grants and MCP tool patterns.

### The Ansible-free installer

`install-sub-agents` runs `scripts/install_sub_agents_cli.py`, which renders
the manifest with the package in `scripts/agent_install/`:

- `manifest_yaml.py` reads the file, the only place that parses YAML input;
- `manifest.py` validates the parsed document into the values of `model.py`;
- `providers/claude.py`, `codex.py`, `agy.py` and `droid.py` each hold one CLI's
  rules, typed settings and file, and `render.py` writes the YAML and TOML;
- `codex_config.py` edits `config.toml`, and `toml_headers.py` finds its headers
  and comments by table name rather than spelling;
- `install.py` plans every change before applying any.

A failure in the manifest raises `ManifestError`, and one in `config.toml`
`CodexConfigError`; the command reports either in one line and exits 1.
`config.toml` is re-read and written while holding `config.toml.lock`, the lock
the playbook's writers take. Its settings are defaults: only the
`[agents.<slug>]` entries of managed agents overwrite an existing value. A new
module must be added to `HELPER_TOOLS_SPARSE_PATHS` in `bootstrap-common`;
`tests/test_agent_install.py` fails otherwise.
`tests/test_agent_install_properties.py` checks the slug, quoting, config-edit
and source-containment invariants over generated inputs.
`tests/test_install_context_pack.py` runs the shell entry point against
recording stubs, to check which release it fetches, how it is verified and when
the binary is replaced.

`make parity-check`, part of `make ci`, compares the installer with the
playbook. Run `make df12-ansible` once to fetch the commit in
`tests/agent_install_parity/pin.toml` into `~/.cache/df12-ansible`
(`DF12_ANSIBLE_HOME` relocates it). The command is
`scripts/df12_ansible_cli.py`, and `scripts/df12_ansible_checkout.py` fetches
and checks the checkout for it and for the gate. The gate then runs the role's
provisioning tasks with its real modules and compares every file byte for byte,
including each script's mode and retirement. `RESERVED_SCRIPT_NAMES` in
`scripts/agent_install/manifest.py` must match the role's lists. It never
fetches, and fails when the checkout is absent or modified. It runs outside the
project environment, on the Python and ansible-core versions that the
`Makefile` pins.

Move the pin when the role's subagent tasks or the collection's subagent
modules change. A manifest field that the playbook starts to read must be added
to `tests/agent_install_parity/fixture.yml`.
[ADR 0009](adrs/adr-0009-ansible-free-subagent-installer.md) records why the
rendering is duplicated.

### Test helper: `tests/subagent_manifest.py`

`tests/subagent_manifest.py` loads the manifest with `yaml.safe_load` and
performs structural validation, exposing three public functions:

- `load_subagent_entries()` — returns every `agent_tools_subagents` entry as a
  validated mapping.
- `load_subagent_entry(name)` — returns the single entry whose `name` field
  matches the supplied value; raises `LookupError` if no such entry exists.
- `load_provider(name, provider)` — returns the provider sub-mapping stored
  under `providers[provider]` for the named entry; raises `TypeError` when the
  entry carries no `providers` mapping or the provider value is not a mapping,
  and `LookupError` when the named provider block is absent.

The module deliberately surfaces typed errors at every structural boundary:
`OSError` (manifest unreadable), `yaml.YAMLError` (invalid YAML), `TypeError`
(unexpected shape), and `LookupError` (missing entry or provider). This ensures
a malformed manifest fails loudly rather than silently producing empty or
incorrect test data.

### Test suites

Three test suites consume the helper:

- `tests/test_subagent_definitions.py` — happy-path deployment-contract
  regressions. It asserts specific model choices, sandbox modes, tool grants,
  and load-bearing instruction prose for each subagent. Any edit that weakens
  one of those values fails a test rather than silently degrading a provisioned
  agent.
- `tests/test_subagent_manifest.py` — error-path coverage of the loader. It
  exercises the typed-error contract directly, confirming that malformed or
  incomplete manifests produce the expected exception types.
- `tests/test_natural_philosopher.py` — pins the `natural-philosopher` entry's
  deployment and step-design contracts specifically: its uniqueness, its
  per-provider configuration, and the load-bearing phrases its instructions
  must retain. These are manifest regression tests, not live-model behavioural
  evaluations.

The Scrutineer procedure tests additionally require `bash`, `timeout`, `jq`,
`tee`, and `mkfifo`, the tools named by `MISSING_PREREQUISITES` in
`tests/scrutineer_harness.py`; the affected modules skip at collection when one
is missing. The behavioural modules are
`tests/test_scrutineer_stream_observer.py`,
`tests/test_scrutineer_fallback_status.py`,
`tests/test_scrutineer_actions_procedures.py`, and
`tests/test_scrutineer_ci_wait_properties.py`. The vk watch procedure test,
`tests/test_vk_watch_procedure.py`, is separate: it needs only `bash`, `jq` and
`timeout`, and its tests are collected but skipped, through a module-level
`skipif` mark, when `jq` or `timeout` is missing. It uses a stub `vk`, `gh` and
`date`, so it needs no `vk` install, GitHub App or network.

`tests/test_scrutineer_writes.py` runs every entry script and compares the
files it creates or changes with the paths its usage lists under `Writes:`, and
the files it removes with those under `Removes:`. A script that writes or
removes another file must list it and gain a situation there.
`tests/test_scrutineer_review_threads_properties.py` draws page chains for the
review-thread collector.

### Scrutineer test helpers

Six modules under `tests/` support the Scrutineer procedure tests, one per
concern:

- `scrutineer_gh_fixtures.py`: canned `gh` output, `Assignment` and the option
  groups.
- `scrutineer_gh_double.py`: the strict `gh` double. It validates the
  repository, PR number, run ID, attempt, and commit before returning canned
  output, records every invocation, and appends a violation rather than
  silently answering a misaddressed call.
- `scrutineer_script_steps.py`: the lines that run the shipped scripts.
- `scrutineer_command_scan.py`: the commands each script can run, compared
  with the ones it checks for. Add a command to `scrutineer_require_commands`
  when a script or a library function it reaches starts to use one.
- `scrutineer_harness.py`: prerequisites, the isolated child environment, the
  guard against a real `gh`, `preamble()` and `run_script()`.
- `scrutineer_diagnostics.py`: `outcome()`, the message for an assertion on a
  script's result. It reports the exit status, both output streams and the
  files left in the test's directory.

- `Assignment` names the expected candidate. `base_oid` is the commit ID
  compared with the live base, distinct from the `base_ref` branch name.
- `GhDoubleOptions` holds four typed groups: `StreamOptions` (listener exit,
  notices, events, and markers), `RateLimitOptions` (reset and provider call
  limits), `RunAttemptOptions` (run list, candidate, and watcher), and
  `FallbackOptions` (PR checks, rollups, and rechecks). A flat keyword
  constructor preserves the existing call sites.
- `GhDouble(assignment, options, *, bundle_dir)` answers `gh`. Its
  `invocations` property returns recorded argument lists, and
  `call_times(*prefix)` returns wall-clock start times for matching calls.
- `script_step(name)` returns the line that runs one script under
  `agents/scripts` with the options bound from shell variables, and
  `shared_libraries()` loads the three libraries so a test can call their
  functions.

`tests/fixtures/scrutineer_stream_fake_gh.sh` is the streaming fake used by
`tests/test_scrutineer_stream_observer.py` and the property tests. It records
invocations and exits with status 2 for unmatched calls. Its `FAKE_*` switches
group as URL reads, PR view and check reads, rollup and GraphQL responses,
event-listener notices and events, rate-limit failures, and stall or delay
behaviour.

### PyYAML dependency

PyYAML is a development-only dependency, declared as `pyyaml>=6.0.3` in the
`[dependency-groups] dev` array of `pyproject.toml`. It is not a runtime
dependency of any bootstrap script; only the manifest test helper imports it.

### tomlkit dependency

tomlkit edits Codex's `config.toml` without rewriting what the user wrote. It
is declared as `tomlkit>=0.13,<1` in three places, which change together: the
`[dependency-groups] dev` array of `pyproject.toml`, for the tests;
`PARITY_PYTEST` in the `Makefile`, for `make parity-check`; and the inline
metadata of `scripts/install_sub_agents_cli.py`, through which `uv` provides it
when `install-sub-agents` runs.

### Scrutineer scripts

The `scrutineer` instructions say when to run each script and how to report its
result. The procedures are Bash scripts under `agents/scripts`, declared under
`agent_tools_subagent_scripts` in `agents/subagents.yml` and installed to
`~/.local/bin`: `executable` files with mode `0755`, `library` files with mode
`0644`. A renamed or retired script stays in the list with `state: absent`.

| Script                           | Kind       | Procedure                                   |
| -------------------------------- | ---------- | ------------------------------------------- |
| `scrutineer-common`              | library    | Options, repository names, child cleanup    |
| `scrutineer-rate-limit`          | library    | Clock and shared rate-limit state           |
| `scrutineer-checks`              | library    | Provider rollup, expected checks, decisions |
| `scrutineer-stream-wait`         | executable | Event Streams wait                          |
| `scrutineer-status-wait`         | executable | Status-only wait                            |
| `scrutineer-resolve-pr-runs`     | executable | Runs behind a PR's checks                   |
| `scrutineer-resolve-commit-runs` | executable | Runs of one commit                          |
| `scrutineer-verify-run`          | executable | Run identity verification                   |
| `scrutineer-watch-run`           | executable | Bounded `gh run watch`                      |
| `scrutineer-snapshot-attempt`    | executable | Final attempt snapshot                      |
| `scrutineer-recheck-attempt`     | executable | Latest-attempt recheck                      |
| `scrutineer-failed-log`          | executable | Failed-step log capture                     |
| `scrutineer-review-threads`      | executable | GraphQL review threads                      |
| `scrutineer-vk-watch`            | executable | Pull-request CI wait through `vk`           |

Rules for changing them:

- A new `gh` call that can hang runs through `scrutineer_bounded`, which keeps
  the script able to act on a signal. Most reads in the bodies moved from the
  embedded shell are still foreground `timeout` calls, so a signal waits for at
  most that bound. A timeout or a failed read is incomplete evidence, never a
  verdict or an empty result.
- `scrutineer-verify-run --attempt-root` creates the per-attempt evidence
  directory, because the attempt number is not known before its read.

- A script finds its libraries beside itself through `BASH_SOURCE`, so it runs
  from the checkout and from `~/.local/bin` alike.
- Each script names every library it sources in its `for library in` line, so
  a missing one exits `3`.
- `scrutineer-snapshot-attempt` prints `snapshot=current`, `incomplete` or
  `deferred`; only `current` says `run.json` is this read.
- Identity decisions (`candidate_identity`, `compare_identity`) are pure
  functions in `scrutineer-checks`; scripts do the reading and writing.
- Inputs are options only. `scrutineer_parse_options` clears every input
  variable first, so nothing leaks in from the caller's environment.
- Each process is separate. State passes between steps through files in the
  evidence bundle: `scrutineer-watch-run` records `call.deadline` in its
  `watch-call-*` directory, and the snapshot, recheck and failed-log steps read
  it through `watch-latest`.
- Exit `0` means the step recorded its outcome, not that CI passed. `2` is a
  usage error and `3` a missing library or command. `scrutineer-review-threads`
  adds `4` (rate limited) and `5` (incomplete).
- A child started with `&` is tracked with `scrutineer_track`, so the exit and
  signal traps stop and join it. Bash defers a trap until a foreground command
  ends, so long sleeps use `scrutineer_sleep` and every other foreground read
  stays bounded.
- `make lint` runs `agent-script-lint`, which needs `shellcheck` and checks
  every file under `agents/scripts`.

### Scrutineer operating contract

`scrutineer`'s `instructions` body in `agents/subagents.yml` is the
authoritative source for this contract; it is pinned by
`tests/test_subagent_definitions.py`. An assignment combines up to three
independent scopes:

- Deterministic local commit gates: `make check-fmt`, `lint`, `typecheck`,
  `test`, `markdownlint`, `nixie`, plus `test-podman` when the change surface
  touches an Ansible role, module, playbook, or Molecule scenario.
- An optional `coderabbit review --agent` pass, gated on every applicable
  deterministic gate above passing first.
- GitHub Actions monitoring.

A monitoring-only assignment starts neither of the other two scopes and records
them as `not-requested` rather than passed or silently skipped.

Gates run strictly sequentially within the candidate, but sequencing does not
mean waiting for the host to become idle. The scrutineer starts each gate once
and lets Cargo's package-cache lock and any compiler-admission queue serialize
the work. It does not wait for unrelated repositories or worktrees, does not
kill, retry, or duplicate a queued build, and waits outside the queue only for
an explicitly identified exclusive resource. Unhealthy admission is reported
with its status output.

All monitoring is foreground-only: polls, waits and watchers must finish in the
active turn. Do not start detached work or rely on a background result. The one
exception is the Lody handoff. Only when `LODY_SESSION_ID` is set, only for a
templated wait (PR CI checks, CodeRabbit's formal review, a `comenq` request
queued on a local daemon, or an assessment reply), and only after one complete
foreground round (for CI, one pass of the PR CI wait transport order), the
scrutineer stops polling and reports the pending items as pending with the
status `lody-wait-proposed` and a ready-to-register `lody_automation` command
built from `skills/pr-babysitting/references/lody-automation-waits.md`. The
scrutineer cannot register the wait: the supervising agent does, and a proposal
is not monitoring. Without `LODY_SESSION_ID` the hard rule is unchanged. Before
either GitHub monitoring flow, create one private evidence bundle under `/tmp`
with `umask 077` and `mktemp -d`; retain it for all requested flows. If the
observation deadline arrives before evidence is complete, stop polling and
report pending or missing items as incomplete.

GitHub PR agent review monitoring is opt-in and covers reviews and checks
already posted to a PR, separately from starting `coderabbit review --agent`.
Establish the repository, PR number, refreshed head SHA, base, required checks,
exact expected reviewer logins, and deadline before polling. Each poll
refreshes the PR and required checks together, recording each check's terminal
conclusion or pending state and URL. Capture every page of the REST reviews,
inline review comments, and conversation comments collections in the evidence
bundle.

Filter inline discussions using GraphQL `PullRequest.reviewThreads`: resolved
threads are dropped, while unresolved threads retain their comments, authors,
text, paths, anchors and commit SHAs. The outer thread connection and each
thread's nested comments connection have independent cursors; when either
reports another page, advance that connection's cursor separately until
complete and preserve each comment page's thread association. Reviews count as
current only when their submitted `commit_id` equals the refreshed head SHA. A
head change invalidates the prior current-review set. Keep older reviews as
stale evidence. Conversation comments without a commit binding must be tied to
the current head by their text or linked review; otherwise mark them stale or
head-unverified. Preserve unresolved old anchors, using `originalLine` when the
current line is unavailable. Exclude a thread only when it is resolved,
superseded, or no longer applies, and record that reason.

Inspect conversation comments for CodeRabbit pre-merge reports as well as
checks. Preserve failed, warning and passed rows, their explanations,
resolutions and full-details text. A failed pre-merge row remains a finding
even if GitHub's outer CodeRabbit check is green. Match an abbreviated report
head to the refreshed SHA; mark mismatches stale and reports without a head
unverified, so neither can support a clean verdict.

Run complete PR polling rounds in foreground calls shorter than eight minutes,
then inspect the refreshed head and evidence before continuing. Stop at the
deadline. Rate-limit backoff is bounded by whole minutes remaining: if fewer
than 15 remain, report `rate-limited` immediately; otherwise sleep a randomly
selected 15 minutes up to the smaller of 30 minutes or the remaining time, then
retry the failed request at most once and only if the deadline permits. A
second rate limit or a deadline before retry leaves the evidence incomplete.

PR monitoring is complete only when every required check is terminal and each
expected reviewer has submitted a review on the current head. Findings do not
block completion, but they block a clean verdict. At deadline, name each
missing current-head review and pending or missing check. Preserve current-head
review findings verbatim, identify their author, ID and location, and collapse
only exact duplicates at the same location while listing all duplicate
references. The report distinguishes stale, unresolved, head-unverified and
incomplete evidence; it never treats an outer green check or partial collection
as proof of a clean review.

The Lody handoff detects Lody from `LODY_SESSION_ID` (or the `lody_automation`
tool, for an agent that has it). The templates run on the Lody host with a
limited environment, so they need `gh` logged in under `HOME` without a token,
and `comenq` with an explicit `--socket`. The `isdone` predicate reads both the
exit status and standard output: a `posted` line and a `removed` line both exit
`0` and resume with different instructions, `1` keeps waiting, and `2` throws,
as does an unrecognized outcome. It does not test for support or fall back
itself. The agent runs `comenq isdone` once before registering and selects the
`comenq list` template, which matches the identifier exactly, when the client
does not know the subcommand or the daemon is too old for it. `--help` is not a
sufficient probe, because it succeeds against an older daemon.

Actions monitoring requires an authenticated `gh` CLI and `jq`. For a
github.com pull request the scrutineer first tries `vk watch`, which is
optional: it needs the `vk` command on `PATH` and a GitHub App installation set
up as
[`operations.md`](../skills/pr-babysitting/references/operations.md#prefer-vk-watch)
describes, and it runs only when `vk watch --help` succeeds and lists
`--required`. A host without them uses the Event Streams and polling paths
unchanged. It runs as one foreground call whose stdout, stderr and exit status
go to the evidence bundle. The contract, including every exit code, lives once
in
[`operations.md`](../skills/pr-babysitting/references/operations.md#prefer-vk-watch);
the scrutineer definition, the `pr-babysitting` skill and the
`comenq-coderabbit` skill refer to it, and `tests/test_vk_watch_ci_wait.py`
pins that division. `vk watch` pins the head (`--expect-head`) but not the
base, so after a pass the `scrutineer-vk-watch` script reads the live head and
base once with `gh pr view` and reports `superseded` if either differs from the
assignment, as the Event Streams path does; an unreadable identity reports
`pass-incomplete`. Exit 0 is a verdict unless `evidence_complete` is false or,
when present, `requirements_complete` is false (it appears only with
`--required`). On exit 5 with `no_required_checks`, the watch is rerun once
without `--required` before any fallback. On exit 2 with `host_config_missing`
(or another host configuration code), exit 3 or 5, the scrutineer uses the
fallbacks and never creates credentials itself. Without `vk watch`, or on those
exits, it prefers GitHub Event Streams for a github.com pull-request
check-suite wait when `gh` is 2.105.0 or later, Event Streams preview access is
enabled for the account, and the runtime can run the joined foreground observer
loop and read its local logs. It runs the listener as a joined background child
of one foreground call:

```bash
gh event listen --resource PR_URL \
  --event com.github.pull_request.check_suite.status.changed.v1 \
  --follow --timeout TIMEOUT
```

The call deadline is established before the PR URL is resolved, so URL
resolution counts against the same bound. The call is bounded by the lesser of
30 minutes, the execution allowance, and the observation deadline; the
listener's own timeout leaves a five-second cleanup margin inside it. The
observer reconciles on every attach or reconnect notice, every event, and each
status checkpoint, and stops the listener intentionally once every applicable
check is terminal. Each read is bounded by `reconcile_timeout_seconds` and the
remaining call deadline. The terminal test reads the complete
`statusCheckRollup` from `gh pr view`, not the deduplicated `gh pr checks`
view, and requires every entry in `expected-checks.txt` to appear. A plain
entry is a check name or context, matched against any provider and never
against a workflow name; `workflow::name` requires a row from that workflow or
provider. The provider part may name a workflow or status context from the
rollup, or an app slug/name or status creator login resolved from one bounded
GraphQL query over the commit's `statusCheckRollup.contexts`; this is how
duplicate names from different providers are kept distinct. The reader follows
`pageInfo.endCursor` through at most ten pages and accepts a complete result
within that bound. An absent connection, a missing or non-advancing cursor, an
exceeded bound, or a failed page is incomplete evidence for that checkpoint,
not a missing check. The scripts define `fetch_provider_rollup_to`,
`fetch_live_candidate`, `gather_reconcile_evidence`, and `confirm_read` as
command steps; `expected_entry_present`, `provider_entry_present`, and
`live_candidate_matches` as pure predicates; and `decide_checkpoint` and
`decide_confirmation` as pure decisions over explicit inputs. It also defines
`now_epoch`, which reads `SCRUTINEER_NOW` when a test pins the clock and
otherwise calls `date +%s`, and `status_gate_active`, which both procedures use
instead of repeating the backoff and block file checks. `record_rate_limit` and
`apply_rate_limit_recovery` are the only writers of `status-check.backoff` and
`status-check.blocked`; the other steps record only scheduling and evidence
files such as `status-check.due`, `status.refresh`, `run-list.failed`, and
`verification.incomplete`. A failed PR read is `observation-error`; an
incomplete provider page holds the checkpoint open rather than becoming a
verdict, and a changed head or base is `superseded`, not a check verdict. Each
call writes to its own `stream-call-*` directory and points `stream-latest` at
it, so bounded retries preserve earlier evidence. A runtime that cannot run the
joined observer loop does not qualify for the stream path. `gh run watch` is
the bounded fallback for standalone Actions runs, exact-commit or post-merge
jobs, older CLIs, non-github.com hosts, accounts without preview access,
runtimes without the joined observer loop, and required commit statuses, which
check-suite events do not cover. `gh run watch` does not support fine-grained
PAT authentication, and the agent must never broaden permissions or change
authentication to make watching work. A missing `gh` or `jq` is classified
`infrastructure-error` rather than reported as a successful observation.

The stream reports that one check suite completed; it does not report that
every check passed, and GitHub sends no "all checks completed" event. The
manifest requires a live refresh of the PR head and the complete applicable
check set after every attach or reconnect notice, after every event, and at
each independent status checkpoint, because GitHub does not replay events and
the attach race would otherwise hide a completion. The complete
`statusCheckRollup` preserves duplicate names from different providers and
non-required failures that a deduplicated `gh pr checks` view can hide. Both
`Listening for events.` and `Listening for events on a new subscription.` are
attachment notices. An event is a prompt to refresh, never a verdict. If the
head or base moved, the observer stops with `stop_reason=superseded` and the
new candidate is reassessed. Listener exit status `8` is an observation
checkpoint: the observer refreshes and continues while work remains pending and
budget remains. An outer `timeout` status `124` is the assignment deadline only
when the assignment budget was the binding limit; when the execution allowance
or the 30-minute cap expired first, it is another bounded-call checkpoint. A
terminal stop kills the listener deliberately and records
`stop_reason=terminal`; a failed or timed-out PR read records
`observation-error`; any other listener or API error is a transport failure,
kept separate from check conclusions. A `403` naming Event Streams enablement
selects the fallback and is not retried. A PR-level event is never attributed
to a specific run or attempt; after an event the observer re-resolves and
verifies candidates before recording a conclusion.

Correlation in the polling fallback is explicit: repository via
`--repo OWNER/REPO`, expected commit SHA, run ID and attempt. Candidate
resolution and verification are published, executable procedures rather than
prose guidance. `gh pr checks` links are parsed into `candidate-runs.txt`, or
`gh run list --commit` resolves commit-scoped work, and every candidate is
confirmed with `gh run view` before it may enter the watch or evidence steps.
Verification records one of five `candidate-identity.txt` states — `verified`,
`pr-head-synthetic-merge`, `sha-mismatch`, `base-mismatch`, or
`base-unverified` — because a `pull_request` run reports the PR head as its
`headSha` while GitHub actually builds a synthetic merge of that head into the
base. A `base-mismatch` is a successful live read that differs from the
assigned base and marks the evidence superseded; `base-unverified` is a failed
or empty read and holds the candidate for another check. A PR-scoped run with
no association for the assigned PR, or no base SHA in that association, is
`base-unverified` and is rejected with the reason recorded; a fork run without
a run-bound base falls in that class and is not watched. Neither base state
permits the candidate to enter the watch. `gh run watch` does not pin an
attempt, so the latest attempt and candidate identity are rechecked before
hand-off; superseded evidence is retained and reported as stale rather than
silently transferred to the new attempt.

Observation is bounded and read-only. The stream observer polls only local log
files between GitHub reads, and its status checkpoint is the only periodic API
read; the whole call is bounded by the lesser of 30 minutes, the execution
allowance, and the remaining observation budget, and each read is further
bounded by `reconcile_timeout_seconds`. `gh run watch` blocks until the run
completes, and neither `--exit-status` nor `--interval` bounds it, so the
fallback watcher is wrapped in `timeout`, using a fallback call deadline
derived from the smaller of the execution allowance and the remaining
observation budget, with the watcher capped at `status_checkpoint_seconds`
inside that deadline. After each bounded watcher call, the fallback refreshes
`gh pr checks` so a commit status that completes without a suite event is
observed at the next checkpoint; the refresh is bounded by the remaining call
deadline and skipped once it has expired, so a watcher that consumes the
foreground allowance defers the refresh to the next call. A watcher that exits
`124` at its own checkpoint also skips it, and the next call performs the due
refresh. A pull request with no candidate Actions run uses a status-only loop
instead, with the same 60-second interval, backoff, block, and evidence rules;
it reads the complete `statusCheckRollup`, revalidates the candidate and
expected checks, re-reads the live head and base after the provider snapshot,
and stops on a terminal observation, supersession, a block, or the call bound.
It preserves `status-check.last` across calls so the interval holds, refreshes
the Actions run links before a terminal stop so a newly started run stops as
`new-runs`, and reports a `bounded-call` stop when the foreground allowance
expires before the assignment deadline. A `124` from assignment-budget expiry
is recorded as a distinct `deadline-reached` outcome; one from the execution
allowance or status checkpoint is a bounded-call checkpoint. Neither is a
workflow failure. A stream listener's own `8` is an observation checkpoint
rather than a deadline or a failure. While a status refresh records a future
rate-limit reset or an unresolved block, `status-check.deferred` carries that
decision to the attempt snapshot, latest-attempt recheck, and failure-log
retrieval: those steps make no API call and write `view.deferred`,
`recheck.deferred`, or `failed-log.deferred` so the evidence stays visibly
incomplete until a reset is available. An observation deadline stops only local
observation; hosted runs are never cancelled. The assignment never reruns,
dispatches, approves, merges, or edits a workflow.

Only `status=completed` with `conclusion=success` counts as success. Every
other conclusion, and any pending, missing, or inaccessible requested work, is
preserved and never collapsed into an all-success claim. CLI, credential,
permission, and API problems are classified `infrastructure-error`, distinct
from a workflow failure; a nonzero `gh run watch` exit code is not by itself a
verdict.

Evidence is written to a private `mktemp` directory under `/tmp` created with
`umask 077`, with a `run-<id>-attempt-<n>` subdirectory per run and attempt in
the polling fallback. For a stream wait, each call has a `stream-call-*`
directory holding `event-stream.exit` (the stop reason, listener status, and
timestamp) and the expected-checks input; `stream-latest` points at the newest
call. `event-stream.jsonl` and `event-stream.stderr` exist once the listener
starts, so a preview denial before the first checkpoint leaves them for
inspection; each live reconciliation checkpoint as `reconcile-<n>.json`,
`.tsv`, and `.status` exists only when a reconciliation ran. A call paused by
shared backoff intentionally has only the exit record and expected-checks
input. Those artefacts are transport evidence; the run and attempt artefacts
below belong to the polling fallback and to any post-event evidence capture. A
rate-limited `gh pr view` skips that checkpoint's `gh pr checks` request; a
pending `gh pr checks` exit `8`, a timed-out `124`, or an empty table prevents
a terminal stop until the next complete read, and the terminal path revalidates
the live head and base with one more bounded read. A stream call also checks
the shared backoff before resolving the PR URL, and a failed copy of a
non-empty expected-checks input is an observation error. Resolution and
verification add their own artefacts to that bundle: `pr.json` and
`candidate-runs.txt` for PR-scoped resolution, with `non-actions-checks.txt`
recording checks that are not Actions runs; `run-list.json` and
`candidate-runs.txt` for commit-scoped resolution, with `candidates.missing`
written only when no runs were found for the commit; and `candidate.json` plus
`candidate-identity.txt` for verification. The shared `status-check.*`
scheduling, backoff, and block markers live in the assignment bundle root
(`assignment_bundle_dir`) rather than a per-run directory, so a limit observed
for one run still gates the next. The bundle also holds `run.json` and a
`watch-call-*` directory per bounded watch call; each call writes
`watch.bound`, and `watch-latest` points at the newest. `watch.log` and a new
`run.json` snapshot are conditional: a call deferred by assignment-wide backoff
starts no watcher and takes no snapshot. Each snapshot step writes
`snapshot.state` (`pending` before it reads, then `current`, `incomplete` or
`deferred`), and failure-log capture uses `run.json` only when it says
`current`, so no earlier, deferred or interrupted read supplies a status. A
status-only wait writes `status-only.stop` with its outcome and
`status-only.bound` with its read count, elapsed time, and end timestamp. Each
refreshed commit-status view is retained as
`status-check-<watch-call-tag>-<timestamp>.tsv` for a watcher refresh and
`status-check-status-only-<timestamp>.tsv` for status-only discovery, and
`recheck.json` covers the attempt recheck before hand-off, with
`attempt.superseded` written when the latest attempt differs from the one the
evidence covers, or when a successful live base read confirms a different base.
A failed base read records `verification.incomplete` and leaves supersession
unproven. `failed.log` and `failed-log.stderr` are conditional: they are
captured only for a run that has reached `status=completed` with a non-success
conclusion. The procedure enforces this condition itself, reading `status` and
`conclusion` from the already-captured `run.json` with `jq` rather than making
a second API call. A successful, still-pending, missing, or inaccessible run
legitimately has no failure-log artefacts; the procedure instead writes a
`failed-log.omitted` note recording the observed status and conclusion, so the
omission is self-describing. The root `summary.md` manifest records the reason
for any expected artefact's absence, so an omission is never ambiguous between
"not applicable" and "retrieval failed". Failed-step log capture is never gated
on watcher success with `&&`, and retrieval exit codes are recorded separately
from the observed Actions conclusion. Logs stay private, and secrets are
redacted from any excerpts.

The scripts under `agents/scripts` are the single authoritative copy of these
procedures; see [Scrutineer scripts](#scrutineer-scripts).
`tests/test_scrutineer_actions_discovery.py` and
`tests/test_scrutineer_actions_procedures.py` run them against a `gh` double
that validates repository, run ID, attempt, commit SHA, and required flags. The
stream and fallback suites run them too:
`tests/test_scrutineer_stream_observer.py` runs the observer against a
streaming fake `gh`, covering reconciliation before listener exit, the
resubscription notice, a status-only wake-up, and a transport error.
`tests/test_scrutineer_scripts.py` covers option handling, exit statuses,
installed copies, signal handling, review-thread paging, and the agreement
between the manifest, the instructions and the shipped files.
`tests/test_scrutineer_step_guards.py` drives each step into its guards
(back-off, time bounds, rate limits and moved pull requests), and
`tests/test_scrutineer_library.py` covers option parsing and child bookkeeping
in `scrutineer-common`, and `tests/test_scrutineer_rate_limit_properties.py`
states the rate-limit and checkpoint rules as properties.
`tests/test_scrutineer_terminal_guards.py` holds both waits back from a wrong
success. `tests/test_vk_watch_procedure.py` runs `scrutineer-vk-watch` against
a stub `vk`, `gh` and `date`, and covers every exit code, the rerun, the
deadline arithmetic, the evidence numbering and the live head and base check.
`tests/test_subagent_definitions.py` pins the Scrutineer models and
load-bearing instruction requirements, including foreground-only monitoring and
the PR review workflow; update those contract assertions when the authoritative
manifest changes.

The Lody wait templates are executable. `tests/test_lody_automation_waits.py`
extracts each `js` fence from
`skills/pr-babysitting/references/lody-automation-waits.md`, substitutes
literals for its placeholders, and runs it under Node through
`tests/lody_wait_harness.js` against a scripted `ctx.exec`, covering the
`comenq isdone` and `comenq list` branches, the CI predicate (the complete
`statusCheckRollup`, including a hidden duplicate pending leg, `StatusContext`
entries and a missing expected check), and the CodeRabbit-status and
assessment-reply predicates, and their thrown errors. The harness runs the
templates' own `--jq` filters through the real `jq`.
`tests/test_lody_automation_waits_properties.py` drives the same predicates
with Hypothesis, one Node process per test. The behavioural module also pins
the wait-counts-only-after-a-wait-ID and Lody preference wording in
`skills/comenq-coderabbit/SKILL.md` and the `lody-wait-proposed` and
`LODY_SESSION_ID` gate in `agents/subagents.yml`;
`tests/test_subagent_definitions.py` keeps the scrutineer phrase test. These
tests need `node` and `jq`, and skip at collection when either is missing; CI
installs Node 22 with `actions/setup-node`. When a template changes, run
`uv run pytest tests/test_lody_automation_waits.py tests/test_lody_automation_waits_properties.py`.

### Test helper: `tests/lody_wait_support.py`

`tests/lody_wait_support.py` lets the behavioural and property tests run the
published wait predicates directly. Its `template` helper selects a `js` fence
by heading and index from
`skills/pr-babysitting/references/lody-automation-waits.md`. The `render`
helper fills its placeholders with literals. Use `run` for one rendered program
and scenario, or `run_cases` for a batch. The latter runs
`tests/lody_wait_harness.js` in one Node process and requires a successful exit
within 120 seconds.

Build scripted command responses with `reply` for exit status and output,
`head_reply` for the PR head and `comment` for an assessment reply. Combine
`check_run` and `status_context` entries with `rollup_reply` to exercise a CI
snapshot. Each case produces an `Outcome` whose `result`, `threw` and `calls`
fields record the return value, any thrown error and the commands attempted. Use
`waits` and `resumes` to check the decision and `text` to inspect the resume
message.

### vidai-mock skill behavioural suite

`skills/vidai-mock/SKILL.md` makes claims about the behaviour of a binary it
does not ship: exact status codes, error envelopes, header values, stream
framing and scripted-fault semantics. The suite under `tests/vidai_mock` starts
the real VidaiMock release the skill targets and checks those claims, so a
retarget cannot silently leave the skill describing behaviour the release no
longer has.

```bash
make vidaimock          # once: fetch and verify the pinned release
make vidai-mock-check   # the suite, part of `make ci`; never downloads
```

The release is pinned in `tests/vidai_mock/pin.toml`: version 0.5.0, the
`linux-x64` archive from the GitHub release, and two SHA-256 digests, one for
the archive and one for the unpacked `vidaimock` binary. `make vidaimock` is
the only networked step. It downloads the archive (about 3 MB), refuses it
unless the digest matches and unpacks it in a private staging directory. Each
install uses its own partial archive. After verifying the executable, the
installer moves the entire staged version directory, including any extra
archive files, to `~/.cache/vidaimock/<version>` on first installation. Set
`VIDAI_MOCK_HOME` to relocate the cache. When repairing a non-empty version
directory, the installer replaces only the executable. The version and archive
root must each be a single directory name. The binary path must be relative to
that root, with no empty, `.` or `..` components. The installer is
`scripts/vidaimock_cli.py`, a Cyclopts front end over the standard-library
module `scripts/vidaimock_pin.py`; it supports Linux on x86-64 only and refuses
any other platform by name. It does not reuse `scripts/model_check_checker.py`:
that module's pin is the FizzBee `Checker` record, its files are a launcher
tree rather than one binary, and its diagnostics name FizzBee and
`make fizzbee`. Sharing it would have meant parameterizing both, which is more
machinery than a separate module.

`make vidai-mock-check` fails, and never skips, when the binary is absent, is
not the pinned bytes or is not executable. An autouse session fixture in
`tests/vidai_mock/conftest.py` hashes the installed binary and calls
`pytest.fail` with a message that names `make vidaimock`, so every test errors
with the repair instruction. `tests/test_vidaimock_install.py` proves this with
a child pytest run against an empty install directory, and covers the installer
(idempotence, an archive with another digest, an altered binary, the platform
check) with a fabricated archive and no network. The CI workflow runs
`make vidaimock` as its own step before `make ci`, beside the FizzBee step.

`tests/test_vidaimock_cli.py` runs the CLI against a local archive and checks
its diagnostics without contacting a release server. Hypothesis tests in
`tests/test_vidaimock_pin_properties.py` exercise the manifest schema.
`tests/vidai_mock/test_vidai_mock_properties.py` varies the chunk encoding,
read boundaries and stream termination.

The suite is a pytest-bdd suite. Each feature file under
`tests/vidai_mock/features` restates one family of the skill's claims, and each
module starts its own binary on a free loopback port with `--host 127.0.0.1`
and only the flags its scenarios need, waits for `GET /health`, captures stderr
to its scratch directory, and stops only the process it started.
`tests/vidai_mock/vidai_support.py` holds the harness. It uses `http.client`
for ordinary requests and parses the chunked transfer framing itself for
streams, so a scenario sees each HTTP chunk, when it was read and whether the
terminating chunk came, which a buffering client hides. Fixture providers and
scenario files are under `tests/fixtures/vidai_mock/config`.
`test_vidai_mock_controls.py` holds the negative controls: a wrong expectation
is rejected against the real server, and the stream reader is pointed at a
scripted peer to prove it tells a dropped stream from a finished one and keeps
chunk boundaries and timing.

One scenario ties the pin to the skill: the ``Target version: `vidaimock` X``
line in `SKILL.md` must equal the pinned version, so retargeting the skill
means moving the pin, its digests and the skill together, and running the suite
against the new release. Timing assertions measure from request start to
consumption of the delayed event, with a generous upper bound that only catches
a hang. A descheduled reader can consume buffered chunks together, so intervals
between chunk reads cannot reliably measure the server delay.

The suite lives in a subdirectory because `make test` runs `tests/test_*.py`,
which the subdirectory never matches. That keeps one owner for the suite:
`make ci` runs `vidai-mock-check` once, and `make test` stays runnable on a
host that has not run `make vidaimock`.

### Skill manifest tooling dependencies

`skills-ref` and `yamllint` are also development-only dependencies in the
`[dependency-groups] dev` array:

- `skills-ref` is pinned by git URL to a specific commit, subdirectory
  `skills-ref`; it provides the `skills-ref validate` command that enforces the
  Agent Skills manifest schema. Invoke it via `uv run --group dev skills-ref`.
- `yamllint` is invoked via `uv run --group dev yamllint`. It is declared
  explicitly because it was previously called as a bare binary and passed in CI
  only because the GitHub ubuntu runner image happens to ship it, which made
  the gate depend on the runner image rather than the declared environment.

## Weave Git merge-driver boundary

The `weave-git-merge` skill documents Weave, an entity-aware Git merge driver
that Git invokes per selected path during merges, rebases, and cherry-picks.
The user-facing summary lives in the "Entity-aware Git merges" section of
[docs/users-guide.md](users-guide.md); this section covers what maintainers
must preserve when changing the skill or its tests.

Weave is an optional local developer tool, not a repository-wide dependency
this project adopts; this branch only ships a skill that documents it, so
adopting Weave repository-wide would need its own ADR.

### Weave is a tool, not an autopilot

The skill opens with a non-negotiable section: a clean Weave merge is not
evidence of a correct merge, and every Weave-resolved merge, rebase, or
cherry-pick must pass the repository's full commit gate before it is committed,
continued, or pushed. The same section requires the resolved diff to be
reviewed with particular scrutiny for non-code content and for constants and
literals, using the procedure in "Scrutinize non-code content and constants".
The ordering is operational: merges and cherry-picks run with `--no-commit` so
the staged result is reviewed and gated before it is recorded, a rebase replays
on a detached `HEAD` with the full gate and a review stop after every replayed
commit as its `--exec` step (untrusted changes run the same procedure in an
isolated, credential-free checkout, and unattended work needs an exclusively
owned linked worktree) and moves the branch with a compare-and-swap
`git update-ref` only after a ledger shows every replayed commit passed the
gate and reached its review stop (the skill's "Gate a rebase before the branch
moves" procedure, executed by `tests/test_weave_gated_rebase.py`), and
executable gate steps for untrusted changes run in an isolated, credential-free
checkout. The review helper `changed_lines` is extracted from `SKILL.md` and
executed by `tests/test_weave_review_commands.py`; the scrutiny section's
completed-rebase comparison, staged-merge `--cached` comparison, and non-code
and literal enumeration are executed by
`tests/test_weave_scrutiny_commands.py`; all three test modules share
`tests/weave_review_support.py`. Hypothesis properties in the review and
gated-rebase modules cover the `changed_lines` shift, order, and file-identity
invariants and the branch-move invariant over generated replay chains. The
staged-content gate runs in a throwaway linked worktree on a temporary commit
of the index, and `tests/test_weave_review_commands.py` checks that it sees the
clean-filtered staged bytes while leaving unstaged edits and the index
untouched, and that a gate which rewrites a tracked file fails with its change
kept as a patch. Every replay stops, not only one whose `changed_lines` output
differs from its source commit, because a match cannot place an edit inside a
long run of identical lines; the stop prints the replay's hunks with their line
numbers for that read, and every rebase example in the skill carries the same
review step with `--no-reschedule-failed-exec`, so a configured rescheduling
cannot rerun a stop forever, and `--no-update-refs`, so `rebase.updateRefs`
cannot move the branch before the compare-and-swap finish. Each rebase replays
exactly `BRANCH_BASE..OLD_HEAD` with `--onto`, the review step takes each
replay's source from the last `pick` in Git's done list rather than from a
position, so a skipped or dropped commit cannot shift the pairing, and the step
quotes the review script's path with `printf %q`.
`test_every_rebase_example_runs_the_gated_procedure` scans every Bash block in
the skill, its references, and this guide, and fails on any `git rebase` that
lacks the review step, `--no-update-refs`, or the
`--onto "$TARGET" "$BRANCH_BASE"` boundary, unless a preceding
`# replay-boundary exception:` comment states why. Git runs each `--exec` step
through `/bin/sh`, and where that is dash, as on the Ubuntu CI runner, exported
bash functions are dropped, so the review script embeds the helper's definition
instead of relying on `export -f`. The gated-rebase tests therefore run from a
minimal environment holding only `PATH`, `HOME`, and fixed Git identity and
configuration, with a `bash` shim first on `PATH` that discards `BASH_FUNC_*`
variables; a step that leans on the caller's shell fails locally as it does in
CI, even where `/bin/sh` is bash. The skill tests assert these requirements, so
reword them only with the tests.

### Read-only primary checkout

Unattended merge and rebase work belongs in a linked worktree. The primary
checkout is a coordination anchor for that unattended work, not a scratch,
formatting, or conflict-repair surface: do not rebase, resolve conflicts, or
run ad-hoc fixes directly in it.

### Candidate-bound evidence

Before any history rewrite, record `OLD_HEAD`, the exact fetched `TARGET`
commit, and `MERGE_BASE`. A completed rebase produces a new candidate, so any
gate or review evidence bound to the old head is stale for acceptance once the
replay finishes. Preserve the old evidence as historical record, then rerun the
candidate-bound checks the repository requires against the new `HEAD`.

### Ambient Weave bypass rules

Unattended multi-commit or long-lived-branch rebases default to Git's built-in
merge machinery with `merge.conflictStyle=zdiff3` whenever Weave is selected
only by ambient global or clone-local configuration; ambient selection is not
repository consent for that scale of unattended replay. A tracked
`.gitattributes` rule is explicit repository opt-in for attended merges and
requested dogfooding; the estate baseline still routes an unattended long-lived
rebase through Git's text merge unless dogfooding is explicitly requested,
using the command-scoped driver override described next. Setting
`core.attributesFile=/dev/null` cannot override tracked or clone-local rules —
that limitation is why the scope matrix in the "Bypass recovery" subsection
below exists.

### Estate baseline and driver override

The skill assumes the `dev-env-rocky` deployment that pins Weave to `v0.7.1`
and separates registration from attribute-based activation: the driver is
registered globally as
`WEAVE_EVENT=1 '<home>/.cargo/bin/weave-driver' %O %A %B %L %P`, and
`merge.conflictStyle=zdiff3` is global. Registration does not select Weave.
Managed user-wide enrolment writes a marker-delimited block to the global Git
attributes file that Git reads (`core.attributesFile`, otherwise
`$XDG_CONFIG_HOME/git/attributes`, otherwise `~/.config/git/attributes`) and
selects `merge=weave` for `rs`, `py`, `ts`, and `tsx` by default. Data,
Markdown, and lock-file extensions are refused user-wide; repositories may
still enrol reviewed paths through their own attributes. Repository attributes
take precedence over the global block, so a repository can bypass enrolment with
`*.rs !merge` or `*.rs merge` in the clone's `info/attributes`, or
`*.rs merge=text` in `.gitattributes`. An unspecified `merge` attribute falls
back to `merge.default`, so `!merge` bypasses Weave only when that setting does
not name Weave; a bare `merge` attribute selects Git's built-in text merge and
reports `merge: set`, while `merge=text` names the `text` driver, so a host
`merge.text.*` section takes its place, or aborts when the section has no
driver command, and the form is safe only when that section is absent.
Attribute precedence still applies, so verify the effective value with
`git check-attr merge`. `info/attributes` lives outside `.git` in a linked
worktree; resolve it with `git rev-parse --git-path info/attributes`, and note
that every worktree of the clone shares it. The host preflight also reads
`merge.default` and the whole `merge.text.*` section, because the first turns
an unspecified path back into Weave and the second registers a custom driver
for every `merge=text` rule; a section with only `merge.text.name` set aborts
the selection rather than restoring the built-in. The sanctioned command-scoped
bypass replaces the named driver for one command rather than editing attribute
files:
`-c merge.weave.driver='git merge-file --zdiff3 --marker-size=%L %A %O %B'
-c merge.weave.recursive=text`,
repeated on every `--continue` or authorized `--skip`; any `--exec` guard runs
only on commits trusted to execute as the local user, and the recursive driver
name requires the `merge.text.*` section to be absent because a criss-cross
merge uses it to build virtual ancestors. The override does not forward `-X`
options to the external driver, so paths that need native `-X` behaviour belong
on a bare `merge` attribute instead. The scope matrix keeps the attribute-level
rows for hosts that have not been reconciled. Tests must keep both routes
executable against real Git.

### Setup scopes

`weave setup` writes three mutually exclusive scopes:

- default — tracked `.gitattributes`, shared with the whole team. Since Weave
  0.4.0 the extension list is derived from the parser registry with the
  extensions it declines at the source subtracted, so the output needs review
  before it is accepted;
- `--local` — untracked clone-local `info/attributes`, this clone only;
- `--global` — global Git config plus a global attributes file. When
  `core.attributesFile` is unset, Git falls back to
  `$XDG_CONFIG_HOME/git/attributes` or `$HOME/.config/git/attributes`. The
  estate baseline prohibits this scope: it writes user-wide attributes outside
  the managed enrolment block, claims nearly every extension the parser
  registry supports — the registry minus the extensions it declines at the
  source (`.hs`, `.vue`, `.erb`, and the `.svelte*` family) — including refused
  Markdown and data formats such as `*.md` and `*.csv` though not `.lock`, and
  can replace the managed driver registration.

Both per-repository scopes also write `merge.weave.driver` into the
repository's local Git config as the bare driver path followed by
`%O %A %B %L %P`, without `WEAVE_EVENT=1` and without shell quoting. Local
config outranks the global registration for every path Git sends to Weave,
including paths selected only by the managed block, so a repository-local setup
replaces event capture and the quoted canonical path for that clone whatever
attributes select. On a managed host, opt in through attributes alone, or
verify the effective command with
`git config --show-origin --get merge.weave.driver` and require it to keep
`WEAVE_EVENT=1` and the quoted absolute path; reverse an unexpected local setup
with `weave setup --off`.

### Driver contract

Upstream setup records `weave-driver %O %A %B %L %P` and Git runs it once per
selected path. Exit `0` means Weave wrote a clean result to `%A`; exit `1`
means Weave wrote a partially merged result with conflict markers to `%A` and
Git leaves the path unmerged; exit `2` is an invocation, input, or output
failure and is not a semantic conflict. Weave 0.5.x and later emit two stable
stderr prefixes, `weave-warning:` and `weave-event:`, and a conflicted file
gains a `refused_by:` marker comment plus a `weave explain` hint that, since
0.6.0, rides on the first closing marker line. A file settled by a
deterministic rule reports `weave: <path> settled by rule: ...`. The 0.3.x
`WEAVE_TIMEOUT` watchdog no longer exists, and lifetime statistics need
`WEAVE_STATS=1`; the skill must not present either as current default behaviour.

### `weave check` scope

Working-tree `weave check` finds a three-way scope during a merge, rebase,
cherry-pick, or revert stop, or when `HEAD` is a merge commit (0.5.1 covered
only merges). A completed rebase, or a `--exec` step, has no scope and makes it
print `NOTHING WAS CHECKED` and exit `0`; exit `2` means it could not verify.
Git can leave a stale `REBASE_HEAD` after a conflicted rebase completes, which
makes it print `NOTHING WAS VERIFIED` over zero files, also with exit `0`. The
skill wraps the command so that sentence becomes a stop rather than a pass, and
the tests exercise the wrapper against a stubbed transcript because CI has no
Weave.

### Validation is mandatory, not optional

A clean exit is not proof of a correct result: Weave can exit `0` having
produced structurally broken output (see
[behaviour.md](../skills/weave-git-merge/references/behaviour.md)). A cheap
structural gate — a parser or compiler for the affected language — must run
before `git add` or `git rebase --continue`. Multi-commit rebases need a
`git rebase --exec` guard as well, because an early silently corrupted replay
can become an input to a later one before any end-of-rebase test runs.

### Recovery completeness

Destructive Git recovery — a `reset`, `clean`, or abort-and-retry sequence —
requires complete evidence for staged, unstaged, and intended untracked work
before it runs. Generate native recovery diffs with
`--no-ext-diff --no-textconv --binary` and keep an explicit untracked-file
manifest; a patch that applies does not by itself prove it captured untracked
files.

### Driver observability

Driver stderr must be preserved and read, including summary lines such as
`weave: N entities auto-resolved (... confidence)`. Set command-scoped
`WEAVE_EVENT=1` to obtain `weave-event:` JSON lines on stderr, and keep those
lines with the operation receipt. Capture must fail closed — a broken pipe or
missing redirect must be treated as lost evidence, not silently discarded.

### Semantic post-operation audit

Run this audit independently of the driver's exit code and every structural
gate, because a clean exit and a passing test suite are not sufficient evidence
on their own:

- every path changed by `TARGET` but untouched by the branch must be
  byte-identical to `TARGET` at the final `HEAD`;
- every deletion against `TARGET` in a branch-touched path must be explained
  by the branch's own intent or a named, reviewed resolution decision;
- newly repeated multi-line blocks must be inspected.

The known Rust cfg-gated sibling test-body replacement (see
[behaviour.md](../skills/weave-git-merge/references/behaviour.md)) parsed,
compiled, and passed the test suite. That incident is exactly why this audit
cannot be waived on a green suite.

### Version recording and `weave check`

Record `weave --version` and `weave-driver --version`; an unexpected mismatch
between them is an andon trigger. Run `weave check` — after feature-probing it
with `weave check --help` — or the MCP `weave_check` tool when supported, while
the independent semantic audit above remains authoritative.

### Bypass recovery

`git -c core.attributesFile=/dev/null` bypasses only the global-scope rule.
Tracked and clone-local rules still apply and need a later, path-specific
`path/to/file.ext !merge` line added to `.git/info/attributes` instead. See the
scope matrix in [SKILL.md](../skills/weave-git-merge/SKILL.md) for the full set
of bypass and verification commands per scope.

### Andon triggers

See the skill's
["Andon triggers"](../skills/weave-git-merge/SKILL.md#andon-triggers) section
for the authoritative, current trigger list rather than duplicating it here.

### Why this matters here

Three test modules and one support module hold this boundary in place, and all
must stay in step with the skill:

- `tests/test_weave_git_merge_skill.py` asserts the documented wording, so a
  command or heading cannot be reworded out of the skill unnoticed.
- `tests/test_weave_git_merge_procedures.py` executes the procedures against
  real repositories, standing a cmd-mox double named `stub-merge-driver` in for
  the driver, wired in by the shim's absolute path under
  `EnvironmentManager.shim_dir` so resolution never consults `PATH`. It covers
  a driver exiting `0` over unparsable output, the three index stages of an
  unmerged path, the `git rebase --exec` guard stopping a multi-commit rebase,
  and every bypass in the scope matrix across rebase, merge, and cherry-pick.
  It also covers the hardened unattended workflow: the ambient-bypass default
  and `zdiff3` conflict style, tracked opt-in surviving that bypass, candidate
  and merge-base evidence recorded across a replay, the target-preservation
  semantic audit, capture of driver stderr and `WEAVE_EVENT` output, resetting
  to the recorded head after a completed operation, and recovery evidence
  spanning staged, unstaged, and untracked work. The double stands in for any
  driver with a given exit status, so the suite needs no Weave installation and
  asserts nothing about Weave's own merge quality. Its spy call counts are what
  prove Git invoked the driver before a bypass and stopped invoking it after.
  It also covers a two-commit chained replay in which a clean-exit corrupt
  first replay is captured verbatim as the second replay's `%A` input.
- `tests/weave_git_merge_model.py`: a pure-Python model of the skill's
  stateful rules, using the `Operation`, `Scope`, `Bypass`, and `DriverExit`
  enums, that never calls Git. Attribute-scope fallback (`active_sources`,
  `effective_merge_attribute`, `global_attributes_path`, and the
  `DOCUMENTED_BYPASS` map) encodes that `core.attributesFile=/dev/null`
  disables only the global source, a later path-specific `!merge` line outranks
  every source, and an absent `core.attributesFile` still means a default
  global path applies. Stage validity (`ConflictCase`, `existing_stages`,
  `parseable_stages`, `trusted_stages`, `resolution_may_continue`) encodes that
  a stage must exist and parse to be trusted and that stage 2 is untrusted
  during a rebase with unverified earlier replays. Multi-commit replay
  transitions (`ReplayOutcome`, `ReplayState`, `fold_replays`,
  `sequence_is_safe`, `safe_prefix_length`) encode that commit N's `ours`
  derives from commit N-1's result and a clean-exit structurally invalid result
  is never accepted as a safe later `ours`. The model is a transcription of the
  skill wording, so a rule change in the skill must be mirrored in the model.
- `tests/test_weave_git_merge_properties.py`: Hypothesis properties over the
  model, covering both operation types, all three scopes, valid and invalid
  index-stage combinations, and replay sequences of two or more transitions,
  including an ordering property in which moving the single invalid replay
  moves the safe-prefix boundary. It is the search-based complement to the
  fixed-string contract tests and the real-Git procedure tests.

When extending the procedures module, note two traps at this boundary. A
cmd-mox shim reads standard input, so Git must be run with `stdin=DEVNULL` or
the shim and Git deadlock. Git also hands the driver repository-relative
temporary paths, while handlers run in the pytest process, so `%A` must be
resolved against the repository before writing.

## Squash-restack replay boundary

The `rebase` skill restacks a child branch after its parent PR has
squash-merged. The user-facing summary lives in the "Squash-restack boundaries"
section of the [users' guide](users-guide.md) and in `skills/rebase/SKILL.md`;
this section covers what maintainers must preserve when changing the planner or
its tests. See also [ADR 0005](adrs/adr-0005-squash-restack-replay-boundary.md)
for the decision record behind this boundary model.

### The boundary model

A squash merge collapses the parent PR's original commits into one landing
commit on the target. Restacking the child therefore depends on three distinct
identities, and conflating any two of them corrupts the replay:

- the original parent PR head — the last commit the child actually forked
  from, or later inherited via a rebase onto the parent;
- the parent's squash landing commit (`merge_commit_sha`) — a new commit on
  the target that proves the parent PR integrated, but never existed in the
  child's own history;
- the last inherited commit to exclude, `OLD_BASE` — the exclusive replay
  boundary. It is the parent head when that head is still an ancestor of the
  child, not the first commit the child authored.

None of the tempting shortcuts is sound as a boundary:

- a target merge-base is only a topology fact about the current graph. If the
  parent advanced or was rewritten after the child forked, the ordinary
  merge-base can silently return an earlier, wrong commit, or several
  candidates with no way to choose between them;
- the squash SHA never appears in the child's own history, so it cannot bound
  the child's own commit series; it is useful only as evidence that the
  parent's work landed on the target;
- the apparent first child commit depends on how many commits the parent
  contributed before the child branched, which is not recoverable from the
  child branch in isolation. Guessing it either drops genuine child commits or
  replays inherited parent work as if it were the child's own.

### `plan_restack.py`

`skills/rebase/scripts/plan_restack.py` carries PEP 723 inline script metadata
declaring `requires-python = ">=3.13"` and `dependencies = ["cyclopts>=4,<5"]`,
so it runs directly under `uv run` without a separate project environment:

```bash
uv run "$SKILL_DIR/scripts/plan_restack.py" . \
  --branch "$BRANCH" --target-ref "$TARGET_REF" \
  --parent-repository "$PARENT_REPOSITORY" --parent-pr "$PARENT_PR"
```

The planner requires the `gh` CLI on `PATH` and network access to the
github.com REST API and Git fetch endpoints; it does not accept a bundled
GitHub client library as a substitute, and it fetches only from
`https://github.com/<parent-repository>.git`, never another host.

### Module layers

`plan_restack.py` is explicitly layered, with banner comments marking each
layer in the source. The layers do not mix:

- **Domain** — typed values and pure policy. The typed values are
  `CommitId` (a `typing.NewType` over `str`), `ParentPullRequest` (whose
  `__str__` renders the `owner/name#number` form used in plans and receipts,
  and whose `matches_receipt_identity()` compares a recorded `stackParent`
  value case-insensitively), `ParentEvidence`, `Evidence`, `ReceiptFacts`,
  `BoundaryFacts`, `Boundary`, `RangeFacts`, `Identities`, `ErrorContext`, and
  the frozen `ReplayPlan` dataclass (`status`, `operation`, `branch`, `parent`,
  `old_head`, `target`, `boundary`, `parent_evidence`, `commits`, `review`).
  `ReplayPlan` deliberately carries no Git command: rendering one is an adapter
  concern, so replay policy never depends on Git's command-line surface. The
  pure policy functions are `check_identities()`, `select_boundary()`,
  `check_receipt_ref()`, `check_range()`, `check_unmoved()`, `review_notes()`,
  and `plan_replay()`, which builds a `ReplayPlan` from accepted domain values.
  None of these take a `Path`, run a subprocess, parse GitHub CLI JSON, or use
  Cyclopts, so the whole policy is testable without a repository.
- **Adapters** — `Runner`, a `typing.Protocol` that runs one program in one
  repository and returns its standard output; `Subprocess`, the real process
  adapter; `GitGraph`, which turns Git queries into typed graph facts
  (`boundary_facts()`, `range_facts()`, `identities()`, `fetch_parent_head()`,
  and related helpers); `GitHubCli`, which runs and validates `gh api`,
  returning the reported head and landing commit IDs; and two rendering
  functions that sit outside the domain layer on purpose: `rebase_argv(plan)`,
  which renders the proposed Git replay argv from the module's `REBASE_PREFIX`
  constant (now referenced only from this adapter layer), returning `None` when
  the plan proposes no replay; and `render_document(plan)`, the serialization
  boundary that produces the JSON dict the CLI prints, attaching
  `rebase_argv(plan)` under the `rebase_argv` key.
- **Command layer** — `discover()`, the only operation that runs `gh`,
  fetches, or writes a ref.
- **Read path** — `build_plan()`, which consumes an `Evidence` snapshot and
  never invokes discovery, makes no network access, writes no ref, and mints no
  identifier. It composes the domain and adapter layers by calling
  `plan_replay()` to build a `ReplayPlan`, then `render_document()` to produce
  the returned JSON dict.

The CLI sits above all four: `main()` owns the operation identifier, calls
`discover()` first and `build_plan()` second, and wraps both in an
`operation_span()`.

### Query/command split

`discover()` is the only command-layer operation in the module: it is the sole
function that runs `gh`, performs the private evidence fetch, or otherwise
touches the network or a mutable ref. It fetches the parent PR's actual head
(never the synthetic `refs/pull/N/merge` ref) into a fresh private
`refs/agent-rebase/<uuid>/parent-head` ref and returns the result as an
immutable `Evidence` snapshot: `operation`, `parent` (a `ParentPullRequest`),
`old_head` and `target` (the frozen `CommitId` tips), and `parent_evidence` (a
`ParentEvidence` carrying the fetched head, the validated landing commit, and
the retained evidence ref). The raw `gh` metadata dict is not carried on
`Evidence`; that representation stays inside `GitHubCli`.

`build_plan()` consumes that snapshot and performs only local Git graph
queries: ancestry checks, `rev-list`, and receipt lookups. It never runs `gh`,
never fetches, and never rebases, pushes, prunes, or moves a branch or tracking
ref. This split is a non-mutation contract, not merely a code organization
preference: `build_plan()` must remain safe to call, re-call, or reason about
without any side effect beyond reading the local repository, so that replay
policy stays reviewable apart from the adapters that gather evidence.

`discover_and_plan()` is the explicit composition of the two: it calls
`discover()` and passes the resulting `Evidence` straight into `build_plan()`.
It exists so that nothing query-shaped performs hidden discovery — a caller who
already holds an `Evidence` snapshot calls `build_plan()` directly, and a
caller who needs both steps calls `discover_and_plan()` and cannot mistake the
result for a side-effect-free query. `main()` calls `discover()` and
`build_plan()` directly rather than `discover_and_plan()`, so it can wrap both
in one `operation_span()` and own the operation identifier passed to
`discover()`.

### Process adapter injection

Every process interaction — `git`, `gh`, and the evidence fetch — goes through
an injected `Runner`, a `typing.Protocol` that runs one program in one
repository and returns its standard output. `Subprocess` is the real adapter: a
frozen dataclass bound to a single repository path, with no shell parsing and a
timeout on every call set by the module constant `PROCESS_TIMEOUT_SECONDS` (60
seconds).

A non-zero exit raises
`PlanError(f"{program} exited {code}",
CATEGORY_PROCESS, detail=<stderr or stdout>)`;
a timeout raises `f"{program} timed out after {PROCESS_TIMEOUT_SECONDS}s"`; a
start failure raises `f"Cannot start {program}"`. All three carry the
underlying exception or captured output on `PlanError.detail`, never in the
bounded `reason`; see "Refusal conditions and exit contract" below for why that
separation matters.

`discover()` and `build_plan()` both take an optional `run: Runner | None`
parameter that defaults to `Subprocess(request.repository)`, so a caller can
substitute a test double without patching module globals. `discover()` also
takes injectable `new_operation_id` and `new_evidence_ref` callables, so tests
can assert against deterministic identifiers instead of random UUIDs.

### Clock injection

A `Clock` type alias (`Callable[[], float]`) is threaded as a keyword-only
`clock` parameter through `phase()`, `operation_span()`, `discover()`,
`build_plan()`, and `discover_and_plan()`, defaulting to `time.monotonic` at
every layer. `main()` is the composition root: it binds the real `Subprocess`,
the real clock, and calls `_new_operation_id()` there and nowhere below, so
every layer beneath stays substitutable. Tests inject a fake clock to assert
deterministic `elapsed_ms` values instead of timing real process calls.

### Active-operation probe injection

`GitGraph.exists` is an injectable `Callable[[Path], bool]` filesystem probe,
defaulting to a module-level `_path_exists()` that calls `Path.exists()`.
`_refuse_active_operation()` calls it indirectly through
`GitGraph.path_exists(name, repository)`, which resolves the Git-directory path
via `git_path()` and then converts any `OSError` the probe raises into
`PlanError(f"Cannot determine whether {name} exists: {exc}", CATEGORY_PROCESS)`
rather than treating a probe failure as "marker absent" — doing so would let
discovery proceed over an in-flight Git operation.

### Preflight checks

`preflight()` orchestrates two narrower checks and returns the child branch tip
and target ref tip as frozen identities:

- `check_identities()` rejects a malformed parent repository, a
  non-positive parent PR number, or a branch name that is empty or
  option-shaped, and `preflight()` then runs `git check-ref-format` against the
  branch.
- `_refuse_active_operation()` rejects a shallow clone, an in-flight Git
  operation (`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`,
  `REVERT_HEAD`, or `sequencer`), or a worktree carrying staged, unstaged, or
  untracked work.

### Boundary provenance

`select_boundary()` accepts exactly two forms of evidence for `OLD_BASE`,
recorded on the returned `Boundary`:

- `parent-pr-head` — the fetched parent head is itself an ancestor of the
  child branch, so it is directly usable as the boundary;
- `maintained-receipt:<ref>` — a `refs/stack-bases/<branch>` receipt whose
  paired `branch.<branch>.stackParent` config value names the same parent
  repository and PR, used when the parent head is no longer inherited.

`Boundary.corroborated` records whether preserved parent history proves that no
inherited commit follows `old_base`. Only an inherited parent head can prove
this from Git ancestry alone; a maintained receipt on a non-inherited parent
history is an unverified claim, because nothing in the local graph shows that
no later inherited commit exists beyond the receipted boundary. The plan
carries this as the `boundary_corroborated` key. When it is `false`,
`review_notes()` prepends an explicit warning that the receipt is
uncorroborated and must be proven from preserved parent history or reflog
before replay. A `false` value therefore keeps the plan review-required; it
never becomes silent authorization to replay a receipt the graph cannot verify.

### Refusal conditions and exit contract

Every unrecoverable evidence gap raises `PlanError`, which carries a bounded
`category` drawn from the module's `CATEGORY_*` constants (`identity`,
`repository-state`, `metadata`, `recovery`, `boundary`, `range`, `race`,
`process`, `unclassified`).
`PlanError.__init__(reason, category=…, *, detail=None)` separates a bounded
`reason` from unbounded `detail`: `reason` must never embed subprocess output,
credentials, or repository contents, while `detail` carries that unbounded
text, such as a failing process's captured standard error. `str(exc)` is
`reason` alone, or `"{reason}: {detail}"` when `detail` is present, so an
operator reading a traceback still sees the full diagnostic. `PlanError` also
carries a `context: ErrorContext | None` attribute, stamped by the innermost
enclosing `phase()` that the error passed through. `ErrorContext` is a frozen
dataclass of `operation` and `phase`; it is how `main()` learns the failing
phase without ever parsing the message text.

`main()` catches `PlanError` and writes a bounded, six-field blocked record to
stderr via `blocked_record()`, then exits with status 2:

- `status` — always the literal `"blocked"`;
- `operation` — the run's correlation identifier, taken from the error's
  `context` when present;
- `phase` — the `PHASE_*` name the error was stamped with;
- `outcome` — always the literal `"blocked"`;
- `category` — the error's `CATEGORY_*` value;
- `reason` — `exc.reason`, the bounded message, reported verbatim. This is
  never `str(exc)` and never `exc.detail`.

The record never carries command output, credentials, or repository contents,
and stdout stays empty on a blocked run. A successful run prints the indented
JSON plan on stdout, with a `status` of `review-required` or
`no-op-decision-required`; neither status is an authorization to replay.

`trace()` writes bounded, structured JSON diagnostics to stderr, one line per
event, each keyed by an `operation` identifier generated once per run. That same
`operation` identifier is carried in the plan's own `operation` field, so a
reviewer can correlate the diagnostics for one run with its resulting plan.
Diagnostics never carry repository contents, only identities the plan already
reports, and stdout stays reserved for the plan JSON alone.

Diagnostics form one `operation_span()` per run, emitting an
`operation-started` and a terminal `operation-finished` record, with child
`phase()` records nested inside it emitting `phase-started` and
`phase-finished`. The bounded phase names are the `PHASE_*` constants:
`operation`, `preflight`, `parent-metadata`, `landing-validation`,
`parent-head-fetch`, `boundary-selection`, and `graph-planning`. The previously
separate `range-validation` and `identity-recheck` phases are now one
`graph-planning` phase in `build_plan()`, which computes the range and rechecks
that the branch and target have not moved in the same phase.

Every terminal record — `phase-finished` and `operation-finished` — carries
`phase`, `outcome` (`ok` or `blocked`), and `elapsed_ms`; a failing record
additionally carries `error_category` taken from the raised `PlanError`. A
reviewer can therefore aggregate phase and operation outcomes and timings
without parsing human-readable reasons.

### Test strategy

`tests/test_rebase_plan.py` and `tests/test_rebase_replay.py` exercise the real
planner against real Git repositories built by `tests/rebase_test_support.py`,
using real Git transport throughout. Only `gh` is mocked, through
[`leynos/cmd-mox`](https://github.com/leynos/cmd-mox).
`tests/test_rebase_plan.py` also pins the `PlanError.reason`/`detail` split: a
blocked record excludes subprocess output entirely, while `str(exc)` still
retains it for an operator reading a traceback, and phase durations come from
an injected `clock` rather than real elapsed time.

Each test builds an `M-A-B-C-D` graph plus a squash-merged target in an
isolated working repository and a bare stand-in remote. A repository-local
`url.<file-uri>.insteadOf` rule rewrites the explicit
`https://github.com/<parent-repository>.git` fetch URL to that bare repository,
which exposes the parent head at `refs/pull/<PR>/head`.
`GIT_ALLOW_PROTOCOL=file` is set for every test so that Git can only use the
file transport, preventing accidental live network traffic even if the rewrite
rule were ever missing or wrong.

Fixtures under `tests/fixtures/rebase-gh/` were recorded from a real
`gh 2.100.0` run against `leynos/agent-helper-scripts#50` and a real 404 for a
missing PR. `tests/fixtures/rebase-gh/manifest.json` records the exact argv,
exit code, capture timestamp, and CLI version for each recorded command. Tests
assert the mocked `gh` invocation's argv against this manifest rather than
against the module's own constants, so a change that silently altered the real
query would be caught even if the same mistake were also made in
`PARENT_QUERY`. Tests never refresh these fixtures and never call the real `gh`
or GitHub; see `tests/fixtures/rebase-gh/README.md` for the manual refresh
procedure maintainers must follow instead.

`tests/test_rebase_plan_properties.py` covers the range invariants across
generated histories with Hypothesis. Because `build_plan()` needs no process or
network access, these properties drive it directly with a hand-built `Evidence`
snapshot and no `gh` double at all: for any bounded linear graph with an
inherited parent head, the derived range must be exactly the child commits in
order and must exclude every inherited parent commit and the landing commit.
Keep that separation intact — a property test that needed a `gh` double would
be a sign that discovery had leaked back into plan construction.

`tests/test_rebase_plan_domain.py` exercises the whole boundary and range
policy as a domain: it builds no Git repository, runs no `gh`, and stands up no
process double at all. It drives `check_identities()`, `select_boundary()`,
`check_receipt_ref()`, `check_range()`, `check_unmoved()`, and `plan_replay()`
directly against hand-built typed facts (`BoundaryFacts`, `ReceiptFacts`,
`RangeFacts`, `Identities`). It also asserts that `ReplayPlan` carries no Git
command at all — no field name containing `argv` or `command` — and that
`rebase_argv()` renders the documented replay command from a `ReplayPlan`, or
`None` for an empty range. This module is the practical proof that the domain
layer is pure: a test in it that needed a process double would mean discovery
had leaked back into the domain. Parametrized guards enforce that structurally:
every documented domain symbol is parsed and asserted to reference no adapter
concern, so a future `Path`, subprocess, or `REBASE_PREFIX` reference fails a
test rather than merely contradicting this paragraph.

### Running these tests locally

```bash
uv run --group dev python -m pytest \
  tests/test_rebase_plan.py tests/test_rebase_replay.py \
  tests/test_rebase_plan_properties.py tests/test_rebase_plan_domain.py -v
```

## Workflow pins and Dependabot

Dependabot owns the upgrade of GitHub Actions and reusable workflows, including
calls into `leynos/shared-actions`. Contract tests that assert a caller's exact
commit SHA create a lockstep dependency: every time Dependabot opens a bump PR,
the test fails until a human edits the pinned constant to match. That defeats
the purpose of automated dependency updates and turns a routine bump into a
manual chore.

Contract tests may still verify the *shape* of a reusable-workflow caller. They
must not verify the specific SHA value.

- Do assert the workflow references the correct reusable workflow path.
- Do assert the ref is pinned to a full 40-character commit SHA, not a
  mutable branch such as `main` or `rolling`.
- Do assert the expected `on:` triggers, least-privilege `permissions:`, and
  the inputs the caller relies on.
- Do not hard-code the current SHA value as an expected string. Match it with
  a pattern instead.
- Do not fail a test purely because Dependabot bumped the pinned SHA.

```python
import re

SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def test_uses_pinned_full_sha(caller_step):
    ref = caller_step["uses"].split("@")[-1]
    assert SHA_RE.match(ref), f"expected a 40-hex commit SHA, got {ref!r}"
```

If a workflow's behaviour genuinely depends on a feature only present from a
particular commit onwards, express that as a comment or a changelog note, not
as a test assertion on the SHA string.

## Mutation-testing workflow contract tests

This repository runs scheduled, informational mutation testing through a thin
caller workflow,
[`.github/workflows/mutation-testing.yml`](../.github/workflows/mutation-testing.yml),
which delegates to the shared reusable workflow
`leynos/shared-actions/.github/workflows/mutation-mutmut.yml`. The heavy
lifting — running `mutmut` and summarizing survivors — lives in
`shared-actions`; this repository carries only declarative configuration. The
run is **informational only**: it never gates a pull request. Survivors are
reported through the job summary and downloadable artefacts so they can be
triaged into tests, not enforced as a blocking check. The mutation targets and
test selection themselves are configured in `[tool.mutmut]` in `pyproject.toml`
(`source_paths`, `do_not_mutate`, `pytest_add_cli_args_test_selection`).

The workflow runs in two modes. A **daily schedule** fires a change-scoped run
that mutates only the source files touched within the detection window, so
quiet days are cheap no-ops. A **manual dispatch** (the Actions "Run workflow"
control) mutates the whole package; select a branch in that control to exercise
a feature branch.

The caller passes two configuration inputs:

- `paths` — set to `hooks/`, the change-detection glob bounding scheduled runs
  to the repository's only importable product code (the Stop-hook script and
  its co-located tests).
- `module-prefix-strip` — set to `""` because the flat `hooks/` layout means
  changed-file paths already map to module globs unaltered, with no package
  prefix to strip.

The repository does not set `exclude-globs` or `extra-args`; both default in
the shared workflow.

The `uses:` reference pins the shared workflow to a full 40-character commit
SHA rather than a branch or tag, so a force-push upstream cannot silently
change what runs here. The contract test asserts only that the pin is a full
commit SHA, not a particular value, so Dependabot bumps it automatically
without any accompanying test edit.

Because the caller is configuration rather than code,
`tests/test_workflow_contract.py` pins the shape it must uphold, failing the
pull request when the caller drifts — repointing the pin at a branch, widening
the token scope, or dropping a configuration input — rather than letting the
breakage surface only in a scheduled run. The test module self-skips when the
workflow file is absent
(`pytestmark = pytest.mark.skipif(not WORKFLOW_PATH.exists(), ...)`) because
`mutmut` copies sources into a `mutants/` sandbox that omits `.github/`, and
the contract test would otherwise fail there for the wrong reason. Run it
locally with
`uv run --group dev python -m pytest tests/test_workflow_contract.py -v`, or as
part of the full suite via `make test`. The test validates:

- the `uses:` reference targets `mutation-mutmut.yml` pinned to a full commit
  SHA;
- the `with:` block carries exactly `paths: hooks/` and
  `module-prefix-strip: ""`, nothing more and nothing less;
- job permissions are least-privilege (`contents: read`, `id-token: write`)
  and the workflow-level default token scope is empty;
- `concurrency` serializes runs per ref (`mutation-testing-${{ github.ref }}`)
  without cancelling one in progress; and
- the triggers keep the daily schedule (`50 12 * * *`) and a plain
  `workflow_dispatch` with no inputs.

## Ansible testing skill contract

The `ansible-testing` skill documents local-first Ansible testing of
collections, roles, and modules. The user-facing summary lives in the "Ansible
testing" section of [docs/users-guide.md](users-guide.md); the skill at
[skills/ansible-testing/SKILL.md](../skills/ansible-testing/SKILL.md) carries
the full Molecule and native worker mode rules.

The scheduling rules are restated in two places (the closing bullet of section
3f and the closing bullet of item 7 in section 3g) and must stay word for word
identical. `tests/test_ansible_testing_skill.py` pins them, failing on
restatement drift, a users' guide rule loss, or a missing native worker mode
constraint.

This repository does not depend on Molecule. Molecule and `ansible-test` are
what the skill documents for downstream Ansible projects that adopt it; the
skill's install recipe pins `"molecule>=26.3.0"` because native worker mode
(`--workers`) first shipped in that release.

The skill fixes these constraints:

- Native worker mode is upstream-experimental; CI or dedicated runners only.
- Native worker mode requires `shared_state: true` and must not be combined
  with `--destroy=never`.
- The fact cache is scoped per scenario through `${MOLECULE_SCENARIO_NAME}`.
- `molecule test --all` is the sequential fallback.

## Scripting standards

New and updated scripts that launch external processes must follow the
[scripting standards](../documentation-library/scripting-standards.md) and
[Cuprum v0.2.0-beta2 users' guide](https://github.com/leynos/cuprum/blob/v0.2.0-beta2/docs/users-guide.md).
Pin `cuprum==0.2.0b2` in the script's PEP 723 metadata or the project's
dependencies. Do not use plumbum or direct `subprocess` calls for command
execution.

`pyproject.toml`'s `dev` dependency group carries `cyclopts>=4.3,<5`, matching
the reference script's PEP 723 metadata. This keeps the published Cyclopts
examples executable against a release that supports the documented call-time
`result_action` argument. Check the floor with `make cyclopts-floor`, which
runs the Cyclopts contract tests against `cyclopts==4.3.0` and prints the
installed version; the CI workflow runs the same target as its own step, so the
floor result is recorded with each candidate. Override the floor with
`CYCLOPTS_FLOOR=<version>` when evaluating a different minimum.

## Tested-example contract

The style guide's "Tested correctness" bullet, in
[documentation-library/documentation-style-guide.md](../documentation-library/documentation-style-guide.md),
requires every executable fenced example in a published, user-facing document
to carry a `<!-- tested-example: <identifier> -->` marker on the line
immediately before its fence, so a shared loader can pull the example straight
out of the shipped Markdown and hand it to a test. An example that is published
without execution coverage instead carries
`<!-- illustrative-example: <identifier> | <reason> -->`, where the reason
states why it is not executed. Both marker types are validated. The marker must
be the line directly above the fence's opening line; a marker separated from
its fence by a blank line, or by any other content, does not count.

An opening fence may use a run of three or more backticks, and its closing
fence must use a run at least as long as its opener. This is what lets a
three-backtick example nest inside a four-backtick fence without the inner run
closing the outer block.

`tests/tested_example_test_support.py` is that loader. It exports:

- `load_tested_examples(path, *, include_illustrative=False)` — reads a
  Markdown file from disk, by path, and returns a `list[TestedExample]`, one
  entry per selected fence, in document order. Tested examples are returned by
  default; illustrative examples are added only when `include_illustrative` is
  true. Both marker types are validated either way.
- `TestedExample` — a frozen dataclass carrying `identifier`, `language`,
  `body`, the fence's 1-indexed opening `line`, and `reason` (`None` for a
  tested fence, and the stated reason for an illustrative one).
- `TestedExampleError` — a `ValueError` subclass raised on a contract
  violation, with a message naming the file and line.
- `NON_EXECUTABLE_LANGUAGES` — the frozen set of fence languages the
  contract does not cover; currently `{"mermaid"}`.

Every fence language counts as executable and requires a marker, including an
empty (missing) language tag. The loader fails closed on an unlabelled fence
rather than exempting it, because the style guide already requires every fence
to declare a language, so an unlabelled fence is far more likely to be an
overlooked code sample than a deliberate diagram; failing closed turns the
omission into a test failure naming the file and line, rather than letting an
example quietly fall outside the contract's coverage.

Mermaid fences are the sole exception, because the style guide explicitly
assigns them to a different gate: the diagram-rendering check run by
`make nixie`. A mermaid fence is accepted whether or not it carries a marker,
and is never returned by the loader.

The loader does not invent identifiers; it only validates and reports the ones
already written in the document. Callers are expected to name each marker after
the surrounding section or component — for example `daisyui-avatar-basic` or
`femtologging-handler-flush` — rather than a positional counter, so that
reordering a document does not renumber unrelated markers.

The loader rejects five failure modes, each raising `TestedExampleError` with a
message naming the offending line:

- an executable fence with no marker immediately above it;
- a `tested-example` marker whose identifier is empty;
- an `illustrative-example` marker whose identifier or reason is empty;
- an identifier reused within the same document, across either marker type;
  and
- a fence that is opened but never closed.

Four published documents currently sit under the contract:
`documentation-library/daisyui-v5-guide.md`,
`documentation-library/femtologging-users-guide.md`,
`documentation-library/scripting-standards.md`, and
`documentation-library/rust-doctest-dry-guide.md`.
`tests/test_tested_example_contract.py` loads all four from their shipped paths
and asserts each satisfies the contract in full — every executable fence
marked, every identifier unique within its document, and the expected fence
count and language set unchanged. It checks 93 examples in the daisyUI guide,
14 in the Femtologging guide, 22 in the scripting standards, and 7 Rust fences
in the Rust doctest guide, so a regression in any document's markers, or a bug
in the loader itself, fails a test rather than surfacing only when a downstream
example-execution test silently stops running.
`tests/test_tested_example_loader.py` exercises the failure modes above against
small inline documents, checking the specific diagnostic each raises, and
separately confirms that an unmarked or marked mermaid fence is accepted and
excluded from the results. Hypothesis properties also check that any
delimiter-free identifier and reason round-trip unchanged, and that a marker
whose identifier or reason is only whitespace is rejected.

Scripting tests associate each runtime-tested example with an
`@pytest.mark.executes_example(<identifier>)` marker, registered in
`pyproject.toml`. A parametrized test carries the marker on each parameter, so
a selected case declares only the example it runs. `conftest.py` records those
markers from the items pytest actually collected, and
`test_scripting_example_markers_match_execution_tests` compares that set with
the guide's tested identifiers, so a marker on an unused constant declares
nothing. That comparison runs only in a full run: a selective invocation (a
subset of files, a node ID, a keyword or marker expression, a deselection, or a
last-failed rerun, whose cache may deselect items) skips it rather than judging
an incomplete marker set, and a full run whose collection loses a scripting
runtime module reports that loss. The autouse `_marked_examples_must_execute`
fixture checks each marked test's per-test execution slice, so a stale marker
or an earlier test's execution cannot satisfy it. The `pytest_sessionfinish`
hook then compares every collected marked item with the items that completed,
catching a marked test that pytest skipped during setup even when an unmarked
test executed the same identifier or a sibling parameter for it ran;
collection-only runs are exempt. Both checks look at completed marked
executions, not declarations or unmarked imports.
`tests/test_executes_example_guard.py` uses `pytester` to prove the guard
errors the run for an unexecuted marker, a skipped marker, a skipped marker
with an unmarked execution, a skipped sibling case, and a marker satisfied only
by an earlier test; that an unused marked constant declares nothing; and that
selective, last-failed, and partial contract runs skip the comparison.

The Rust doctest guide adds a compiler-backed check.
`tests/test_rust_doctest_dry_guide_examples.py` takes the Section 4.2
`doctest-helpers-library` example, which is a complete `src/lib.rs` for a crate
named `mycrate`, writes it verbatim into a scratch crate, and runs
`cargo test --doc --offline` under editions 2021 and 2024. This proves that the
published `#[doc(hidden)] pub` helper is reachable from the external doctest
crate in both editions. The same test derives a negative control by replacing
the helper module's `#[doc(hidden)]` attribute with `#[cfg(doctest)]`, then
asserts that edition 2021 fails with an unresolved import naming
`doctest_helpers`, which pins the guide's explanation that the linked library
does not contain a `cfg(doctest)` module.

The test needs Cargo on `PATH`. Locally it skips with an explicit reason when
Cargo is absent, so a machine without Rust can still run the rest of the suite;
CI provisions a stable toolchain and the test fails there if Cargo is missing.
Edition 2024 requires Rust 1.85 or later, so the workflow installs stable Rust
with that floor in mind. Execution or shape checks for the guide's other six
Rust fences remain with issue #141. Run the focused check with
`make test TEST_TARGETS=tests/test_rust_doctest_dry_guide_examples.py`.

### Scripting standards example harness

`tests/scripting_standards_example_support.py` executes the marked Python
fences in `documentation-library/scripting-standards.md`. It builds on
[the shared loader](../tests/tested_example_test_support.py) and exports:

- `example_source(identifier)` — returns the shipped source for one marked
  fence.
- `execute_source(...)` — writes extracted source to a temporary module and
  loads it through `importlib`, so examples run from a file-backed module
  rather than a direct `exec`.
- `load_example(identifier, ...)` — loads one marked Python fence without
  recording an execution; use it when the fence defines a callable that the
  test invokes afterwards.
- `ExampleExecutionLog` — owns the append-only execution log, the collected
  marker, module, and marked-item names, and the items that completed. It
  exposes `execute` for a fence whose module body is the behaviour, `invoke`
  for a callable, and `record`, `mark`, `executed_since`, `replace_collection`,
  `complete_item`, `missing_marked_items`, and a `snapshot`/`restore` pair for
  nested sessions.
- `execution_log` — the pytest fixture in `tests/conftest.py` that returns the
  session's log; `pytest_configure` creates it, so no module-level singleton
  exists.

`execution_log.execute` names the temporary module after the example
identifier, so a traceback points at that fence; `execute_source` defaults to
`example.py` for callers that pass their own module, such as the
`scripts.package` registration in the Cyclopts tests. The caller's `__file__`,
`__name__` and extra globals are preserved. Only the log records:
`execution_log.execute` records after the module body runs, and
`execution_log.invoke` records after the callable returns, so removing the
invocation removes the record. The autouse `_marked_examples_must_execute`
fixture in `tests/conftest.py` compares the per-test slice of the log with the
item's `executes_example` markers. `tests/test_scripting_standards_examples.py`
and `tests/test_scripting_standards_cyclopts_examples.py` use these helpers;
the latter covers the Cyclopts JSON contract and the documented environment
test.

### Executing the Femtologging example

The marker contract alone cannot tell a working example from one that calls an
API the library does not offer. `tests/test_femtologging_documented_example.py`
therefore loads the `femtologging-callback-enrichment-accepted` fence from the
shipped guide, executes it exactly as published, and asserts that the
configured callback filter stamps the delivered record with the documented
fields. An edit that reverts the example to an unsupported call fails that test
rather than reaching a reader.

The example needs the real library, which is not published on PyPI, so
`pyproject.toml` carries a dev dependency on `leynos/femtologging` at a pinned
commit. `uv.lock` records the exact revision, and refreshing it is a deliberate
change rather than an incidental one: the pin decides which builder API the
guide is proved against, so moving it belongs in a reviewed commit of its own.
To move it, edit `tool.uv.sources.femtologging.rev` to the target commit, run
`uv lock --upgrade-package femtologging`, and then run
`make test TEST_TARGETS=tests/test_femtologging_documented_example.py` so the
guide is re-proved against the new builder API. Running the focused test through
`make` keeps the linker fallback described below; a bare `uv run` would bypass
it and could fail to build the new revision.

The dependency build is native. On Linux, the femtologging checkout's
`.cargo/config.toml` selects the mold linker, so a host without mold cannot
link it. Cargo takes an assigned `RUSTFLAGS` instead of that `rustflags` table,
so every Makefile command that resolves the dev environment — `test`,
`test-entrypoints`, `skill-frontmatter-lint`, and `skill-manifest-validate` —
carries an empty `RUSTFLAGS=` prefix when mold is absent, which keeps the
platform linker. Interrogate and the typos builder run from isolated `uv tool`
environments and never build the dependency. A developer who exports
`RUSTFLAGS`, or who installs mold, keeps their own setting and gets the faster
link. The GitHub workflow assigns the empty value for the same reason: its
runner has no mold. An empty `RUSTFLAGS` is treated exactly like an unset one,
so the workflow's value and a bare local run resolve to the same command.

Both probes are overridable, which is how the fallback is tested without
manipulating `PATH`: `UNAME_S ?= $(shell uname -s)` and
`MOLD ?= $(shell command -v mold)` can be pinned per invocation, so
`tests/test_makefile_checks.py` exercises the whole matrix — Linux with or
without mold, a caller-assigned `RUSTFLAGS`, an empty one, and a non-Linux host
— through `make --dry-run`.

### Rust API doc example contract

The style guide's "API doc comments (Rust)" section ships an example that a
reader copies into a real crate.
`tests/test_documentation_style_guide_rust_doctest.py` selects that section by
heading and checks the static shape that makes the example resolvable: one outer
`rust,no_run` fence for the fragment, one inner `rust` doctest with no
`no_run`, a hidden `# use mycrate::add;` before the assertion, the
`# Parameters`, `# Returns`, and `# Examples` order, and `#[inline]` after the
doc comment.

A separate `slow` test writes the outer fence body into a dependency-free
`mycrate` package and runs `cargo test --doc --offline`, so the guide's own
example is compiled and executed as rustdoc sees it. Cargo must therefore be on
`PATH` with a stable Rust toolchain. Locally, the test skips when `cargo` is
absent; in CI, where `CI` is set, it fails with a prerequisite message so the
required gate cannot silently lose the coverage. The workflow installs a stable
toolchain before `make ci` for this reason.

The style guide is now covered by the document-wide tested-example marker
contract described above: `tests/test_tested_example_contract.py` loads its
seven marked fences. The focused section contract remains because it checks the
Rust example's resolvable shape rather than only its marker.

## ADR serial namespace sweep

`adr-serial-sweep` reports the ADR serial namespace visible from the local
branches, remote-tracking refs, and detached `HEAD` of a checkout. It does not
scan every fetched ref: a branch whose refspec destination is outside
`refs/heads` and `refs/remotes` is omitted. It is delivered by these files:

- `adr-serial-sweep` is the launcher symlinked into
  `${HOME}/.local/bin/adr-serial-sweep`.
- `scripts/adr_serial_sweep_cli.py` is the Cyclopts front end with the PEP 723
  runtime metadata.
- `scripts/adr_serial_sweep_model.py` holds the path parser, report
  vocabulary, and `GitReader` protocol.
- `scripts/adr_serial_sweep_git.py` implements the cuprum Git adapter.
- `scripts/adr_serial_sweep_order.py` collects evidence and applies the
  tie-break.
- `scripts/adr_serial_sweep_parse.py` holds the pure Git-output parsers and
  the partial-clone policy.
- `scripts/adr_serial_sweep.py` orchestrates the scan.
- `scripts/adr_serial_sweep_report.py` renders the deterministic report.

`bootstrap-common` owns `HELPER_TOOLS_SPARSE_PATHS` and adds the launcher, all
seven modules, and the `bootstrap-adapters` shell file it sources to it.
`install-skills` and `install-hooks` source `bootstrap-common`, which itself
sources `bootstrap-adapters`, and merge the shared selection with their own
paths through `apply_helper_sparse_paths_with_extra`, which applies the same
Git-version and cone-mode handling as the bootstrap, so neither removes the
sweep modules. `get-python-tooling` calls
`install_helper_symlink adr-serial-sweep`. When `HELPER_TOOLS_REPO_DIR` is
unset, the symlink keeps the installed command bound to the checkout the
bootstrap used, because the launcher resolves its own real path. A later shell
therefore does not need `HELPER_TOOLS_REPO_DIR`, and setting the variable
overrides that binding. The CLI runs with `uv run --script`, so a consumer
repository never needs a copy of the implementation.

The modules follow the scripting standards: Python 3.14, Cyclopts parameters,
cuprum for every Git process, and `pathlib` for filesystem paths. `sweep()`
depends only on the `GitReader` protocol. The adapter separates three
responsibilities: `GitCommandRunner` owns the cuprum invocation, timeout, and
failure translation; `adr_serial_sweep_parse.py` holds the pure output parsers
and the partial-clone policy; and `CuprumGitReader` composes them into the port.
`open_git_reader` is the explicit factory that resolves the repository and
applies the partial-clone guard, so construction itself performs no I/O. The
reader runs read-only Git commands (`for-each-ref`, `symbolic-ref`, `rev-parse`,
`ls-tree`, `log --full-history`, `show`, and `merge-base`). Each command runs
with a replacement environment that removes inherited repository selectors such
as `GIT_DIR` and `GIT_WORK_TREE`, strips `GIT_EXEC_PATH`, ambient
`GIT_CONFIG_*` injection, and inherited pathspec modes, and sets
`GIT_OPTIONAL_LOCKS=0` and `GIT_NO_LAZY_FETCH=1`. A partial clone is refused
when the installed Git is older than 2.45 and ignores `GIT_NO_LAZY_FETCH`; a
full clone works with older Git, so neither case writes objects into the
checkout.

The exit statuses are `0` for a clean visible scan, `1` for a collision, and
`2` for an incomplete scan. Evidence failures are recorded in the report and
force status `2`, so a clean result is never reported after a Git command
fails. A shallow clone still inventories committed trees and reports any
introduction commit it can see, but the tie-break is reported as unresolved
rather than guessed because the history is incomplete.

The tests are:

- `tests/test_adr_serial_sweep.py` exercises parsing, numeric ordering, and the
  tie-break with an in-memory `GitReader`.
- `tests/test_adr_serial_sweep_parse.py` covers the pure parsers, version
  policy, and promisor detection without a repository.
- `tests/test_adr_serial_sweep_cli.py` injects a fake reader and pins the
  documented `0`/`1`/`2` status mapping.
- `tests/test_adr_serial_sweep_properties.py` states the tie-break, serial
  ordering, and collision-grouping invariants with Hypothesis.
- `tests/test_adr_serial_sweep_report.py` pins the report variants with syrupy
  snapshots.
- `tests/test_adr_serial_sweep_git.py` builds isolated temporary repositories
  and local bare remotes for the inventory and collision cases.
- `tests/test_adr_serial_sweep_delivery.py` covers refresh, read-only
  operation, failure statuses, shallow and blobless history, inherited
  repository selectors, offline reuse, and launcher delivery.
- `tests/test_adr_serial_sweep_example.py` executes the marked `sh` examples
  from the shipped style guide and the migration guide, and proves a failed
  refresh stops the sweep. `tests/tested_example_test_support.py` provides the
  focused `load_marked_example` loader for a document not yet under the
  whole-document marker contract.
- `tests/test_bootstrap_common.py` covers the shared bootstrap primitives,
  including the sparse-checkout path list.
- `tests/test_bootstrap_adr_sequence.py` covers the managed launcher
  installation, the restore after the installer helpers, the missing-CLI
  diagnostic, the relative-path symlink under `CDPATH=.`, the environment
  warm-up, and the integrated `get-python-tooling` → `install-skills` →
  `install-hooks` sequence with real Git for cone and non-cone selection.

Do not add mandatory CI enforcement for the sweep. An ordinary CI checkout
cannot establish estate-wide visibility of open branches and forks.

## Validation expectations

When changing bootstrap behaviour in this repository, replay the usual
validation sequence:

- `make check-fmt`
- `make lint`
- `make typecheck`
- `make model-check`, after `make fizzbee` has fetched the pinned checker
- `make vidai-mock-check`, after `make vidaimock` has fetched the pinned
  VidaiMock release
- `make test`
- `make markdownlint`
- `make nixie` when a Mermaid diagram changed
- targeted `bash -n` on changed shell scripts
- targeted `shellcheck` on changed shell scripts
- `git diff --check`

Split-specific checks:

- `make lint` includes `check-home-phase-boundary`, which rejects forbidden
  machine-level operations in the home phase scripts.
- Run the system phase twice in a clean container when package-manager
  behaviour changes.
- Run the home phase with package-manager and privilege-escalation commands
  shadowed to fail when home/system boundary behaviour changes.
- Run the home phase twice against the same `$HOME` when managed config output
  changes.
- Restore a warm `$HOME` into a fresh system layer, clear APT lists, then run
  the system phase when `apt-update-if-stale` changes.
