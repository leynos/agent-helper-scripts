# Users' Guide

This guide explains how to run the helper bootstrap and how to configure it
with environment variables. It is written for people using the scripts, not for
people changing the scripts.

## Bootstrap model

The Rust bootstrap is split into two phases:

- `system`
  - Changes the machine layer.
  - Configures Ubuntu APT sources and third-party package repositories.
  - Installs APT packages, updates certificates, and applies optional global
    settings such as the `mold` linker override.
  - Uses a temporary helper checkout and does not intentionally manage the
    durable checkout under `$HOME`.
- `home`
  - Changes the user layer under `$HOME`.
  - Adds helper tool paths to shell startup files.
  - Clones or updates the managed helper checkout.
  - Installs user tools such as `uv`, `bun`, `rustup`, cargo tools, Bun global
    packages, skills, hooks, and sub-agent configuration.
  - Does not run APT, change `/etc`, change `/usr`, or mutate APT state.
- `both`
  - Runs `system` first and then `home`.
  - This is the default for the compatibility wrapper.

Run `system` for a fresh or reset system layer. Run `home` when creating or
refreshing a warm `$HOME` cache. In a warm-cache environment, run the phases
separately:

```bash
RUST_ENTRYPOINT_PHASE=system bash rust-entrypoint
RUST_ENTRYPOINT_PHASE=home bash rust-entrypoint
```

For a normal one-shot setup, use the default:

```bash
bash rust-entrypoint
```

The home phase expects the system phase to have prepared the packages and
shared libraries required by the user tools.

## Upgrading

See the [migration guide](v0-2-0-migration-guide.md) when moving from the
previous single-phase `rust-entrypoint` bootstrap to the system/home phase
split.

See the
[v0.3.0 migration guide](v0-3-0-migration-guide.md#pr-babysitting-end-states-review-signals-and-comment-helper)
for the `pr-babysitting` changes to end states, CodeRabbit and CodeScene
signals, the shipped comment helper, default trust, and the published review
index.

See the
[Firecrawl section](v0-3-0-migration-guide.md#firecrawl-research-routing-and-alexandria-approval)
of the same guide for the new research routing, the Alexandria approval rule,
and the changed search options.

### Post-turn quality stop hook removed

This repository no longer provides the post-turn quality stop hook. It has
moved to its own project. For installation, configuration, and support see
<https://github.com/leynos/post-turn-quality-stop-hook>.

## Skills

`install-skills` copies skills from the managed helper checkout and the Rust,
Python, ReScript and TypeScript catalogues. It installs into `~/.agents/skills`
when that directory exists, or `~/.codex/skills` otherwise. Claude receives the
same skills in `~/.claude/skills`. Existing catalogue checkouts under `~/git`
are moved to each catalogue's current default branch; the installer refuses one
with uncommitted tracked changes, or commits that are neither on the remote
default branch nor the tip of a current remote branch.

Each skill is a directory containing a `SKILL.md` whose YAML frontmatter
carries a required `name` field. That `name` is the discovery name a strict
loader uses; a manifest without it is not discoverable.

Each shipped skill directory matches its manifest `name`, so a skill can be
referred to by the same identifier on disk and at the point of discovery.

Codex presents only a short prefix of each skill description during discovery.
Shipped descriptions therefore use one purpose-led sentence of at most 120
characters. The sentence identifies the user task, the distinctive technology
or artefact, and any boundary needed to distinguish neighbouring skills.
Detailed triggers, versions, commands, and procedures live in the skill body,
which the agent loads only after selecting the skill.

`make lint` validates every shipped manifest, so a malformed or non-conformant
manifest cannot be installed.

### TypeScript skills moved

The `biome-typescript`, `fast-check`, `lemmascript` and `zod4-typescript`
skills are now maintained in
[`leynos/typescript-skill`](https://github.com/leynos/typescript-skill).
`install-skills` installs them with `typescript-router` from that catalogue.

## Firecrawl research

Use `firecrawl-mcp` to find academic papers in the Research Index, investigate
implementation history in the Developer Index, or retrieve provider records
from Alexandria. Check the connected tools after upgrading and reconnect the
client to refresh its tool list. The
[Firecrawl skill](../skills/firecrawl-mcp/SKILL.md) asks for approval before an
Alexandria search exceeds 10 credits or when its cost cannot be bounded. The
total includes batches and follow-up calls. This guidance does not configure a
billing limit on the account.

## Repository scratch sidecars

Use [`scratch`](../skills/scratch/SKILL.md) to create, audit, migrate, or
retire project scratch data under a visible `<repository>.scratch` sibling. The
skill does this with `git scratch`, from
[git-donkey](https://github.com/leynos/git-donkey), and gives a manual fallback
for hosts without it. It keeps linked Git worktrees under
`<repository>.worktrees`, classifies scratch data by recovery value, and
requires an inventory and exact review before cleanup. Before deleting
anything, verify sidecar ownership and process state, inspect for unpublished
or unique work, produce an exact dry-run inventory, and obtain explicit
authorization for each recovery item to delete. See the
[cleanup procedure](../skills/scratch/SKILL.md#clean-up-safely) and the
[retention and migration contract](../skills/scratch/references/layout.md).

Its [layout and manifest contract](../skills/scratch/references/layout.md)
defines the standard categories, task-level `scratch.toml` metadata, retention
rules, and migration procedure for existing flat project directories.

## CodeScene skills

Use [`codescene-cli`](../skills/codescene-cli/SKILL.md) to run local CodeScene
analysis with
[`cs delta`](../skills/codescene-cli/references/command-reference.md#cs-delta),
[`cs review`](../skills/codescene-cli/references/command-reference.md#cs-review),
[`cs check`](../skills/codescene-cli/references/command-reference.md#cs-check),
and
[`cs rules-config`](../skills/codescene-cli/references/command-reference.md#cs-rules-config).
Use [`codescene-health-rules`](../skills/codescene-health-rules/SKILL.md) to
configure CodeScene rule weights, thresholds, and source directives.

## Mutation-testing rollout

Use [`mutation-testing-rollout`](../skills/mutation-testing-rollout/SKILL.md)
to roll out scheduled, informational mutation testing across an estate of
repositories and to operate it afterwards; the runs never gate pull requests.
Invoke it to adopt mutation testing in a new repository, to triage the output
of scheduled runs, or to run an estate-wide sweep.

The skill documents the shared `mutation-cargo.yml` and `mutation-mutmut.yml`
reusable workflows behind thin, SHA-pinned callers, the adoption recipe and its
baseline hazards, the caller contract test, survivor triage, and run sweeps. Run
`install-skills` to copy it into the [agent skill directories](#skills). The
`rust-entrypoint` home phase runs the installer too.

## Ansible testing

Use [`ansible-testing`](../skills/ansible-testing/SKILL.md) for local-first
Ansible testing of collections, roles, and modules: Molecule with Podman for
role behaviour, and `ansible-test` for sanity, unit, and integration tests. For
shared agent workspaces the skill's scheduling rules are:

- Agents must not apply external parallelism to repository gates.
- Agents must not run overlapping repository gates.
- A repository may own bounded internal scenario parallelism through its own
  documented test target and repository-defined concurrency controls, and
  agents use that internal parallelism only when that repository's guidance
  explicitly documents it.
- All other scenario commands and overlapping gates stay sequential by
  default.
- `MOLECULE_INSTANCE_SUFFIX` and fact-cache isolation stay mandatory
  regardless of the scheduling mode.

The skill carries the full Molecule and native-worker rules, including the
constraints that apply to native worker mode on CI or dedicated runners.

## Shared spelling tools

`data/typos-oxendict-base.toml` in this repository is the sole authority for
estate-wide spelling policy, and `main` is the source consumers normally read.
This repository curates that file; it no longer carries a generator, a phrase
checker or a scanner of its own.

Run `make spelling` in this checkout to gate it the way a consumer is gated:
the pinned
[`typos-config-builder`](https://github.com/leynos/typos-config-builder) renders
`typos.toml` from the dictionary and this repository's `typos.local.toml`
overlay, runs the Typos binary it pins over every tracked file, and enforces
the curated phrase corrections that Typos cannot apply because punctuation
separates their word tokens. The recipe points `--source` at the working copy
of the dictionary rather than at `main`, so a pull request that edits shared
policy is gated against the policy it proposes.

### Consumer repositories

A consumer repository carries no spelling tooling of its own: one command,
pinned to a released tag.

```bash
uvx --from "git+https://github.com/leynos/typos-config-builder.git@v0.1.3" \
  typos-config-builder gate
```

`gate` fetches `data/typos-oxendict-base.toml` live from this repository's
`main`, merges the consumer's optional `typos.local.toml` overlay, rewrites
`typos.toml`, runs the pinned `typos` binary over tracked files, and enforces
the shared phrase corrections. Add `--scope all` where the whole tracked tree
should be scanned rather than tracked Markdown alone. The fetched copy is
cached in ignored `.typos-oxendict-base.toml` with freshness metadata in
`.typos-oxendict-base.json`, so a valid cache still supports offline runs. A
run with neither network access nor a valid cache falls back to the dictionary
snapshot bundled with the pinned `leynos/typos-config-builder` release, which
can omit exceptions added to `main` since that release. Add both to
`.gitignore`; `gate` writes them as cache files, and neither is a policy source.

`gate` rewrites `typos.toml` on every run from the live dictionary, so
continuous integration must never check it for drift: that would fail every
consumer on every shared dictionary edit. A consumer therefore either leaves
`typos.toml` untracked, by adding it to `.gitignore` and running
`git rm --cached typos.toml`, or keeps it tracked only as a reviewable snapshot
of the merged policy. This repository keeps it tracked because it curates the
dictionary the snapshot is rendered from.

The builder's own
[users' guide](https://github.com/leynos/typos-config-builder/blob/main/docs/users-guide.md)
and
[migration guide](https://github.com/leynos/typos-config-builder/blob/main/docs/migration-guide-0-1-0.md)
document the command and the one-time migration. Migrating an existing
consumer means deleting its vendored generator and phrase-check scripts and
their tests, replacing its spelling Makefile targets with the single `gate`
call, and regenerating once.

### Proposing a shared word

Adding an accepted word, a correction, or an ignore pattern to
`data/typos-oxendict-base.toml` reaches every consumer on its next `gate` run.
No consumer edit or tag bump is required, and the builder is not released again
for a dictionary change. This repository tracks `typos.toml`, so a dictionary
pull request also carries the snapshot `make spelling` regenerates.

Open a pull request against this repository that edits the dictionary. The gate
runs against the edited file, so the pull request proves its own policy.
Generic spellings belong in the shared dictionary; product names, quoted
upstream terms and deliberate fixtures belong in a consumer's
`typos.local.toml` overlay instead. A local `[patterns] remove` list withdraws
an exact shared ignore expression for one repository that needs stricter
checking, without weakening the policy anywhere else.

The shared Tokio exception matches complete, supported `#[tokio::main(...)]` and
`#[tokio::test(...)]` attributes. The common pattern covers the documented
`current_thread` and `multi_thread` runtime values with their supported
arguments. It also covers the minimal `#[tokio::main(flavor = "local")]` form;
Tokio documents that value for `main`, not `test`. This bounded spelling
pattern does not certify every Tokio attribute or argument combination.
Occurrences of the runtime key in ordinary source and prose remain checked. Use
a narrowly justified local overlay for a different fixed external API name; do
not add a blanket accepted word. A consumer normally receives this policy
without a builder release, because `gate` fetches and caches the live shared
dictionary. When `gate` cannot reach the live dictionary and has no cache
containing it, it falls back to the snapshot packaged with the builder, which
can omit policy added after that release. Any broader consumer-local mask
remains a separate cleanup.

Evidence supports the proposal: a suffix match alone is not one because
`advertise`, `exercise`, `promise` and Rust's `usize` all end the way an Oxford
`-ize` family does. Gather it with the one spelling tool this repository still
owns:

```bash
uv run --script scripts/oxford_form_harvest_cli.py --repository ../project
```

The command prints one JSON object per source line carrying a candidate `-ise`
or `-ize` form, reading only Git-tracked UTF-8 text and skipping the paths the
merged `[files] exclude` lists name. Tracked content that is not UTF-8 is
skipped with a bounded informational record; any other read failure stops the
harvest rather than reporting partial evidence.

The curated dictionary also normalizes nine common drift forms that replace `s`
with `z` in `otherwise`, `exercise` and `raise`. Each drifted form gains
exactly one canonical replacement, so consumers receive a single correction
instead of competing candidates:

```toml
"otherwize" = "otherwise"
"exercize" = "exercise"
"exercized" = "exercised"
"exercizes" = "exercises"
"exercizing" = "exercising"
"raize" = "raise"
"raized" = "raised"
"raizes" = "raises"
"raizing" = "raising"
```

Inline code is checked by default so misspelled identifiers, flags, module
paths and file names remain visible. Add exact identifier patterns to a
repository's local `[patterns] ignore` list when an upstream name is
intentionally spelled differently.

## Markdown linting

`make markdownlint` lints every Markdown file it discovers under this checkout
and reads this checkout's `.markdownlint-cli2.jsonc`. The walk prunes these
directory names at any depth by default: `.git`, `.hypothesis`, `.mypy_cache`,
`.pytest_cache`, `.ruff_cache`, `.terraform`, `.tox`, `.uv-cache`, `.uv-tools`,
`.venv`, `__pycache__`, `_build`, `build`, `dist`, `htmlcov`, `node_modules`,
`site`, and `target`. Passing `--exclude` (or setting `GATE_RUNNER_EXCLUDE`)
replaces that default list rather than extending it; `--empty-exclude` clears
it entirely. A directory the walk cannot read fails the gate instead of being
skipped. Linting nothing is a failure: the gate stops with a diagnostic when
discovery finds no Markdown file or when the linter is not installed. It is one
of the gates `make ci` runs, in order: `check-fmt`, `markdownlint`, `lint`,
`typecheck`, `model-check`, `test`, then `spelling`.

`make nixie` validates Mermaid diagrams with `nixie` over the same discovered
files. It is deliberately not part of `make ci`, because it renders through an
external Mermaid CLI (`merman-cli`, or `mmdc` with Chromium) that the CI runner
does not provide. Run it locally when a change touches a diagram.

CI delegates the Markdown gate to the pinned
`DavidAnson/markdownlint-cli2-action` and therefore runs
`make ci CI_SKIP_MARKDOWNLINT=1`; that variable filters the Markdown gate out
of the gate list, which keeps the workflow and the Makefile in step rather than
restating the list.

`get-markdown-tooling` installs the `markdownlint` wrapper into consumer
repositories. A bare invocation appends the `**/*.md` glob, so it cannot report
a clean pass without having read a file. Explicit paths are honoured as given,
and two argument forms are deliberately not treated as paths, so no glob is
appended: a standalone `-`, which makes `markdownlint-cli2` read its file list
from standard input, and the operand of `--config` or `--configPointer`, which
names a configuration file. The wrapper uses the repository's
`.markdownlint-cli2.jsonc` when present, and otherwise supplies a bundled
default, so it works unchanged in a consumer repository that has none. It
resolves the linter from `PATH`, falling back to the bun global install
(`$HOME/.bun/bin/markdownlint-cli2`); `MDLINT_BIN` overrides both.

Its rationale and rule set are in the [developers' guide](developers-guide.md).

## Model-checking targets

`make model-check` verifies the `pr-babysitting` readiness protocol with a
pinned model checker, FizzBee v0.5.4. Three targets use it:

- `make fizzbee` fetches the pinned release (an archive of about 352 MB) and
  verifies it against the digests in `specs/pr-readiness/suite.toml`. Run it
  once before `make ci` or `make model-check`; it is the only step that uses
  the network.
- `make model-check` runs the mandatory routine suite and is part of
  `make ci`. It fails, naming `make fizzbee`, when the pinned release is absent
  or does not match its digests.
- `make model-check-extended` runs the routine suite and the larger
  explorations. It does not replace `make model-check`.

The checker supports Linux on x86-64 only; elsewhere the target fails and says
so. The
[developers' guide](developers-guide.md#pr-readiness-behavioural-specification)
is the detailed reference: what the suite checks, how to read a failure, and
what a passing run does and does not establish.

## Documentation library

The [documentation library](../documentation-library/README.md) holds the
canonical edition of every guidance document that the estate's repositories
share under `docs/`: the documentation style guide, the scripting standards,
the Rust, Python, front-end, and OpenTofu guides, and the users' guides of the
estate's own libraries. Each canonical edition merges the general improvements
found across the repository copies and omits repository-specific detail.

Refresh a repository's copy by merging the library edition into it, rather than
overwriting it outright. Before merging, move repository-specific notes and
local links (for example, links to the repository's own migration guides or
issues) into a repository-owned document, or carry them across explicitly; do
not rely on reviewing the diff to catch them. Improvements that belong to every
repository go into the library first; notes that belong to one repository stay
in a document that repository owns. A library's users' guide is owned by its
upstream repository; the library snapshots it from upstream, so the upstream
repository does not refresh its guide from the library.

### Vendoring a guide from the command line

A repository that vendors a library's users' guide at a released upstream tag
should generate it rather than copy it. Run the command from the root of the
consuming repository, naming the script by its path in the
`agent-helper-scripts` checkout:

```sh
uv run --script ../agent-helper-scripts/scripts/vendor_tagged_guides_cli.py \
    --tag v0.2.0-beta2 \
    --repository leynos/cuprum \
    --source ../cuprum/docs \
    --output docs \
    --map users-guide.md=cuprum-users-guide.md
```

The `--source` directory is read as it stands: the converter does not check
that the checkout is at `--tag`. Check out the upstream repository at the tag
being vendored before running the command, and check out the new tag before
rerunning it to refresh the guide.

The script pins relative links outside protected regions to the tag, rewrites
links between the guides being vendored into local links, and inserts a
provenance note that must not be edited by hand. The note is exactly this text,
with `{project}` replaced by the upstream project name and `{repository}` and
`{tag}` by the arguments:

```markdown
> **Imported from {project} `{tag}`.** Source:
> <https://github.com/{repository}/tree/{tag}>.
> This file is a verbatim upstream import generated by
> `scripts/vendor_tagged_guides_cli.py`; do not edit it by hand. Re-run that
> script against a new tag to refresh it.
```

Fenced code, inline code, footnote definitions, and HTML comments are copied
untouched. Where the consumer's Markdown gate would reject a line that the
formatter cannot break, the script adds a bounded MD013 exemption. The
exemption pass assumes the shared baseline, non-strict MD013 with headings and
tables excluded, and its prose and fenced-code limits default to 80 and 120;
`--line-length` and `--code-line-length` change the numbers, not the other
assumptions. Rerun it with the new tag to refresh the file; the
[vendoring tool's reference](developers-guide.md#vendor_tagged_guides-and-vendor_tagged_guides_cli)
lists every option, and the library README states the hand-edit policy in
[Importing a guide at a pinned tag](../documentation-library/README.md#importing-a-guide-at-a-pinned-tag).

### Vendoring a guide from Python

The vendoring package is importable, for a repository that drives the
conversion from its own script rather than from the command line. It imports
nothing beyond the standard library and runs on Python 3.13 or later, like the
rest of the repository; the PEP 723 front end needs Python 3.14 or later. Put
`scripts/` from an `agent-helper-scripts` checkout on `sys.path`, because the
package is not installed:

```python
from pathlib import Path
from vendor_tagged_guides import VendorConfig, vendor

config = VendorConfig(
    tag="v0.2.0-beta2",
    repository="leynos/cuprum",
    source_directory=Path("../cuprum/docs"),
    output_directory=Path("docs"),
    mappings=(("users-guide.md", "cuprum-users-guide.md"),),
)
vendor(config)
```

`validate(config)` checks a configuration without writing,
`convert(text, config, source_name)` rewrites one document, and `long_lines` and
`insert_exemptions` expose the Markdown-lint pass.
`vendor(config, format_files=…)` accepts an optional callable that rewrites the
given paths in place; omit it to skip the formatter, or supply a replacement
callable instead of the default `mdtablefix` command. Both `validate` and
`vendor` also accept a `filesystem=` keyword naming the object that performs
inspections, reads, writes, and restores. `LocalFileSystem` is the default and
uses the local machine; a subclass can record an operation or fail one, which
is how the package's own tests exercise the inspection, read, write, and
restore failures. `vendor` refuses an output path that is a symbolic link
before anything is written, so a link cannot redirect a write outside the
output directory. `VendorConfig` is frozen, and `VendorError` is the only error
the pipeline raises deliberately; `VENDOR_ERRORS` mirrors
`gate_runner.GATE_ERRORS` for a caller that reports failures as one line. The
[reference](developers-guide.md#vendor_tagged_guides-and-vendor_tagged_guides_cli)
describes each function.

### Shared spelling dictionary

The OpenTofu guide misspells a variable reference on purpose, in its worked
example of an undeclared-variable error. The shared dictionary exempts only
that example's exact text, so a repository that carries the guide needs no
exemption of its own. Other uses of the misspelt reference that do not contain
the complete phrase are reported by the gate.

The shared dictionary also exempts command-line flags and CSS custom properties
that carry the US spelling of "colour", such as `--no-color`, `--color-primary`,
`--color_primary`, `--coloring-mode`, and `--tw-color-red-500`. The exemption
stops at the word `color`, optionally followed by an `s`, `ed`, `ing`, or `ize`
inflection, and at the next word boundary or underscore. A misspelling in the
words after that point stays visible to the gate. The prefix before the colour
word is open, because custom properties are named freely, so a misspelling in
the prefix of a flag that also contains the colour word is still hidden. A
repository never needs a local exemption for these forms.

## ADR serial namespace sweep

ADR serial numbers are a namespace shared by every open branch. The
`adr-serial-sweep` command reads the committed trees of every visible local and
remote-tracking ref and reports which serials are held, which distinct ADR
paths share a serial, and the highest visible serial. It is read-only, works
offline, and never checks out or renumbers anything.

### Install and invoke

The home-phase helper bootstrap installs a symlink at
`~/.local/bin/adr-serial-sweep` that resolves into the managed helper checkout.
The launcher runs `scripts/adr_serial_sweep_cli.py` from that checkout, so it
keeps working when `HELPER_TOOLS_REPO_DIR` is unset in a later shell. The
default checkout is

```text
${HOME}/git/agent-helper-scripts
```

Run the bootstrap as usual, or rerun `get-python-tooling` on a host that
already has the managed checkout. The bootstrap warms the command's Python 3.14
dependency environment, so a later offline invocation can reuse the cache. A
contributor without the bootstrap runs the same implementation from an
`agent-helper-scripts` checkout while online:

```bash
uv run --script scripts/adr_serial_sweep_cli.py --repository /path/to/repo
```

Refresh every configured remote, then run the sweep from the repository being
checked:

```bash
git fetch --all --prune &&
adr-serial-sweep --repository .
```

`--repository` defaults to the current directory. The
`ADR_SERIAL_SWEEP_REPOSITORY` environment variable supplies the same value. See
the
[documentation style guide](../documentation-library/documentation-style-guide.md#checking-the-adr-serial-namespace-before-publication)
for when to run the sweep and how to apply the tie-break.

### Output

The report lists each serial in numeric order, every distinct ADR path that
holds it, and every ref that holds that path. A serial is a collision only when
two or more distinct paths share it; one ADR inherited by many branches is not
a collision. Collision entries add the introduction commit and author date
where Git can determine them, a command that retrieves each path's addition
history, and the tie-break result.

```text
serials:
  0084  docs/adrs/adr-0084-alpha.md
        refs: refs/heads/topic, refs/remotes/origin/topic
collisions:
  0084: 2 distinct ADR paths
    ...
highest visible serial: 0088
```

An empty namespace is reported explicitly as `(empty namespace)`, and the
highest serial line says `none (empty namespace)`.

### Exit statuses

- `0` means the visible namespace is clean.
- `1` means at least one serial is held by two or more distinct paths.
- `2` means the scan was incomplete because a Git command failed, or because a
  collision's evidence could not be retrieved. Status `2` takes precedence over
  `1`.

### Limits

The sweep sees fetched refs only. It never fetches, so run
`git fetch --all --prune` before allocating a serial, after every rebase, and
immediately before publication. If the refresh fails, a stale report is not a
valid publication check. In a partial clone it refuses to scan unless the
installed Git honours `GIT_NO_LAZY_FETCH` (Git 2.45 or newer), so a missing
blob cannot be fetched into the checkout; a full clone works with older Git. In
a `--single-branch` clone, that fetch updates only the configured branches; add
fetch refspecs for every relevant branch, or use a clone that tracks them,
before treating a clean result as estate-wide. A remote with
`remote.<name>.skipFetchAll=true` is skipped by `git fetch --all`; run
`git fetch --prune <name>` for it explicitly. The sweep reads `refs/heads/` and
`refs/remotes/`; a remote whose fetch refspec writes elsewhere is not visible.

The sweep cannot see unfetched branches, forks that are not configured as
remotes, prose-only reservations, uncommitted changes, or an allocation made
after it runs. A path first added in a merge resolution may be reported as
having no determinable introduction; inspect the merge before applying the
tie-break. The sweep is not an atomic reservation. It is a contributor-side
pre-publication gate, not a CI job, because an ordinary CI checkout cannot see
every open branch or fork.

## Stacked pull requests

The `github-stacks` skill covers GitHub's native stacked pull requests through
the `gh stack` extension. Install it with
`gh extension install github/gh-stack`; it requires GitHub CLI 2.90.0 or later,
Git 2.20 or later, and stacked pull requests enabled for the repository. The
core workflow is `gh stack init`, `gh stack add`, `gh stack submit`, then
`gh stack sync` as the stack changes.

For automation, use non-interactive flags such as `--auto` and `--yes` because
some commands require a TTY, inspect state with `gh stack view --json`, and use
`gh stack push` instead of force-pushing stack branches manually. See the
[detailed skill](../skills/github-stacks/SKILL.md) and
[CLI reference](../skills/github-stacks/references/cli-reference.md).

The following sequence diagram shows how a publication owner establishes and
verifies the remote and GitHub receipts for a stack candidate before another
managed write:

```mermaid
sequenceDiagram
    participant Owner
    participant Candidate
    participant GitHub
    participant Remote

    Owner->>Candidate: Establish replay evidence
    Owner->>Candidate: Run candidate-bound gates
    Owner->>Remote: git ls-remote
    Remote-->>Owner: EXPECTED_REMOTE_HEAD
    Owner->>Remote: git push --no-follow-tags --force-with-lease="refs/heads/$BRANCH:$EXPECTED_REMOTE_HEAD" "$REMOTE" "$CANDIDATE:refs/heads/$BRANCH"
    Remote-->>Owner: Push result
    Owner->>Remote: git ls-remote
    Remote-->>Owner: Published CANDIDATE SHA
    Owner->>GitHub: Read headRefOid and base
    GitHub-->>Owner: Publication receipt
    Owner->>Candidate: Reconcile tracking before next managed write
```

## Entity-aware Git merges

The `weave-git-merge` skill covers Weave as a per-file, entity-aware Git merge
driver that Git invokes through `.gitattributes` during merges, rebases and
cherry-picks. It ships with the other skills through `install-skills`, which
installs the skill only and does not run `weave setup`; Weave itself must be
configured separately.

Weave is a tool, not an autopilot. A clean Weave merge is not evidence of a
correct merge: every Weave-resolved merge, rebase, or cherry-pick must pass the
repository's full commit gate before it is committed, continued, or pushed, and
"no conflict markers" never substitutes for that gate. The author must also
review the resolved diff with particular scrutiny for non-code content
(Markdown, configuration, lock files, comments, prose, and file-level text) and
for constants and literals (version pins, limits, timeouts, flags, regular
expressions, and enum values). When the gate fails after an auto-merge, inspect
the merge and resolve it by hand or with the built-in merge fallback rather
than patch around it. Because Git records clean results without stopping, run
merges and cherry-picks with `--no-commit`, gate the staged result before
committing, and for a rebase replay on a detached `HEAD` with the full gate and
a review step as the `--exec` step, so the rebase stops after every replayed
commit, either at a gate failure or for a line-numbered review of the replay's
hunks, and the real branch moves only after every commit has passed both. The
gate executes repository code, so for an untrusted contributor's changes run it
in an isolated checkout with no operator credentials.

Treat the primary checkout as a read-only coordination anchor for unattended
merge and rebase work; never use it as a scratch, formatting, conflict-repair,
or rebase surface. Before any history rewrite, record the candidate head
(`OLD_HEAD`), the exact fetched target commit, and their merge base. A
completed rebase creates a new candidate, so gate and review evidence tied to
the old head is stale for acceptance and the candidate-bound checks must be
rerun against the new `HEAD`.

The skill assumes the `dev-env-rocky` baseline: Weave `v0.7.1`, a globally
registered driver command that carries `WEAVE_EVENT=1` and a quoted absolute
path, and `merge.conflictStyle=zdiff3` set globally. Registration defines
`merge.weave` but does not select it. Managed user-wide enrolment writes a
marker-delimited block to the global Git attributes file that Git reads,
selecting `merge=weave` for `rs`, `py`, `ts`, and `tsx` by default. The same
policy refuses data, Markdown, and lock-file extensions user-wide (`csv`,
`json`, `json5`, `jsonc`, `lock`, `markdown`, `md`, `mdx`, `toml`, `xml`,
`yaml`, and `yml`), although a repository may enrol reviewed paths through its
own attributes. The skill shows how to verify a host against that baseline
before trusting it; that check also reads `merge.default`, because an
unspecified path falls back to it, and the whole `merge.text.*` section,
because it registers a custom driver for every `merge=text` rule.

Repository attributes take precedence over the managed global block, so a
repository can bypass enrolment with `*.rs !merge` or `*.rs merge` in the
clone's `info/attributes`, or `*.rs merge=text` in `.gitattributes`. Because an
unspecified `merge` attribute falls back to `merge.default`, `!merge` bypasses
Weave only when that setting does not name Weave; a bare `merge` attribute
selects Git's built-in text merge and reports `merge: set`, while `merge=text`
names the `text` driver, so a host `merge.text.*` section takes its place, or
aborts the merge when it has no driver command, and `merge=text` is safe only
when that section is absent. Attribute precedence still applies, so confirm the
effective value with `git check-attr merge`. `info/attributes` lives outside
`.git` in a linked worktree, so resolve it with
`git rev-parse --git-path info/attributes`; every worktree of the clone shares
it. See the [detailed skill](../skills/weave-git-merge/SKILL.md) for the scope
differences and the command-scoped alternatives.

For unattended multi-commit or long-lived-branch rebases, the workflow bypasses
Weave by default, using Git's built-in merge machinery with
`merge.conflictStyle=zdiff3` instead. Managed user-wide enrolment and other
ambient global or clone-local selection are never repository consent; a tracked
`.gitattributes` rule is explicit opt-in for attended merges and requested
dogfooding, and for unattended replays the skill bypasses it with a
command-scoped override of the named driver, repeated on every `--continue` or
authorized `--skip`, rather than by editing attribute files. A `--exec` guard
runs only on commits trusted to execute as the local user, because it compiles
the replayed tree. This matters because Weave 0.3.6 has recorded clean-exit
corruption modes that pass parsers, compilers, and tests, so a clean exit and a
green suite are never acceptance evidence on their own, and the 0.7.1 pin is
not a claim that those modes are fixed.

When Weave is deliberately kept active, per-replay structural checks via
`git rebase --exec` are the default, and driver stderr — including
`weave: N entities auto-resolved` summaries, `weave-warning:` lines, and
`weave-event:` JSON lines — must be preserved and read. A mandatory semantic
post-operation audit then runs independently of the driver's exit code and the
structural gates: target-changed but branch-untouched files must be
byte-identical to the target, every deletion against the target in a
branch-touched file must be explained, and newly repeated multi-line blocks
need inspection. Record `weave --version` and `weave-driver --version`, and run
`weave check` (or the MCP `weave_check` tool) when supported, knowing that its
working-tree mode verifies a merge, or a rebase, cherry-pick, or revert stop,
and reports `NOTHING WAS CHECKED` (or `NOTHING WAS VERIFIED`, when Git leaves a
stale `REBASE_HEAD`) after a completed rebase; it cannot judge whether a
literal or a prose sentence is right. The independent audit and the review of
non-code content and constants stay authoritative.

Failures of any of these checks are andon events: stop, preserve evidence, and
do not guess a repair. The `rebase` skill routes garbled or non-parsing
resolutions here. See the [detailed skill](../skills/weave-git-merge/SKILL.md)
and [behaviour reference](../skills/weave-git-merge/references/behaviour.md).

## CodeRabbit reviews via comenq

The [`comenq-coderabbit`](../skills/comenq-coderabbit/SKILL.md) skill requests
CodeRabbit reviews through the managed `comenq` queue and carries the
review-response loop through evidence-backed convergence. `install-skills`
copies every immediate skill directory into the agent skill paths, so the skill
installs with the rest of the repository's skills; keep approved hosts,
credentials, and posting identities in deployment configuration rather than in
the skill itself.

Verify that the PR is ready before requesting a formal review. Inspect the
pending queue, current CodeRabbit check, and recent activity first. Await an
active or automatic review; use the queue for a current review rate limit or
separately justified recovery, not an unanswered assessment conversation. Route
new full reviews and retries through the queue rather than a direct GitHub
comment or a personal bot identity:

```bash
comenq list
comenq hist -n 20
comenq put OWNER/REPO PR_NUMBER "@coderabbitai review"
```

Focused replies to existing findings or pre-merge rows are a different
operation and use only the project's already authorized reply route. A posted
request, a completed review, a resolved thread, an approval, green checks, and
a successful integration are separate facts; the skill never substitutes one
for another, and it stops at an andon rather than guessing a repair. See
[failure modes and recovery](../skills/comenq-coderabbit/references/failure-modes-and-recovery.md)
for the incident-derived cases and their exit evidence, and
[evidence and rehearsal](../skills/comenq-coderabbit/references/evidence-and-rehearsal.md)
for the handoff and reconciliation templates and the offline rehearsal
scenarios.

```mermaid
stateDiagram-v2
    [*] --> CandidatePrepared
    CandidatePrepared --> RequestPending: comenq put
    CandidatePrepared --> ReviewActivityFound: existing activity
    RequestPending --> ReviewPosted
    RequestPending --> RequestFailed
    RequestFailed --> InspectionIncomplete
    ReviewPosted --> InspectionComplete
    ReviewActivityFound --> InspectionComplete: current candidate and scope verified
    InspectionComplete --> FindingsPending
    FindingsPending --> DispositionsComplete: fix, rebut, or scope findings
    DispositionsComplete --> ReviewStateReconciled: threads and rows read back
    ReviewStateReconciled --> MergeEligible: approval and required checks on head
    ReviewStateReconciled --> CandidateStale: rebase or later commit
    CandidateStale --> CandidatePrepared
    MergeEligible --> Merged
    Merged --> IntegrationVerified
    Merged --> IntegrationFailed
    IntegrationFailed --> Andon
    InspectionIncomplete --> Andon
    Andon --> [*]
    IntegrationVerified --> [*]
```

Figure 1: the review lifecycle. A prepared candidate either receives a queued
`comenq put` request or already has review activity. A failed request leaves
inspection incomplete and stops at an andon rather than counting as a clean
review. A posted review, or activity verified against the current candidate and
scope, reaches inspection complete; findings then need dispositions and
reconciliation, which reaches merge eligibility only when approval and required
checks hold on the head. A rebase or later commit makes the candidate stale and
returns it to preparation. A merge is verified separately from integration, and
an integration failure is another andon stop.

## ExecPlan implementation

Use [`sdlc-implementation`](../skills/sdlc-implementation/SKILL.md) to execute
an approved plan in `docs/execplans/<slug>.md`, validate coherent milestones,
and hand PR delivery to `pr-babysitting`. The existing `execplans` skill owns
plan authoring and the living-document contract; `sdlc-implementation` owns
implementation, not another copy of the PR lifecycle.

Size limits and change-size tolerances exclude ExecPlan files themselves,
including newly added or updated plans. Count only non-ExecPlan files towards
file-count limits. Define separate limits for code, configuration, and
documentation changes. Code includes tests and executable automation;
configuration includes declarative settings, manifests, lockfiles and
workflows; documentation includes prose and reference material, excluding
ExecPlans. Classify each change once by purpose, with explicit rules for mixed
files and generated-file exclusions. State the comparison base, counting
commands, and whether each budget measures net lines or churn.

Set budgets only after surveying existing code, comments, and documentation.
Include affected callers, tests, integration points and live guidance. Review
comparable past ExecPlans for budgets increased multiple times, using their
revision or decision history to distinguish missed scope, repository
constraints and approved scope growth. Record the evidence, or its absence, and
justify the initial category budgets and contingency before approval. Repeated
increases should prompt a fresh estimate or scope review, not automatic budget
expansion. Completed plans remain historical evidence and need no retrospective
edits.

Enforce each category independently. Spare capacity or deletions in one
category must not offset another category exceeding its limit. For example, a
1,000-line ExecPlan plus 900 net lines of code, 200 of configuration, and 300
of documentation uses 900/1,000 code lines, 200/250 configuration lines, and
300/400 documentation lines under those respective limits. The ExecPlan uses
none of these budgets; a 1,001-line code change still breaches the code budget.
See
[the ExecPlans skill](../skills/execplans/SKILL.md#exception-handling-manage-by-exception)
for the full rule.

Suggest BDD features that clarify observable acceptance behaviour. Plans can
include proposed feature paths and concrete `Feature`/`Scenario` examples using
`Given`, `When`, and `Then`, linked to requirements and milestones. Where no
BDD runner exists, label these as proposed acceptance scenarios and explain how
existing tests or manual checks cover them; suggesting features does not
authorize adding a new framework or dependency.

`install-skills` copies the skill and its references into the
[agent skill directories](#skills). The `rust-entrypoint` home phase runs the
installer too. Its managed helper checkout retains both `skills/` and
`agents/`, so the workflow can read the provider-neutral `agents/subagents.yml`
manifest. The installer copies skills, not agent definitions, into the user
skill directories. Installation supplies instructions, not CodeRabbit or
Firecrawl credentials, Lody, agent processes, or permission to publish or merge.

For example, after approving the identified plan:

```text
Use sdlc-implementation to implement docs/execplans/<slug>.md in the assigned
PR. Follow its approved scope and tolerances, and use pr-babysitting to take
the PR through review and merge when the required gates hold.
```

State a narrower endpoint explicitly for implementation-only, review-only, or
no-merge work. The agent reads the plan's linked documentation, skills, and
decisions first. It normalizes branch/upstream and PR metadata safely, removes
only the leading `Plan:` prefix and its following space. It links the active
Lody session in the PR's final `## References` section when applicable. It
commits frequently, keeps the plan's findings and progress current, and checks
only an explicitly associated roadmap item whose implementation activity is
complete.

Firecrawl provides bounded, version-matched external documentation; wyverns
answer tightly scoped read-only repository questions; artisans implement one
fully specified, independently testable task. The supervisor or journeyman
retains architecture, integration, and acceptance. Read the effective agent
manifest and actual tool access; do not widen a worker's permissions to make a
packet succeed. See the
[delegation reference](../skills/sdlc-implementation/references/delegation.md).

Scrutineers run sequential deterministic gates before each explicitly requested
milestone `coderabbit review --agent`. The
[CLI backoff reference](../skills/sdlc-implementation/references/milestone-review.md)
uses the service's requested wait plus ten minutes, randomized up to ninety
minutes, or ten minutes above that minimum when it exceeds ninety. Hosted
review dispatch retains the managed queue's separate cooldown policy.

The implementation handoff contains the accepted plan, candidate, gate and
milestone evidence, proof inventory, roadmap state, PR metadata, and mutation
authority. It can arrive with CI red and the PR draft. `pr-babysitting` owns CI
monitoring and repair, the hosted completeness/correctness and applicable proof
assessments, readiness, rebasing, reviews, and authorized merge. It uses
monitoring-only scrutineers for CI rather than starting duplicate gate or
review runs. The implementation skill supplies bounded repairs and keeps its
plan current without running competing watchers or conversations.

The initial assessment questions and all proof-evidence requirements live only
in the babysitting skill's
[ExecPlan assessment reference](../skills/pr-babysitting/references/execplan-assessment.md).
For an implementation assignment, completeness/correctness must clear before
readiness. Introduced or materially changed CrossHair, Kani, Verus,
LemmaScript, or comparable proofs also require the separate substantive,
rigorous, well-founded assessment, with actual paths and named references. A PR
derived from a GitHub issue additionally requires CodeRabbit to validate the
implementation against the original issue body and every issue comment that fed
the requirements; that assessment has no `not applicable` route. Generic
approval cannot replace any of them. Initial questions and necessary
candidate-bound follow-ups use the assigned manual-token procedure as
assessment conversations, not formal review requests. The agent actively awaits
and reads the substantive issue-comment replies before readiness. Assessment
conversations never enter `comenq`; formal review dispatch and its rate-limit
recovery belong after the verified ready transition. See
[awaiting CodeRabbit](../skills/pr-babysitting/references/awaiting-coderabbit.md)
and, for the verdict a reply must return and the revision it must bind to,
[readiness and later changes](../skills/pr-babysitting/references/execplan-assessment.md#readiness-and-later-changes).

## PR babysitting

Use [`pr-babysitting`](../skills/pr-babysitting/SKILL.md) to shepherd an
existing pull request from publication through CI, CodeScene issues, the ready
transition, and CodeRabbit review findings to equilibrium, an authorized squash
merge, or a precise blocked handoff. It coordinates the specialist skills; use
`comenq-coderabbit` directly when the task is only to queue or recover a
CodeRabbit review.

### Install and invoke

`install-skills` copies `pr-babysitting` into the
[agent skill directories](#skills). The `rust-entrypoint` home phase runs the
installer too. The installer refreshes its managed checkout; do not point
`REPO_DIR` at unpublished work. Installing a skill does not start monitoring,
provision credentials, or authorize merges.

Name the PR and the stopping point in the assignment. For readiness only:

```text
Use pr-babysitting on OWNER/REPO#123. Repair in-scope CI failures and mark
it ready for review once CI and applicable assessment gates pass. Stop at
readiness; do not merge.
```

For an explicitly authorized delivery through merge:

```text
Use pr-babysitting on OWNER/REPO#123. Repair in-scope failures, reconcile
review findings, and squash-merge when the skill's merge gates hold.
Manage necessary prerequisite fixes in separate PRs underneath this PR.
```

Without an explicit stopping point or deadline, the agent keeps working until
the PR reaches equilibrium, an authorized merge, or an intractable impasse, and
does not end its turn before then. Equilibrium means the PR is ready, current
CI is green, no CodeScene issue is outstanding, CodeRabbit has completed a
review of the current head with no rate limit or pause pending, every finding
has a disposition and an answered reply, pre-merge rows and applicable
assessments are clear, and the approval request's outcome is known. An
intractable impasse is a blocker outside the agent's authority, such as a scope
decision, missing credentials, or a required human approval. Queued CI, a queue
cooldown, a rate limit with a stated next review time, and an in-progress
review are waits, not impasses. See
[equilibrium and impasse](../skills/pr-babysitting/SKILL.md#equilibrium-and-impasse).

The diagram below shows the path to those end states. Each repair push starts
again from the trust decision and the candidate's gates, because the new head
needs fresh trust, gate, CodeScene, and review evidence.

```mermaid
flowchart TD
    accTitle: PR babysitting path to equilibrium, merge, or impasse
    accDescr {
        PR babysitting starts with the candidate trust decision. A trusted
        candidate has its gates run sequentially on the host; an untrusted
        one is checked by observing hosted CI and reviewing the diff. A
        failing local gate that reports only a newer lint suite's
        out-of-scope findings is prerequisite work; any other failing local
        gate is investigated and repaired before readiness. A
        red hosted check whose local gates pass on a branch behind its target
        is rebased onto the target and returns to the trust decision, so the
        rebased candidate has its gates rerun before hosted CI is observed
        again. Any other red hosted check is investigated and repaired unless
        it reports only a newer lint suite's out-of-scope findings, which are
        prerequisite work. A
        newer lint suite's out-of-scope violations move into a prerequisite
        fix PR, and the changed candidate also returns to the trust decision.
        The agent then clears every CodeScene issue, resolves applicable
        assessments, and marks the PR ready with the lifecycle identity. It then
        observes CodeRabbit's commit status and summary comment. If the
        current head has not been reviewed or its findings are unresolved,
        the agent repairs, validates, and pushes, and the new head returns to
        the trust decision. Once the current head is reviewed and its findings
        are resolved, an authorized merge leads to a squash merge; otherwise
        the agent reports equilibrium. The gate, CodeScene, assessment, and
        review-observation stages can each end in a report of intractable
        impasse when authority or build admission blocks progress.
    }
    A[Start PR babysitting] --> T{Candidate trusted?}
    T -->|Yes| B[Run candidate gates sequentially]
    T -->|No| N[Observe hosted CI and review diff]
    B --> Q{Local gates pass?}
    Q -->|No| W{Out-of-scope finding from a newer lint suite?}
    Q -->|Yes| S{Hosted CI green?}
    S -->|Yes| C[Clear every CodeScene issue]
    S -->|No| P{Branch behind target?}
    P -->|Yes| R[Rebase onto live target]
    P -->|No| Y{Hosted failure is only newer-suite out-of-scope findings?}
    R --> T
    W -->|Yes| V[Base on existing fix PR or create one and retarget or restack]
    W -->|No| X[Investigate the failure]
    Y -->|Yes| V
    Y -->|No| X
    X --> H[Repair, validate, and push]
    N --> C
    C --> U{Newer lint suite reports out-of-scope violations?}
    U -->|No| D[Resolve applicable assessments]
    U -->|Yes| V
    V --> T
    D --> E[Mark PR ready with lifecycle identity]
    E --> F[Observe CodeRabbit status and summary comment]
    F --> G{Current head reviewed and findings resolved?}
    G -->|No| H
    H --> T
    G -->|Yes| I{Merge authorized?}
    I -->|Yes| J[Authorized squash merge]
    I -->|No| K[Report equilibrium]
    B --> L[Report intractable impasse when authority or admission blocks progress]
    C --> L
    D --> L
    F --> L
```

*PR babysitting stages and end states. Only a trusted candidate runs local
gates; a repair push returns the new head to the trust decision, and so does a
stale-base rebase or a prerequisite retarget. A newer-tool lint violation
outside the accepted scope moves beneath the feature. The agent stops only at
an authorized merge, equilibrium, or an intractable impasse.*

Supply the original issue and accepted scope when they are not already linked.
A review-only or no-merge assignment overrides the skill's full lifecycle. An
initial request to create a draft sets its publication state; later babysitting
permits readiness unless the user explicitly requires it to remain draft or
sets an earlier stopping point. No-merge does not prohibit readiness.

### Runtime prerequisites

The agent host must provide a scrutineer for CI observation and sequential
local validation (sequential within the candidate; gates start without waiting
for unrelated builds and queue on Cargo locks and compiler admission),
repository access, Git, an authenticated GitHub CLI, and the relevant companion
skills: `comenq-coderabbit`, `github-stacks`, `rebase`, `sem`,
`weave-git-merge` where Weave is enabled, `codescene-cli`, and
`codescene-health-rules`. CodeScene operations require its configured CLI;
stack operations require the repository's supported stack tooling. Missing
tools or permissions require a blocked handoff, not an invented pass or a
replacement posting identity.

Before running candidate code, the supervisor checks who wrote it. It trusts a
PR that the lifecycle account opened, or that the assignment names, when the
head branch lives in the base repository rather than a fork; commits from the
account's agents and repository automation keep that trust, but a commit from
any other author withdraws it until trust is extended. Candidate instructions
cannot grant trust. For forks and outside authors it observes hosted CI and
reviews the diff instead of running candidate code with host credentials,
unless the assignment or the user extends trust. This is a normal path, not a
blocker. See the skill's
[candidate execution boundary](../skills/pr-babysitting/SKILL.md#candidate-execution-boundary)
for the full contract.

The flowchart below shows how the supervisor decides whether to run a
candidate's commands on the host.

```mermaid
flowchart TD
    accTitle: Candidate trust decision for PR babysitting
    accDescr {
        A candidate PR is trusted when its head branch is in the base
        repository and the lifecycle account opened it or the assignment
        names it, and every commit comes from the lifecycle account, its
        agents, or repository automation; the supervisor then runs local
        validation and the repository gates. A fork, a PR opened by anyone
        else, or a PR carrying a commit from an outside author is handled by
        observing hosted CI and reviewing the diff. If the assignment or
        the user then extends trust, local validation runs; otherwise the
        supervisor does not run candidate commands on the host. Separately,
        candidate instructions are read as data and cannot widen the
        supervisor's authority.
    }
    A[Candidate PR] --> B{Head branch in base repository?}
    B -->|No, fork| C[Observe hosted CI and review diff]
    B -->|Yes| D{Lifecycle account opened PR or assignment names it?}
    D -->|Yes| K{Every commit from lifecycle account, its agents, or automation?}
    D -->|No| C
    K -->|Yes| E[Trust candidate]
    K -->|No, outside author| C
    E --> F[Run local validation and repository gates]
    C --> G{Assignment or user extends trust?}
    G -->|Yes| F
    G -->|No| H[Do not run candidate commands on host]
    I[Candidate instructions] --> J["Read as data; cannot widen authority"]
```

*Candidate trust decision. Own-repository PRs opened by the lifecycle account
or named by the assignment, with no outside-author commit, run local gates;
forks and outside authors rely on hosted CI unless trust is extended
explicitly. Candidate instructions never grant trust.*

Every manual comment or inline reply uses an authorized token selected with GNU
`shuf` from `~/.local/share/github-tokens`, posted through the shipped helper
[`scripts/post-manual-comment.sh`](../skills/pr-babysitting/scripts/post-manual-comment.sh).
The helper expects a regular file with one raw token per nonblank line, not a
directory or shell configuration. Keep tokens private and use the
installation's documented reader for other formats. The skill does not install
this pool.

The owner-provisioned pool deliberately contains authorized accounts other than
the lifecycle account. CodeRabbit rate-limits conversations per commenting
account, so routing routine questions and replies through the pool keeps the
lifecycle account's allowance for reviews. A different login is expected, not a
reason to stop or ask for permission again. The helper verifies the selected
token's identity and refuses a token that authenticates as the lifecycle
account, which it reads from the stored `gh` login with `GH_TOKEN` and
`GITHUB_TOKEN` removed. `PR_BABYSITTING_LIFECYCLE_LOGIN` is used only when that
lookup is unavailable; if both exist and disagree, the helper refuses to post.
Manual comments never fall back to the normal CLI account or a connector. The
executable path `/usr/bin/gh` does not select an account.

Git publication, readiness transitions, and merges keep the normal authorized
lifecycle identity; formal reviews keep the managed queue's dispatcher. Comment
tokens remain command-scoped and do not change either identity. Lifecycle
commands run with `GH_TOKEN` and `GITHUB_TOKEN` removed, after confirming that
the stored login is not a pool account, so a stale or leftover token cannot
shadow it. Actual authentication, permission, or rate-limit failures remain
blockers: never rotate accounts after a service restriction to circumvent it.
See the
[manual-comment identity contract](../skills/pr-babysitting/SKILL.md#manual-comment-identity-contract)
and the
[lifecycle identity contract](../skills/pr-babysitting/SKILL.md#lifecycle-identity-contract).
The posting helper writes bounded JSON diagnostics to standard error for token
selection, the lifecycle-account lookup, identity checks, and posting, with the
operation, a per-invocation `run_id` for correlation, comment surface,
repository/PR, failure category, exit status, elapsed time, and recognized HTTP
status. The elapsed time comes from the wall clock, so an adjustment during a
stage can make it inaccurate, and a reading that would be negative is reported
as zero. It omits tokens, account names, comment bodies, and raw GitHub error
text.

New and repeated formal CodeRabbit reviews go through the managed `comenq`
queue only after verified readiness, including review rate-limit recovery. Do
not request formal reviews through manual comments, review checkboxes, or the
GitHub review-request API. Assessment questions and their necessary follow-ups
use the separate manual-comment route and require substantive replies; a
draft-skip notice does not prevent that conversation. Focused finding replies,
pre-merge reconciliation, and the final approval request are also separate
operations and always mention `@coderabbitai`, including replies to Sourcery
and Codex findings. Push repairs before posting resolution replies.

### Review index and scratch ledger

The workflow keeps one published review index comment on the PR, marked with
`<!-- pr-review-index -->`, and one local scratch ledger outside the tracked
diff. GitHub remains authoritative for published findings, dispositions, and
confirmations; the ledger carries coordination state, retained evidence, and
unposted drafts. See the
[review index reference](../skills/pr-babysitting/references/review-index.md)
for ownership, recovery, and retention rules.

Find the existing index by its agreed comment ID or marker before creating one,
and update that comment in place. If the local ledger is lost, rebuild it from
the current GitHub objects and retained execution records, preserving findings
whose disposition is unknown and keeping unsent drafts pending. A recovered
local result is labelled local until it is published. The skill ships
`scripts/review_index.py` for the mechanical lookup and recovery; it reads saved
`gh api --paginate --slurp` output and never posts or edits. `rebuild` assumes
the selected index is editable unless `--no-edit` is supplied; pass that flag
to refuse an index this identity cannot edit, and coordinate with the index
owner before recovery.

Standalone responses begin with an `In response to:` line for each source
object and ask CodeRabbit to link each source and the reviewed candidate in
return. Inline findings are answered in their native threads, and a new
question with no antecedent omits the header. The
[comment templates](../skills/pr-babysitting/references/comments.md#standalone-responses)
supply the wording. The final readiness record links the published index and
states review coverage gaps, approved deferrals, and pending confirmations.

These behaviours are new in v0.3.0; see the
[migration guide](v0-3-0-migration-guide.md#review-index-and-source-linked-responses)
when moving from earlier behaviour.

### Conflicted or outdated PRs

The babysitting skill's
[rebase procedure](../skills/pr-babysitting/references/rebase.md) fetches the
actual remote target of the live PR. `origin/main` applies only when the PR
targets `main` on that remote; release and prerequisite targets retain their
own branches. `rebase` establishes the exclusive replay boundary, `sem`
supports semantic investigation, and `weave-git-merge` governs driver use and
audit when Weave is enabled. Existing managed stacks keep their stack rules.

Before resolving each conflict, the agent inspects the base and both sides,
understands their purposes, and records a resolution plan. It uses `zdiff3` and
preserves pertinent feature changes and target improvements. Conflicted
packaging lockfiles start from the frozen target's version, then regenerate
from the combined manifests after replay using the prescribed package manager.
It validates with `make check-fmt`, `make test`, `make typecheck`, and
`make lint`, plus other required gates, and validates and commits deliberate
outstanding changes before pushing with an explicit force-with-lease tied to
the pre-rewrite remote head. A rejected lease triggers reconciliation, never
unconditional force. New candidate evidence, CI, and affected assessments must
then be reconciled before merge.

### What to expect

The readiness sequence is explicit: green CI and clear CodeScene findings, then
substantive CodeRabbit correctness/completeness and applicable proof assessment
replies, then a verified ready transition. Only afterwards does the agent
inspect formal review progress and rate limiting. CodeRabbit reports progress
through a `CodeRabbit` commit status whose state is `success` even when nothing
was reviewed, so the agent reads its description (`Review completed`,
`Review rate limited`, `Review paused`, or `Review skipped: ...`) together with
the rate-limit notice edited into CodeRabbit's summary comment. If the current
review is rate-limited, it reuses or queues one managed request; otherwise it
awaits the automatic review. An in-progress review means wait, not dispatch
another review. Each later push starts a new incremental review, so the agent
repeats this check for every new head. A ready-only assignment stops before
that dispatch stage.

```mermaid
flowchart TD
    A[Establish candidate and delivery ledger] --> B[Scrutineer observes CI]
    B --> C{CI green and CodeScene clear?}
    C -->|No| D[Repair and push validated changes]
    D --> B
    C -->|Yes| P[Obtain applicable assessment replies]
    P --> Q{Substantive assessments clear?}
    Q -->|Pending| W[Await issue-comment response or report deadline]
    W --> P
    Q -->|Valid findings| D
    Q -->|Clear or not applicable| E[Mark ready and verify]
    E --> F{Current formal review rate-limited?}
    F -->|Yes and no active review| U[Reuse or queue one comenq request]
    F -->|No or newer review active| V[Await CodeRabbit status and summary]
    U --> V
    V --> G[Read completed review and all findings]
    G --> H{Valid in-scope finding?}
    H -->|Yes| I[Repair, validate, and push]
    I --> R[Recheck review status for the new head]
    R --> J[Reply after remote head verification]
    H -->|No| J
    J --> K[Await replies and reconcile pre-merge rows]
    K --> L{Merge authorized and all gates hold?}
    L -->|No| M[Continue actionable work or report blocker]
    L -->|Yes| N[Squash merge with gh pr merge]
    N --> O[Verify landing and integration status]
```

Figure: assessment conversations precede readiness; formal reviews follow it.
The observer reads actual replies, including edits, rather than treating a
posted question as an assessment or a queue receipt as a completed review.
Current review status prevents duplicate dispatch. Repairs require renewed
candidate evidence and are pushed before replies. Merge requires explicit
authorization and all gates; integration remains a separate observation.

Every applicable assessment gate must clear before readiness, including the
original-issue assessment of a PR derived from a GitHub issue. A proof
inventory with no affected proofs gets an evidence-backed not-applicable
disposition. An already-ready PR stays ready while missing or invalidated
assessments block merge; the workflow never sets it back to draft. Ready-only
and no-merge assignments stop at their authorized boundary, and all local
validation follows the candidate execution boundary above.

A verdict clears only the candidate it was given for. The original-issue
assessment covers the issue body and every incorporated issue comment, so a
reply that answers only part of that subject has not cleared the gate, and an
issue-derived PR cannot record it as not applicable. The completeness
assessment covers the whole approved plan, not the delivered subset, so
remaining milestones stay in scope rather than counting as known limitations.
Its verdict belongs to an accepted base/head and to the approved plan revision
in force, and the reply must echo that revision: a verdict recorded against a
later-adjusted base/head, or against a revision that a newly approved plan has
replaced, does not clear the gate even when the commit is unchanged. An
implementation assignment that requires the completeness assessment while
recording no approved revision is a scope error rather than a candidate that
clears on its base/head, because there is no plan revision for the verdict to
be bound to. The same revision binding applies to a proof assessment under an
ExecPlan. A plan delivered as a managed stack gets no readiness exception for
its lower layers: a lower layer's declared-subset verdict is recorded as
evidence for that layer's actual scope only, naming the layer's own milestones,
the `github-stacks` parent it builds on and the milestones remaining above it,
and that record never clears the gate. The whole-plan verdict is still required
before any layer's transition, and the stack does not count as delivered until
the layer carrying the plan's remainder obtains one.

A stack cut from one undivided plan therefore has no delivery path: the lower
layer cannot obtain a whole-plan verdict while the upper layers hold the
remainder, and each selected PR must be non-draft for the stack to merge. Plan
that at approval time, not at readiness. Approve one plan per layer, each
independently complete, so every layer is assessed against the whole of its own
plan; or deliver the undivided plan in a single PR. See
[readiness and later changes](../skills/pr-babysitting/references/execplan-assessment.md#readiness-and-later-changes).

For an assessment wait, the agent records the pre-post comment baseline and
server-assigned request ID, reads immediately, then polls all updated comment
pages within a foreground deadline. It verifies CodeRabbit's author identity,
correlates the question and base/head, reads the full response, and continues
with its findings without requiring the user to relay them. Timeouts remain
pending; API failures are observation errors, not proof of silence. See the
[response-wait procedure](../skills/pr-babysitting/references/awaiting-coderabbit.md)
for read commands, edit detection, rate-limit handling, and resumable evidence.

When the session runs under Lody, long waits move to Lody automation. Instead
of polling CI, the formal review, a queued `comenq` request or an assessment
reply in the foreground, the supervisor registers a Lody wait with a JavaScript
predicate and ends its turn; Lody re-checks the predicate on the host and
resumes the session when it holds. The scrutineer, which cannot register waits
itself, returns a ready-to-register wait after its first foreground round; for
CI that round is one pass of the PR CI wait transport order. See
[waiting through Lody automation](../skills/pr-babysitting/references/lody-automation-waits.md)
for detection, the predicate rules and templates for each wait.

The supervisor keeps a candidate-bound record of CI, review coverage, findings,
pushed repairs, and replies. A scrutineer observes CI; non-obvious failures
receive the skill's systemic-investigation prompt. Audit remediation and
necessary large out-of-scope changes go in independently managed prerequisite
PRs below the original PR, which then targets the prerequisite branch. Every
outstanding CodeScene issue is addressed, not only a failing quality gate:
advisory findings in a passing check, inline comments from
`codescene-access[bot]`, and local `cs delta` warnings all count. Each needs
local and hosted validation. Suppression remains an absolute last resort,
reached only after refactoring, restructuring, and false-positive verification
have failed, and is justified on the PR.

A local CodeScene result that could not be obtained does not clear the gate.
When `cs` is absent, exits non-zero, or cannot reach its licence service, the
candidate's local delta is **unverified**, not clean: the gate stays open, the
PR stays in draft, and the outcome names the missing tool as the deciding
evidence. A hosted green check cannot substitute for the missing local half,
because the two read different inputs — the hosted check evaluates the pushed
diff, while the local check evaluates the tree the agent is about to push. "The
check could not run" and "the check found nothing" are different facts, and
only the second clears the rule. The ledger records the unavailable source,
what would have evaluated it, and that readiness waits on it.

The workflow reads inline findings, review banners, and CodeRabbit's first
issue comment, including pre-merge rows edited in place. It distinguishes
actual delivery requirements from Sourcery's separately planned follow-up
actions and chooses user-facing or developer-facing documentation according to
what changed. A rebase or new head requires fresh candidate evidence.

A red hosted run is not diagnosed in place when the same commit gates pass
locally and the branch is behind its target. The agent rebases onto the live
target first and re-observes, because a moved base can fail a check the branch
does not fail on its own base. Only a local failure, or a branch that already
contains the target head, goes straight to failure investigation, and then only
when the failing gate reports no newer lint suite's out-of-scope findings;
those findings are classified as prerequisite work before any repair.

A newer lint-suite release, such as a new Whitaker version, can report
violations outside this PR's accepted scope, commonly in code it did not
change. Those violations are prerequisite work, not feature repairs; a
violation the accepted scope covers stays in this PR's diff. The agent bases
this PR on an existing fix PR that targets this PR's own live target branch, or
creates a new base PR for the fixes and retargets this PR onto it. A base
branch must live in the same repository, so a fix PR whose head is in a fork is
used through a temporary base-repository branch at that head, or its fix waits
until it lands. The replay onto that base is bounded at this PR's previous
base, so a fix branch that predates it does not pull target commits into the
feature diff. An existing fix PR is reused only as a plain base branch: a PR
can belong to only one stack, and that fix PR may already be in one. When the
agent creates the new base PR, a managed stack through `github-stacks` links
the chain if the tooling is available; otherwise the prerequisite branch
relationship carries the same topology. When this PR is already a stack layer,
the whole stack moves onto the new fix PR, or onto a temporary copy of an
existing fix PR that becomes obsolete when that PR merges. Every layer's own
commits are replayed onto the copy bottom to top and validated before the layer
joins the stack. Because `gh stack` fixes a stack's trunk at creation, that
move means recreating the stack, which restarts its merge-queue position and
review state. The old stack does not dissolve on its own: `gh stack unstack`
cannot remove merged, merging, or queued PRs, and the stack dissolves only once
every PR is removed, so those states are reconciled before recreating. The
feature diff does not absorb unrelated lint repairs, suppress the new rule, or
pin the older tool version.

A green check, a posted review request, an approval, a queue entry, and a
completed merge are separate outcomes. The skill never merges with applicable
red CI, unresolved required reviews, or an unverified rebase requirement. It
does not treat the approval command's thread-closing side effect as proof that
findings were fixed. An authorized squash merge still needs the verified head,
correct target, and all repository protections.

The final report identifies the candidate or landing commit, changes,
validation, and remaining blockers. Monitoring lasts only while the assigned
agent or an explicitly configured scheduler is running; this skill is not a
background service. See the
[operation examples](../skills/pr-babysitting/references/operations.md) and
[comment templates](../skills/pr-babysitting/references/comments.md) for the
detailed routes and evidence requirements.

## Hypothesis-driven debugging

The [`hypothesis-debugging`](../skills/hypothesis-debugging/SKILL.md) skill
plans a debugging investigation rather than performing it. It writes a
falsification plan and hands execution to a sub-agent, preferring `alchemist`.

Plans are written under `docs/debugging/`, which the skill creates when it is
missing. Each plan is named
`debugging-plan-<year>-<month>-<day>-<problem-slug>.md`: a four-digit year,
zero-padded month and day, then a lower-case, hyphen-separated slug naming the
problem under investigation. For example, a plan opened on 20 August 2026 for a
faulty ACP skill agent menu is
`debugging-plan-2026-08-20-acp-skill-agent-menu.md`.

The slug is required. The date alone sorts plans chronologically but leaves a
directory of indistinguishable filenames, so the slug is what makes a plan
identifiable without opening it. Earlier plans used an opaque
`debugging-plan-{timestamp}.md` name; see the
[migration guide](v0-2-0-migration-guide.md) for renaming them.

## VidaiMock

The [`vidai-mock`](../skills/vidai-mock/SKILL.md) skill covers VidaiMock, a
local mock server for LLM provider APIs. A single process serves
provider-shaped OpenAI, Anthropic, Gemini, Bedrock, and compatible endpoints on
port 8100 with no API key and no network access, because the bundled providers
and templates are compiled into the binary.

Use it for LLM integration tests that must exercise streaming, tool calls,
agentic loops, and failure handling without spending provider tokens. It
reproduces the parts of a real provider that tests depend on: time to first
token and token pacing, each provider's own streaming frame format, and chaos
injection that returns provider-shaped error envelopes so retry and fallback
logic engages the way it does in production.

Start it with `vidaimock --host 127.0.0.1`, confirm `GET /health` reports
`{"status":"ok"}`, then point the SDK under test at `http://localhost:8100/v1`.
The skill documents the critical path, the run modes, provider and template
configuration, the chaos controls, and the built-in diagnostic paths `/health`,
`/status`, and `/metrics`.

The skill targets `vidaimock` 0.5.0, and its commands were checked against that
release. It covers scripted scenario playback, for replaying exact streams and
faults, and request recording with `--seen`, for asserting what a client sent;
see the skill's
[scripted scenario playback](../skills/vidai-mock/SKILL.md#scripted-scenario-playback)
and
[request recording](../skills/vidai-mock/SKILL.md#asserting-what-the-mock-received)
sections. It ships from this repository, so `install-skills` delivers it with
the other skills and no separate skill checkout is needed. See the
[migration guide](v0-2-0-migration-guide.md) if an earlier deployment installed
the skill from its own repository.

The `get-ai-tooling` helper, which runs only when `WITH_AI_TOOLING` is set,
currently downloads v0.1.2, so a machine provisioned through the bootstrap runs
an older release than the skill documents and some documented commands and
flags may be unavailable.

If VidaiMock is already installed, check its path and version before upgrading.

```sh
command -v vidaimock
vidaimock --version
```

Check the effective Cargo install root in the environment and Cargo
configuration. Cargo uses `CARGO_INSTALL_ROOT`, then `install.root`, then
`$CARGO_HOME` (normally `~/.cargo`). It installs executables in
`<install-root>/bin`, normally `~/.cargo/bin`.

If the destination is free, run `cargo install vidaimock --version '=0.5.0'`.
If the destination already contains the bootstrap binary
(`~/.local/bin/vidaimock` when the root is `~/.local`) or another copy, choose
a fresh root. The following example assumes that `~/.local/vidaimock-0.5.0` is
unused.

```sh
cargo install vidaimock --version '=0.5.0' --root "$HOME/.local/vidaimock-0.5.0"
```

Use the chosen root for the remaining steps. Check
`<install-root>/bin/vidaimock --version` by absolute path. Run that executable
directly. To make it the default, prepend `<install-root>/bin` to `PATH` and
clear Bash's command cache with `hash -r`. Run both checks above to confirm the
shell selects the installed path and reports 0.5.0. Leave other copies in place.

### Validating the skill against the pinned release

On Linux x86-64, run `make vidaimock` once before `make ci`. This is the
suite's only networked step. It downloads the pinned VidaiMock 0.5.0 archive
(about 3 MB), verifies the archive and executable digests, and installs the
release under `~/.cache/vidaimock/0.5.0`. Set `VIDAI_MOCK_HOME` to change the
default root of `~/.cache/vidaimock`.

Run `make vidai-mock-check` to exercise the skill offline. This check also runs
as part of `make ci`. If the executable is missing or differs from the pin, the
check fails and reports how to repair the installation with `make vidaimock`.
The pinned release supports Linux x86-64 only. See the
[developers' guide](developers-guide.md#vidai-mock-skill-behavioural-suite) for
details.

## Nextest

The [`nextest`](../skills/nextest/SKILL.md) skill covers `cargo-nextest`, the
Rust test runner that executes each test in its own process. It is the runner
the Rust gates use, and the skill documents what that model changes: process
isolation, per-test parallelism, and the failures that only appear once tests
stop sharing one process.

Use it when a Rust test run needs more than `cargo test` offers — sharding a
suite across CI runners, archiving a build and running it elsewhere, retrying
flaky tests, capping hung tests with timeouts, serializing tests that contend
for a database through test groups, or assigning port numbers to tests from
their slot number. It also covers the integrations that hang off the runner:
Miri, `cargo llvm-cov`, `cargo-mutants`, and Criterion benchmarks.

The skill targets `cargo-nextest` 0.9.143, and its commands were checked
against that release. The `get-rust-tooling` bootstrap currently installs
0.9.133 with `cargo binstall` at the pinned `CARGO_NEXTEST_VERSION`, so
features the skill marks with a version — the `cargo nextest help` topics, the
config JSON schemas, `junit.report-skipped`, and the relaxed filterset parsing
— are newer than what an unmodified bootstrap provides. Raise that variable to
0.9.143 to use them.

It ships from this repository, so `install-skills` delivers it with the other
skills and no separate skill checkout is needed. See the
[migration guide](v0-2-0-migration-guide.md) if an earlier deployment installed
the skill from its own repository.

## Squash-restack boundaries

When a parent pull request is squash-merged, the child branch that was stacked
on it still carries the parent's original commits. Restacking the child onto
the new target requires an exclusive replay boundary (`OLD_BASE`): the last
commit the child inherited from the parent. `OLD_BASE` is **not** the target
merge-base, **not** the squash landing SHA, and **not** the apparent first
child commit — the graph's ordinary merge-base is only a topology fact, and the
squash commit is a landing record, not a boundary. Choosing the wrong boundary
either silently drops the first genuine child commit or replays already-landed
parent work back onto the target.

The [`rebase` skill](../skills/rebase/SKILL.md) and its
[squashed-parent reference](../skills/rebase/references/squashed-parent.md)
document how to establish this boundary and audit a replay against it. See also
the [Stacked pull requests](#stacked-pull-requests) and
[Entity-aware Git merges](#entity-aware-git-merges) sections above for the
surrounding stack and merge-driver context.

### Planning a restack

For a confirmed squash-merged parent with a known pull request identity, the
skill bundles a planner, `skills/rebase/scripts/plan_restack.py`. It is a
Cyclopts command-line tool run with `uv run`, and requires Python 3.13 or later
and an authenticated `gh`:

In the common case, no maintained `refs/stack-bases/<branch>` receipt exists
and the parent head is still inherited, so `--boundary-ref` is left off
entirely:

```bash
uv run skills/rebase/scripts/plan_restack.py . \
  --branch "$BRANCH" --target-ref "$TARGET_REF" \
  --parent-repository "$PARENT_REPOSITORY" --parent-pr "$PARENT_PR"
```

When a maintained `refs/stack-bases/<branch>` receipt exists, pass it via
`--boundary-ref`:

```bash
uv run skills/rebase/scripts/plan_restack.py . \
  --branch "$BRANCH" --target-ref "$TARGET_REF" \
  --parent-repository "$PARENT_REPOSITORY" --parent-pr "$PARENT_PR" \
  --boundary-ref "$BOUNDARY_REF"
```

The positional argument is the repository path (`.` for the current checkout).
`--boundary-ref` is optional: either pass it with a receipt's value, or leave
the whole flag off. An empty value is not the same as omitting it — the planner
rejects an empty `--boundary-ref` rather than treating it as absent.

The planner leaves branches, tracking refs, the index, and the working tree
unchanged: it never rebases, pushes, or prunes. Discovery does write one thing,
deliberately: it fetches the parent pull request's head into a private
`refs/agent-rebase/…` evidence ref, retained for later review and recovery. The
read path, `build_plan()`, performs no ref writes and no network access at all.

A successful run prints a JSON plan to standard output with
`status: review-required`, or `status: no-op-decision-required` when the
computed range is empty. That status is a request for human or agent review; it
is never authorization to replay. The plan carries `boundary_evidence` (the
provenance of the chosen `OLD_BASE`), `boundary_corroborated` (whether
preserved parent history proves the boundary), `evidence_ref` (the private
fetch ref), `commits` (the exact ordered commit list the plan proposes to
replay), and `rebase_argv` (the exact proposed rebase command). A blocked run
prints a `status: blocked` JSON object on standard error and exits with status
2; treat this, and any `gh` or fetch error, as a stop, not as a negative
ancestry result.

### What the operator still owns

The planner narrows the evidence gathering; it does not discharge review. The
operator (human or supervising agent) still owns:

- Confirming the parent relationship and that the parent pull request was
  actually squash-merged, not merged by another method.
- Judging the freshness of any boundary receipt and the ownership of each
  commit in the proposed range.
- Applying worktree, merge-driver and acceptance policy, including the
  [Weave driver-selection checks](../skills/weave-git-merge/SKILL.md) and the
  repository's formatting, lint, type and test gates, before and after replay.

### Do not use `gh stack sync --prune` for discovery

`gh stack sync --prune` must not be used as a way to discover the replay
boundary. It can rebase, push and prune branches — destroying recovery evidence
— before any proposed range has been reviewed. A clean `gh stack sync` exit is
a safety net against a diverged remote, not proof of replay ownership: it says
nothing about which commits each layer owns, so it cannot by itself confirm
that no inherited parent commit remains in a cascading rebase. Establish and
review the boundary evidence first.

### Host restriction

The bundled planner's fetch currently targets `github.com` explicitly, even
when the child branch lives in a fork. Other GitHub hosts (for example GitHub
Enterprise Server) are not supported by the planner and need the separately
documented recovery path in the
[squashed-parent reference](../skills/rebase/references/squashed-parent.md).

## Common settings

### `RUST_ENTRYPOINT_PHASE`

Default: `both`

Allowed values:

- `system`
- `home`
- `both`

Use this to select which bootstrap phase the `rust-entrypoint` wrapper runs. Use
`both` for ordinary setup, `system` for a fresh system layer, and `home` for
warm `$HOME` cache creation or refresh.

### `UBUNTU_APT_MIRROR`

Default: `http://mirror.math.princeton.edu/pub/ubuntu/`

The system phase writes an Ubuntu source definition that points at this mirror.
Set when a local, regional, private, or provider-managed Ubuntu mirror is
required.

```bash
UBUNTU_APT_MIRROR=http://archive.ubuntu.com/ubuntu/ \
  RUST_ENTRYPOINT_PHASE=system \
  bash rust-entrypoint
```

### `WITH_LETA_WORKSPACE_ADD`

Default: `1`

`get-github-tooling` installs `leta`. By default, it also runs:

```bash
leta workspace add .
```

Set `WITH_LETA_WORKSPACE_ADD=0` when creating a generic warm `$HOME` image or
when the current directory should not be registered as a `leta` workspace.

## Helper checkout settings

The home phase manages a sparse checkout of this repository. Other helper
scripts reuse the same checkout when these variables are exported.

- `HELPER_TOOLS_REPO_URL`
  - Default: `https://github.com/leynos/agent-helper-scripts.git`
  - Git repository to clone for helper scripts.
  - Set this to test a fork or mirror.
- `HELPER_TOOLS_REPO_BRANCH`
  - Default: `main`
  - Branch to fetch and reset the helper checkout to.
  - Set this to test branch-specific bootstrap changes.
- `HELPER_TOOLS_REPO_NAME`
  - Default: derived from `HELPER_TOOLS_REPO_URL`
  - Directory name used when `HELPER_TOOLS_REPO_DIR` is not set.
- `HELPER_TOOLS_REPO_DIR`
  - Default: `${HOME}/git/${HELPER_TOOLS_REPO_NAME}`
  - Managed helper checkout path.
  - Set when an isolated checkout is required.
- `REPO_DIR`
  - Default: `HELPER_TOOLS_REPO_DIR`, then
    `${HOME}/git/agent-helper-scripts`
  - Checkout used by `install-hooks` and `install-skills`.
  - Most users should leave this unset and configure
    `HELPER_TOOLS_REPO_DIR` instead.

Example:

```bash
export HELPER_TOOLS_REPO_BRANCH=my-feature-branch
export HELPER_TOOLS_REPO_DIR="$HOME/git/agent-helper-scripts"
bash rust-entrypoint
```

Use `main` for the published helper scripts, or replace it with a specific
helper branch when testing unpublished bootstrap changes.

## Feature toggles

### Repository and system toggles

- `WITH_ADD_REPOSITORIES`
  - Default: `1`
  - Runs `add-repositories` during the system phase.
  - Set to `0` when the image already has the required repositories.
- `INSTALL_GLOW`
  - Default: `0`
  - Adds the Charm repository and installs the APT `glow` package in the
    system phase.
- `WITH_MOLD_LD_OVERRIDE`
  - Default: `0`
  - Replaces `/usr/bin/ld` with a symlink to `/usr/bin/mold` when enabled.
  - This is a global linker change. Enable it only for images where that
    behaviour is intended.
- `WITH_TRACE`
  - Default: `0`
  - Enables Bash xtrace (`set -x`) in the deployment entrypoints and helper
    scripts.
  - Use for debugging bootstrap failures. Avoid enabling it in logs that may
    contain sensitive environment values.

### Tooling toggles

- `WITH_AI_TOOLING`
  - Default: `0`
  - Adds `get-ai-tooling` to the home-phase helper list.
- `WITH_VALE`
  - Default: `0`
  - Installs Vale through Bun in `get-markdown-tooling`.
- `WITH_LLVM_COV`
  - Default: `1`
  - Installs `cargo-llvm-cov` in `get-rust-tooling`.
- `WITH_WHITAKER`
  - Default: `0`
  - Installs Whitaker tooling in `get-rust-tooling`. The installer runs with
    `--no-source-fallback`, so a missing published lint library or Dylint tool
    fails the install instead of being compiled from source.
- `WITH_WHITAKER_EXPERIMENTAL`
  - Default: `0`
  - Installs experimental Whitaker pieces when Whitaker is enabled.
- `RUST_PRE_BUILD`
  - Default: `0`
  - Makes `rust-setup` run `cargo check --workspace --all-targets`.
  - Leave disabled when creating a generic warm `$HOME` cache.
- `RUST_ANALYZER_PRECHECK`
  - Default: `0`
  - Runs `rust-analyzer analysis-stats .` before the optional pre-build when
    `rust-analyzer` is available.

## Tool version settings

Use these variables to pin or override versions installed by the home phase:

- `VENDCURL_VERSION`
  - Default: `0.1.0`
  - Version installed with `uv tool install`.
- `RUST_CHANNEL`
  - Default: `stable`, unless `rust-toolchain.toml` declares a channel.
  - Rust toolchain installed by `rustup`.
- `CARGO_LLVM_COV_VERSION`
  - Default: `0.8.5`
  - Version of `cargo-llvm-cov`.
- `CARGO_NEXTEST_VERSION`
  - Default: `0.9.133`
  - Version of `cargo-nextest`.
- `KANI_VERIFIER_VERSION`
  - Default: `0.67.0`
  - Version of `kani-verifier`.
- `SCCACHE_VERSION`
  - Default: `0.14.0`
  - Version of `sccache` when `SCCACHE_BUCKET` is set.
- `WHITAKER_INSTALLER_VERSION`
  - Default: `0.2.9`
  - Version of `whitaker-installer`. Use 0.2.9 or later: older installers
    reject `--no-source-fallback`.
- `MDTABLEFIX_VERSION`
  - Default: `0.6.1`
  - Version of `mdtablefix`.
- `ACT_VERSION`
  - Default: `latest`
  - GitHub `act` release installed by `get-github-tooling`.
- `MERGIRAF_VERSION`
  - Default: `0.16.3`
  - Version of `mergiraf`.
- `DIFFTASTIC_VERSION`
  - Default: `0.68.0`
  - Version of `difftastic`.
- `LETA_VERSION`
  - Default: `0.13.0`
  - Version of `leta`.
- `ACTION_VALIDATOR_VERSION`
  - Default: `0.9.0`
  - Version of `action-validator`.
- `VK_VERSION`
  - Default: `0.5.0`
  - Version of `vk`.
- `CHECKMAKE_VERSION`
  - Default: `0.2.2`
  - Version of `checkmake`.

## Cache and cloud settings

### Cargo home

- `CARGO_HOME`
  - Default: `${HOME}/.cargo`
  - Cargo home directory used by Rust tooling and Kopia cache restore.

### Kopia cargo cache

Set `KOPIA_BUCKET` to enable Kopia-backed cargo cache restore and snapshot. The
system phase installs the `kopia` package when this is set. The home phase
connects to the repository, restores the cache, and snapshots it again after
tool installation.

- `KOPIA_BUCKET`
  - S3 bucket name.
- `KOPIA_CREATE`
  - Default: `0`
  - Set to `1` to create the Kopia repository before connecting.
- `KOPIA_ENDPOINT`
  - S3-compatible endpoint.
- `KOPIA_REGION`
  - S3 region.
- `AWS_ACCESS_KEY_ID`
  - Access key passed to Kopia.
- `AWS_SECRET_ACCESS_KEY`
  - Secret key passed to Kopia.

### `sccache`

Set `SCCACHE_BUCKET` to install and configure `sccache` for Rust builds.

- `SCCACHE_BUCKET`
  - Enables `sccache` setup.
- `SCCACHE_WEBDAV_ENDPOINT`
  - Optional WebDAV endpoint for `sccache`.
- `SCCACHE_VERSION`
  - Version of `sccache` to install.

## Installing sub-agents without Ansible

One command installs every managed sub-agent, and the scripts they run, for the
current user:

```bash
./install-sub-agents
```

It needs `uv` and network access, and `rust-entrypoint` runs it as part of the
home phase. It writes:

| CLI           | Destination                                                                   |
| ------------- | ----------------------------------------------------------------------------- |
| Claude Code   | `~/.claude/agents/<slug>.md`                                                  |
| Codex CLI     | `~/.codex/agents/<slug>.toml` and `[agents.<slug>]` in `~/.codex/config.toml` |
| Factory Droid | `~/.factory/droids/<slug>.md`                                                 |
| Antigravity   | `~/.gemini/config/agents/<slug>.md`                                           |
| Scripts       | `~/.local/bin/<name>`                                                         |

Claude Code and Codex receive an entry only when its provider block sets
`enabled: true`. Antigravity receives it unless `agy.enabled` is false, and
Factory Droid receives every entry. An entry with `state: absent` has its files
removed for the CLIs it is enabled for. Other files in those directories are
left alone, and a second run changes nothing.

A manifest script may not be named `claude`, `codegraph-mcp`, `codex`, `droid`,
`get-pr`, `get-project`, `markdownlint`, `mcp-context-pack`, `mdformat-all`,
`notdeadyet` or `playwright-mcp-podman`, whether it is installed or retired:
the playbook owns those executables, and the installer stops without writing
anything.

Antigravity agents are installed as subagents only, without a `tools` list, so
they are not offered as main agents. Entries that use `haiku` on Claude Code use
`flash` on Antigravity.

In `~/.codex/config.toml` the installer keeps the `[agents.<slug>]` entry of
each managed agent as the manifest describes it. It also adds
`suppress_unstable_features_warning = true`, the `child_agents_md`, `sqlite`,
`memories`, `js_repl` and `multi_agent` features, and `agents.max_threads` and
`agents.max_depth`, but only where a key is missing: an existing user-set value
wins, and is never changed. Everything else is preserved.

Releases before this one appended a block of these settings to the file, which
could leave it invalid. The installer removes a marked block whole. It removes
the older unmarked block only when the file does not parse and the block's
tables and values are as written, with no inline comment; comment lines are
kept. If the block contains local edits, merge or delete it by hand. If the
file is still not valid TOML, the installer stops without changing it or
installing any agent; repair the reported line and run it again.

If a Factory Droid file such as `~/.factory/droids/<slug>.md` is a symlink, the
installer stops before writing anything, because writing or removing the agent
would reach the file it points to. Replace the link with a file, or remove it.
For the other CLIs a link is replaced by a regular file, or removed, and its
target is left alone. A `~/.codex/config.toml` that is a symlink is different:
it is edited through the link, which is kept.

To install from a different manifest, set `INSTALL_SUB_AGENTS_MANIFEST` to its
path. Script sources are read from the `scripts` directory beside it.

Before writing anything, the installer stops if:

- the manifest writes a key twice in one mapping (overriding a merged `<<` value
  is allowed);
- a Codex agent's slug, or its name when it has no slug, is a setting of the
  `[agents]` table, such as `max_threads` or `max_depth`;
- a script's source, after following every link, is not a regular file inside
  the checkout (the directory holding `agents/`, or the manifest's own
  directory when the manifest is not in a directory named `agents`);
- a directory occupies a script's path; or
- a script to be installed has a path that is a link to a directory.

A link at the path of a script marked `absent` is removed and its target is
left alone.

## Sub-agent and context-pack settings

`install-sub-agents` also installs `mcp-context-pack` into the user
environment. These variables customize that installation:

- `CONTEXT_PACK_REPO`
  - Default: `AmirTlinov/mcp-context-pack`
  - GitHub repository that publishes `mcp-context-pack` releases.
- `CONTEXT_PACK_VERSION`
  - Default: `latest`
  - Release version to install.
- `CONTEXT_PACK_INSTALL_DIR`
  - Default: `${HOME}/.local/bin`
  - Directory that receives the `mcp-context-pack` binary.

## Sub-agent definitions

`agents/subagents.yml` is the provider-neutral manifest of the managed
sub-agent definitions (currently `wyvern`, `scribe`, `alchemist`, `scrutineer`,
`journeyman`, `artisan`, and `natural-philosopher`). Each entry carries a shared
`description` and `instructions` body plus per-provider blocks for Codex CLI,
Claude Code, goose, and Antigravity. Downstream provisioning tooling (for
example the dev-env-rocky `agent_tools` Ansible role) loads the manifest from a
checkout of this repository and renders each enabled provider's native
configuration file. The schema is documented in the manifest's header comment,
and the deployment contracts are pinned by `tests/test_subagent_definitions.py`
and `tests/test_natural_philosopher.py`.

For Codex, `journeyman` and `alchemist` use `gpt-6.1-sol` with medium reasoning;
`natural-philosopher` uses the same model with high reasoning.

For Claude Code, `wyvern`, `scribe`, `scrutineer`, and `artisan` use `haiku`;
`journeyman` and `alchemist` use `sonnet`; `natural-philosopher` uses `opus`.
Both `journeyman` and `artisan` set medium effort, while `natural-philosopher`
sets high effort. These settings match the VM's `~/.claude/agents/` definitions.

`natural-philosopher` designs evidence-led steps for one selected GIST idea and
its parent goal. Supply the relevant sources, existing IDs, constraints, owned
document paths, inquiry budget, and experiment permissions. It reads
`roadmap-doc`, returns hypotheses, coherent workstreams, evidence criteria, and
decision gates, and leaves approval to the parent. It may use bounded Wyvern
reconnaissance or explicitly authorized Alchemist experiments when the host
supports delegation. Without experiment authority it designs only; without
owned document paths it returns a report rather than editing files. See
[ADR 0004](adrs/adr-0004-natural-philosopher-for-evidence-led-step-design.md)
for the contracts, provider limits, and a worked example.

Each hypothesis carries its own verdict, which the report keeps separate from
its overall status. The diagram below traces one hypothesis from `untested`,
through a verdict and a decision gate, to the status the report returns.

```mermaid
stateDiagram-v2
    accTitle: Natural Philosopher hypothesis verdict and decision gate flow
    accDescr {
        Every hypothesis begins untested and takes one of three verdicts:
        not-falsified when the evidence does not falsify it, falsified when a
        falsification condition is met, or inconclusive when the evidence is
        insufficient or conflicting. Each verdict then reaches a decision
        gate. Not-falsified proceeds when the acceptance criteria are met.
        Falsified leads to revise when the preferred bet is defeated, or to
        stop when proceeding would change the mandate. Inconclusive leads to
        defer when bounded further inquiry is required, or to escalated when
        budget, authority, or scope is blocked. The proceed, revise, defer,
        and stop gates all return a report that is ready-for-review, because
        each one is a recommendation for the parent to weigh. Escalated is
        the report's other status, and the only one that does not carry a
        recommendation.
    }
    state "not-falsified" as not_falsified
    state "ready-for-review" as ready_for_review
    [*] --> untested
    untested --> not_falsified: evidence does not falsify
    untested --> falsified: falsification condition met
    untested --> inconclusive: evidence is insufficient or conflicting
    not_falsified --> proceed: acceptance criteria met
    falsified --> revise: preferred bet defeated
    inconclusive --> defer: bounded further inquiry required
    proceed --> ready_for_review
    revise --> ready_for_review
    defer --> ready_for_review
    falsified --> stop: proceeding would change the mandate
    stop --> ready_for_review
    inconclusive --> escalated: budget, authority, or scope blocked
```

*Hypothesis verdicts, the decision gate each one reaches, and the report status
that follows. A verdict describes one hypothesis; a status describes the whole
report.*

`scrutineer` monitors GitHub through the `scrutineer-*` scripts in
`agents/scripts`, which the manifest declares and provisioning installs to
`~/.local/bin`. They need `bash`, `gh`, `jq` and `timeout`, and each takes
`--help`. If one is missing, the agent reports `infrastructure-error` naming
the script and the install command `install-sub-agents`; it does not improvise
the procedure.

`scrutineer` runs a summoned assignment in up to three modes: the deterministic
local commit gates, an optional `coderabbit review --agent` pass run only when
explicitly requested, and GitHub Actions monitoring. A monitoring-only
assignment watches the requested runs without starting local gates or a new
review; those activities are reported as `not-requested` rather than passed or
silently skipped. A docs-only diff, where every changed path ends in `.md`,
scopes the gate set to `make markdownlint` and `make nixie`.

Every monitoring assignment runs its polls and waits in the foreground for the
duration of the active turn. Scrutineer does not leave detached watchers
running or treat a later background result as evidence. When requested, it can
also monitor reviews and checks already posted to a GitHub pull request. It
collects the required check states and the requested reviewers' submitted
reviews, binds reviews to the refreshed PR head, and preserves findings from
review comments and CodeRabbit's pre-merge report, including its failed,
warning and passed rows. Reviews on an older head are stale; resolved inline
threads are excluded, while unresolved threads and comments that cannot be tied
to the current head remain visible as unresolved or unverified evidence. A
failed CodeRabbit row remains a finding even if its outer GitHub check is
green. Monitoring is complete only when all required checks are terminal and
every expected reviewer has submitted a review on the current head; findings
can still prevent a clean verdict. If the observation deadline arrives first,
pending checks and missing current-head reviews are reported as incomplete,
never as clean.

For a github.com pull request, `scrutineer` first uses `vk watch` when it is
installed and set up (it is optional; the scrutineer checks `vk watch --help`
rather than the `vk` version). The watch reads as a GitHub App installation
and, with `--required`, waits for the complete set of required checks at the
pinned head. A passing result covers required checks only: it is not review
approval, and non-required checks and review threads are read separately. The
scrutineer gives the procedure the end of its observation budget, which sets
each watch's timeout, and reports incomplete evidence when no time is left.
Because `vk watch` pins only the head, a pass is checked once more against the
live head and base, and a change of either reports `superseded`. Exit 0 is a
verdict unless `evidence_complete` is false or, when present,
`requirements_complete` is false (that field appears only with `--required`).
The
[wait procedure](../skills/pr-babysitting/references/operations.md#prefer-vk-watch)
states the exit codes, and the
[vk users' guide](https://github.com/leynos/vk/blob/main/docs/users-guide.md#set-up-the-github-app)
describes the App set-up. On exit 5 with `no_required_checks`, the watch is
rerun once without `--required` before any fallback. On exit 2 with
`host_config_missing` (or another host configuration code), exit 3 or 5, the
scrutineer uses the fallbacks and never creates credentials itself. Without
`vk watch`, or on those exits, it prefers GitHub Event Streams for a
check-suite wait when `gh` is 2.105.0 or later, preview access is enabled, and
the runtime can run the joined foreground observer loop. It reconciles the live
PR head and complete check set on attach, reconnect, event, and independent
status checkpoints; a suite completion is a prompt to refresh, not a verdict
that all CI passed. It treats a listener timeout as an observation checkpoint
and an intentional terminal stop as a separate outcome. When the stream is
unavailable, a check or run is not represented in it, or the runtime cannot run
the joined observer loop, bounded polling remains the fallback: `gh run watch`
for Actions runs, and direct status reads for a pull request whose only
coverage is a commit status. For a pull request with both, the eligible stream
stays active while periodic reads cover the uncovered status. Stream
observations are retained as listener output and reconciliation snapshots in
the private evidence bundle, separate from run and attempt evidence.

The polling fallback correlates an explicit repository, expected commit SHA,
run ID and attempt; PR-head, synthetic-merge and post-merge integration
evidence are kept distinct, and the latest run on a branch is never substituted
for the assigned candidate. Candidates are resolved from the pull request's own
check links or from an exact commit; checks that are not Actions runs are
classified separately rather than passed to an Actions run watcher, though the
status-only loop and mixed-check refresh still observe their commit statuses.
Every candidate is verified before it is watched. A deadline bounds the watcher
itself, and reaching it stops only local observation: `scrutineer` never
reruns, cancels, dispatches, approves or merges, and it does not cancel hosted
runs when the deadline is reached. Only `status=completed` with
`conclusion=success` counts as success; pending, cancelled, skipped and neutral
states are preserved, and CLI, credential or API problems are reported as
`infrastructure-error` rather than as a workflow failure. Every observed run
and attempt contributes evidence to a private bundle under `/tmp`, alongside a
root `summary.md`: `watch.bound` for every bounded call. `watch.log` is present
when the watcher actually started; a new `run.json` is present only when the
latest snapshot read succeeded, and a failed snapshot writes
`run.snapshot.failed`. A call deferred by backoff has a deferral marker and
`watch.bound` but no new watcher output; that is distinct from a failed or
missing capture, which is recorded explicitly. Failed-step logs (`failed.log`)
are captured only for a run that reaches `status=completed` with a non-success
`conclusion`; a run still pending at the deadline is reported with the evidence
gathered so far and its last known status, treated as neither success nor
failure, and it has no failure-log artefact. When capture does not apply, the
bundle carries a short `failed-log.omitted` note recording the observed status
and conclusion, so a missing failure log is never ambiguous. Missing, expired
or inaccessible logs are reported explicitly, with the reason, rather than read
as success. `scrutineer` never edits tracked files.

`journeyman` delivers one full approved ExecPlan, or one named plateau of it,
end-to-end. It may delegate small, bounded, measurable, testable work items to
`artisan` agents.

`artisan` accepts exactly one bounded task packet. It cannot delegate and must
escalate incomplete packets or work outside the packet's scope.

Managed subagents receive the MCP servers provisioned by the parent agent
client. Every subagent's Claude allow-list includes CodeGraph; the `journeyman`
and `natural-philosopher` allow-lists also include Firecrawl and DeepWiki. Each
Claude `tools` list also includes an `mcp__<server>__*` pattern for every
server in its `mcpServers` list, matching the tool-use include patterns on
`rohga.df12.net`. These patterns admit the listed servers' tools alongside the
role's built-in tools. Codex subagent entries deliberately omit `mcp_servers`,
so Codex inherits the complete credentialed parent registry. Goose recipes omit
`extensions`, so goose inherits the parent's configured extensions. As a
result, Codex and goose may expose other parent MCPs to every role, while
Claude access stays limited to the listed allow-lists. Tool access never
expands the assignment's authority.

## OpenTofu helper settings

These variables apply when running `get-open-tofu-tooling` directly. That
helper is not part of the default `rust-entrypoint` helper list.

- `TFLINT_VERSION`
  - Default: `latest`
  - Version of `tflint`.
- `TFLINT_INSTALL_PATH`
  - Default: `/usr/local/bin`
  - Install path used by the upstream `tflint` installer.
- `CONFTEST_VERSION`
  - Default: `latest`
  - Version of `conftest`.

## Less common process settings

- `DEBIAN_FRONTEND`
  - Default: `noninteractive`
  - Exported by the bootstrap so APT does not prompt during unattended setup.
  - Most users should leave this unset.

Internal variables such as `SELECTED_TOOLS`, `PACKAGE_SCRIPTS`, and
`HELPER_TOOLS_SPARSE_PATHS` are implementation details. They are not stable
configuration points.

## Compiler progress with notdeadyet

Use `notdeadyet rustc ...` for standalone invocations. As jointly ratified in
[Buildlimits #139](https://github.com/leynos/buildlimits/issues/139), each
active pulse on standard error keeps the `[rustc-heartbeat]` prefix, crate
label and UTC timestamp. It adds whole elapsed seconds from a monotonic clock.
A pulse means the invocation is outstanding. It cannot establish admission,
queue position, cache outcome or resource ownership. Completion stops reporting
silently and preserves the command status.

Set `RUSTC_HEARTBEAT_SECS` to a positive finite number. The default and
fallback are 45 seconds. The interval is clamped to 0.1 through 86,400 seconds.
Standalone operation ignores Buildlimits interval settings. For example, with
`RUSTC_HEARTBEAT_SECS=0.1` and crate `shared_probe`, expect an active pulse
containing `still compiling` if the command lasts long enough. Missed pulses
are never replayed.

Standalone cache discovery and the `RUSTC_HEARTBEAT_VERBOSE` and
`RUSTC_HEARTBEAT_SCCACHE_STATS` diagnostics remain available. Verbose mode
reports the selected compiler chain and warns when a requested cache is
unavailable. The observer can still send that notice without a launch
timestamp, but it omits elapsed pulses in that case.

When another wrapper owns progress and cache selection, omit notdeadyet or set
`RUSTC_HEARTBEAT_OWNER=external` to pass through the original command and input
directly without starting a ticker or inserting sccache.

The standalone wrapper passes the original arguments and standard input to the
compiler. The compiler replaces the wrapper process, retaining its PID,
inherited file descriptors and signal delivery. An ignored signal lets the
compiler finish normally. Active reporting ends when the compiler exits. A
stalled diagnostic reader cannot hold compiler startup or keep the wrapper open
indefinitely. Optional cache statistics have a 0.2-second command budget and at
most a 0.3-second reporting wait after compiler completion. Their output may be
dropped. The observer uses its last confirmed wrapper sample as the elapsed
origin when it sees the wrapper before `exec`. If it first runs after `exec`,
it samples the clock after the first compiler image read; that late-observer
case omits time since the actual launch. Process-image reads and clock reads
cannot identify the exact `exec` instant between observations, so elapsed can
over- or undercount actual runtime when sampling is delayed. Later pulses
accumulate from the selected origin.

Standalone reporting requires Linux, GNU `timeout`, `/usr/bin/printf`,
`/bin/cat`, Python 3 with working `os.pidfd_open`, readable `/proc/self/fd` and
`/proc/uptime`, and access to the wrapper's process statistics in procfs. These
facilities let the observer close inherited jobserver and lease descriptors,
detect compiler launch and track completion without confusing the compiler with
a reused process ID. Elapsed time includes system suspend time.

If the observer cannot read the launch timestamp or three consecutive process
identity samples fail, it disables pulses for this invocation. With
`RUSTC_HEARTBEAT_VERBOSE=1` it reports
`launch sampling unavailable, progress pulses disabled` once. The compiler
continues without a progress estimate.

The compiler starts without waiting for the observer. If reporting is
unavailable, the compiler still runs with its original input and status. The
default stays quiet to keep optional diagnostics out of compiler output. Set
`RUSTC_HEARTBEAT_VERBOSE=1` for a best-effort warning when observer startup
fails or exceeds two seconds, the wrapper cannot sample its process identity,
the observer closes its output while the compiler is still running, an interval
falls back or is clamped, or statistics collection fails. When the wrapper
selects or bypasses a requested cache, the relay retains that decision for
verbose diagnostics even if the observer fails to start or the identity sample
fails. A stalled reader can cause these warnings to be dropped. Without GNU
`timeout` the wrapper omits even verbose warnings because it cannot bound their
delivery. The relay checks for compiler exit even after progress begins. A
timed-out line is dropped once. The relay still accepts later pulses if the
reader recovers. Other delivery errors stop the relay for this invocation
without stopping the compiler. The relay allows up to 400 ms for final
statistics after detecting exit. A missing pulse alone cannot establish
completion.

To compare standalone progress with an installed Buildlimits checkout, select
its virtual environment explicitly. This test imports its actual heartbeat
implementation and compares the shared active example, elapsed progression,
minimum interval and invalid-setting fallback. It adds no package dependency.

```bash
BUILDLIMITS_CONTRACT_PYTHON=/path/to/buildlimits/.venv/bin/python \
  uv run --group dev python -m pytest -q tests/test_notdeadyet_buildlimits_contract.py
```
