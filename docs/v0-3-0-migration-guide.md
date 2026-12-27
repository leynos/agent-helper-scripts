# v0.3.0 Migration Guide (Unreleased)

This guide records migrations that change how the helper scripts and skills in
this repository behave, and what to do about work produced under the previous
behaviour. It documents changes staged for the next release and is not yet
published as a tagged version.

## notdeadyet progress follows the shared convention

Standalone `[rustc-heartbeat]` lines now include whole `elapsed=<N>s` values.
Allow this field in log parsers. `RUSTC_HEARTBEAT_SECS` accepts positive finite
values, clamps them to 0.1 through 86,400 seconds and defaults to 45 seconds
for absent or invalid input. When Buildlimits already owns progress and cache
selection, remove the nested wrapper or set `RUSTC_HEARTBEAT_OWNER=external` to
pass the command through unchanged. Standalone reporting requires Linux procfs,
Python 3 with pidfd support and GNU `timeout`. The compiler can continue
without diagnostics. Elapsed time starts from the last observed wrapper sample
or, if the observer first runs after `exec`, from a clock reading after its
first compiler image sample. Procfs and clock sampling cannot identify the exact
`exec` instant between observations, so elapsed can over- or undercount actual
runtime when sampling is delayed. Later pulses accumulate from the selected
origin. See the
[standalone progress guide](users-guide.md#compiler-progress-with-notdeadyet).

## TypeScript skills moved to a separate catalogue

The following skills have been removed from this repository and are now
maintained in
[`leynos/typescript-skill`](https://github.com/leynos/typescript-skill):

- `biome-typescript`
- `fast-check`
- `lemmascript`
- `zod4-typescript`

The helper repository's `install-skills` now installs the full TypeScript
catalogue, including `typescript-router`, alongside the Rust, Python and
ReScript catalogues.

Before rerunning the installer, inspect previous copies of the moved skills in
the skill roots your agents load. Back up any local customizations and remove
the old entries so files absent from the catalogue do not survive a directory
copy. For a symlink, remove the link itself. The installer prefers an existing
`~/.agents/skills` directory, falls back to `~/.codex/skills`, and also copies
to `~/.claude/skills`.

An existing catalogue checkout under `~/git` is moved to the default branch
that catalogue's remote currently advertises, including a checkout of another
branch that has no `origin/HEAD` reference or whose local `origin/HEAD` is
stale. The installer refuses to touch a checkout with uncommitted tracked
changes or commits that are neither on the remote default branch nor the tip of
a current remote branch, naming the path. Commit, push, or move that checkout
aside before rerunning the installer.

## ExecPlan implementation and PR delivery

The `sdlc-implementation` skill now implements an approved ExecPlan and hands
the candidate, delivery ledger, acceptance and validation evidence, pending
work, and mutation authority to `pr-babysitting`. Invoke the implementation
skill for the plan, then hand off to PR babysitting even when CI is red or the
PR is still a draft. `pr-babysitting` is the single owner of hosted CI, review
convergence, readiness, rebase, authorized merge, and post-merge integration.

Refresh the skills with `install-skills` before using the workflow. The managed
helper checkout now retains `agents/` alongside `skills/`, so workflow skills
can read `agents/subagents.yml`; agent definitions are not copied into user
skill directories. Existing skills-only sparse checkouts are updated by the
installer.

For implementation PRs, every applicable hosted assessment must clear before a
draft is marked ready: completeness/correctness against the whole approved
plan, proof-specific scrutiny of introduced or materially changed proofs, and,
for a PR derived from a GitHub issue, the original-issue assessment. An
already-ready PR stays ready when evidence is missing or invalidated, while
merge remains blocked until the applicable assessment clears.

A PR derived from a GitHub issue also needs a CodeRabbit assessment against the
original issue body and every issue comment that fed the requirements. It has no
`not applicable` route, and a reply that answers only part of that subject has
not cleared it. See the [users' guide](users-guide.md#execplan-implementation).

### Assessment verdicts bind to a revision

An ExecPlan-bound assessment verdict now counts for the accepted base/head
**and** the approved plan revision in force, and the substantive reply must
echo that revision. The revision half of that rule binds only an ExecPlan
assignment: a proof-only assignment with no ExecPlan keeps the base/head as its
whole candidate and asks for no revision echo, and the original-issue
assessment is bound to the base/head alone. Reassess work whose evidence
predates this change:

- A completeness verdict obtained against an earlier base/head does not cover a
  later push. Request a candidate-bound follow-up rather than transferring the
  old result.
- The original-issue assessment binds to the base/head only and names no plan
  revision. A newly approved revision does not renew it, while a changed
  base/head does. Before readiness, an in-flight issue-derived PR obtains a
  clear original-issue verdict for the published base/head; a verdict for an
  earlier candidate needs a candidate-bound follow-up.
- A changed candidate needs renewed coverage even when the plan revision is
  unchanged: a new commit, rebase or retarget moves the base/head, and the old
  verdict covered the one it inspected. An ExecPlan-bound verdict also stops
  counting when a newly approved plan revision replaces the one it inspected,
  even when no commit moved. In both cases, reassess against the revision in
  force.
- The completeness request covers the whole approved plan, so a message that
  reports remaining milestones as unimplemented work has not cleared it. Do not
  record those milestones as known limitations; they are in-scope work.
- A plan delivered as a managed stack gets no readiness exception for a lower
  layer. Record that layer's declared-subset verdict as evidence for its actual
  scope only, naming the layer's milestones, the `github-stacks` parent and the
  milestones remaining above it; the record never clears the gate. The
  whole-plan verdict is still required before any layer's transition, the layer
  carrying the plan's remainder still needs it, and a single PR that claims the
  whole plan but delivers part of it never qualifies.
- One undivided plan delivered as a stack has no readiness path: a lower layer
  cannot get a whole-plan verdict while upper layers hold the remainder, and
  every selected PR must be non-draft to merge. Approve one independently
  complete plan per layer, or deliver the undivided plan in a single PR.

See the [users' guide](users-guide.md#execplan-implementation) and the
[`sdlc-implementation`](../skills/sdlc-implementation/SKILL.md) and
[`pr-babysitting`](../skills/pr-babysitting/SKILL.md) skills for invocation,
assessment, and delivery details.

### `make ci` needs the pinned model checker

`make ci` now runs `make model-check`, which checks the readiness protocol of
`pr-babysitting` with a pinned FizzBee release. Run `make fizzbee` once before
`make ci`: it downloads and verifies the release. Without it, `make ci` fails at
`model-check` and names `make fizzbee`. The checker supports Linux on x86-64
only. See [model-checking targets](users-guide.md#model-checking-targets).

### `make ci` needs the pinned VidaiMock release

The pinned VidaiMock 0.5.0 installer supports Linux x86-64 only. Run
`make vidaimock` once to download and verify the release before running
`make ci`. The `make ci` sequence now includes `make vidai-mock-check`, which
runs the skill's behavioural suite offline and fails if the pinned binary is
missing or its digest differs. Run `make vidaimock` again to repair the
installation. The separate `make test` target still works without VidaiMock. See
[validating the skill against the pinned release](users-guide.md#validating-the-skill-against-the-pinned-release).

## ExecPlan authoring budgets and BDD suggestions

The `execplans` skill and its template now require independent code,
configuration and documentation change budgets, and suggest BDD features for
observable acceptance behaviour. Refresh the skills with `install-skills` to
pick up the revised guidance. Completed plans remain historical evidence and
need no retrospective edits.

- **Separate budgets.** A plan states separate limits for code, configuration
  and documentation changes, records the comparison base, counting commands and
  whether each limit measures net lines or churn, and applies explicit
  mixed-file and generated-file rules. ExecPlan files themselves, including the
  plan being added or updated, are excluded from every file and line count.
- **Surveyed estimates.** Initial budgets must follow a survey of existing
  code, comments and documentation, including the revision or decision history
  of comparable past ExecPlans whose budgets were increased multiple times.
  Historical increases inform the estimate; they do not authorize automatic
  budget expansion during execution.
- **Suggested BDD features.** Plans propose `Feature`/`Scenario` examples with
  `Given`, `When` and `Then` statements, a repository-relative feature path,
  and links to requirements, milestones and acceptance evidence. Where no BDD
  runner exists, the scenarios stay labelled as proposals with existing tests
  or manual checks named; a suggestion does not authorize a new framework or
  dependency.

See the [users' guide](users-guide.md#execplan-implementation) and the
[`execplans` skill](../skills/execplans/SKILL.md) for the full guidance.

## Claude subagent models and MCP access

The managed Claude definitions now match the VM's model and effort settings:
Wyvern, Scribe, Scrutineer, and Artisan use Haiku; Journeyman and Alchemist use
Sonnet; Natural Philosopher uses Opus with high effort. Every Claude tool
allow-list includes a wildcard pattern for each MCP server declared by that
agent. CodeGraph remains available to every managed subagent, while Firecrawl
and DeepWiki are available to Journeyman and Natural Philosopher for their
research work. The Natural Philosopher grant is recorded in
[ADR 0002](adrs/adr-0002-subagent-manifest-and-loader.md).

To apply these definitions to an existing installation, update the managed
helper checkout and re-run the downstream `agent_tools` Ansible role so it
renders the provider-native files from the updated manifest. Running
`install-skills` alone does not update agent definitions: it copies skills, not
those files. MCP servers and credentials continue to come from the parent agent
client; the new allow-list patterns do not configure servers or credentials.

## PR babysitting end states, review signals, and comment helper

`pr-babysitting` now defines when an assignment ends, reads CodeRabbit and
CodeScene from the signals they actually publish, and ships its comment helper
as a script. Refresh the skills with `install-skills` to pick up the changes.

- **End states.** Previously the skill ended at a merge or a blocked handoff,
  and bounded waits often ended an assignment early. It now keeps working until
  the PR reaches equilibrium, an authorized merge, or an intractable impasse,
  unless the assignment sets an earlier stopping point or deadline. Extra
  per-task instructions to "not end the turn" are no longer needed.
- **CodeRabbit.** Previously the skill watched for a CodeRabbit check run. It
  now reads the `CodeRabbit` commit status description and the summary issue
  comment, because the status is `success` even when a review was rate-limited,
  paused, or skipped. After every push it re-checks for a rate limit and queues
  at most one `comenq-coderabbit` request per rate-limited head.
- **CodeScene.** Previously only a failing quality gate triggered repair. Every
  outstanding issue now counts, including advisory findings in a passing check,
  `codescene-access[bot]` inline comments, and local `cs delta` warnings.
- **Unverified local CodeScene.** A local `cs` that is absent, fails, or cannot
  reach its licence service now blocks readiness instead of being treated as
  clean. The candidate's local delta is recorded as unverified, the gate stays
  open, and the PR stays in draft until a local result exists. A hosted green
  check is not a substitute: agents that previously relied on the hosted result
  when the CLI was unavailable now hold the PR in draft and name the missing
  tool. Provide a working `codescene-cli` installation and licence access, or
  expect readiness to wait on that source.
- **Comment helper.** The posting function embedded in `references/comments.md`
  is replaced by `skills/pr-babysitting/scripts/post-manual-comment.sh`. The
  token-pool format at `~/.local/share/github-tokens` is unchanged. The helper
  reads the lifecycle account from the stored `gh` login with `GH_TOKEN` and
  `GITHUB_TOKEN` removed; set `PR_BABYSITTING_LIFECYCLE_LOGIN` only where that
  account authenticates solely through an environment token. Callers that
  parsed its diagnostics should expect the new `lifecycle_identity` stage and
  `run_id` field.
- **Lifecycle identity.** `gh pr ready` and merges now run with `GH_TOKEN` and
  `GITHUB_TOKEN` removed, after confirming that the stored login is not a pool
  account. A host whose only lifecycle credential is an environment token must
  provide a stored `gh` login instead.
- **Default trust.** A candidate is trusted for host validation when the
  lifecycle account opened the PR, or the assignment names it, and the head
  branch lives in the base repository rather than a fork. Commits from the
  account's agents and repository automation keep that trust; a commit from any
  other author withdraws it until the assignment or the user extends trust.
  Forks and outside authors are checked through hosted CI and diff review
  instead of host gates, and that path is not an impasse. Signatures, push
  restrictions, publication records, and an isolated worker are not required,
  so agents no longer stop to ask for provenance evidence or a worker.

Host-wide agent instructions that require the lifecycle account for GitHub
operations should name the comment pool as an explicit exception; see the
[manual-comment identity contract](../skills/pr-babysitting/SKILL.md#manual-comment-identity-contract).

### Review index and source-linked responses

`pr-babysitting` and its handoffs now keep one published review index comment
on each PR and link standalone responses to the sources they answer. Refresh
the skills with `install-skills` to pick up the changes.

- **Published index.** Previously published dispositions lived across review
  replies and summary comments, and the local ledger was the only consolidated
  view. The workflow now maintains one PR issue comment marked
  `<!-- pr-review-index -->` with finding, disposition, evidence, and
  confirmation columns. Agents find an existing index by that marker or an
  agreed comment ID and update it in place instead of posting competing
  summaries. The skill ships `scripts/review_index.py` to perform the lookup
  and recovery mechanically from saved `gh api --paginate --slurp` output. See
  the
  [review index reference](../skills/pr-babysitting/references/review-index.md).
- **Scratch ledger.** The local delivery ledger remains a scratch sidecar
  outside the tracked diff. It records coordination, retained evidence, and
  unposted drafts. A lost ledger is rebuilt from GitHub objects and local
  execution records; findings with an unknown disposition stay unresolved, and
  an unsent draft stays pending rather than becoming published evidence.
- **Source-linked responses.** A standalone response to an earlier comment,
  review, or banner now starts with `In response to: <permalink>` for each
  source, preserves the exact GitHub URL type, and asks CodeRabbit for
  reciprocal source links, the reviewed candidate, and any items it could not
  reassess. A new question with no antecedent omits the header. See the
  [comment templates](../skills/pr-babysitting/references/comments.md#standalone-responses).
- **Readiness record.** The final merge-readiness comment links the index and
  states review coverage gaps, approved deferrals, and pending confirmations,
  so readers can navigate from finding to repair to confirmation without the
  agent's local files.

### Stale bases and newer lint suites

Two further `pr-babysitting` rules change what an assignment does when a hosted
run is red and when a newer lint suite reports code the PR did not change.
Refresh the skills with `install-skills` to pick up the changes.

- **Rebase a stale base before reading logs.** A red hosted run whose same
  commit passes the repository gates locally, on a branch behind its live
  target, is now rebased onto the target before the agent reads the failure
  logs, posts an investigation comment, or dispatches a repair. The rebased
  candidate is re-observed first, because a moved base can fail a check the
  branch does not fail on its own base. A green result, or a branch that
  already contains the target head, keeps the previous diagnosis path, and so
  does a red current candidate unless the failing gate reports only a newer
  suite's out-of-scope violation, which is classified as prerequisite work
  instead of investigated.
- **Newer lint suites are prerequisite work.** Violations a newer suite reports
  outside the PR's accepted scope — commonly in code the PR did not change —
  move into a prerequisite fix PR. The agent bases this PR on an existing fix
  PR that addresses them, or creates a new fix PR and retargets or restacks
  onto it. A violation the accepted scope covers stays in the feature diff even
  when the PR did not touch that file.
- **What to expect.** An existing fix PR is reused only as a plain base branch,
  because a PR can belong to only one stack and that fix PR may already be in
  one; only a newly created fix PR becomes a stack layer. A fix PR whose head
  lives in a fork is reached through a temporary branch in the base repository,
  deleted when the fix merges, or the fix waits until it lands. A managed stack
  moves onto the fix as a whole: each layer is replayed onto a temporary copy
  and validated, the stack is recreated with `gh stack` because its trunk is
  fixed at creation, and it is restacked onto the merged target afterwards.
  Recreating restarts the stack's merge-queue position and review state, and
  `gh stack unstack` cannot remove merged, merging, or queued PRs, so those
  states are reconciled first.

See the [users' guide](users-guide.md#what-to-expect) and the
[`pr-babysitting` rebase reference](../skills/pr-babysitting/references/rebase.md)
for the procedure.

## PR CI waits try `vk watch` first

`pr-babysitting`, `comenq-coderabbit` and the `scrutineer` agent now prefer
`vk watch` for a github.com pull-request CI wait when it is installed and set
up. It is optional: nothing changes on a host without it, because the Event
Streams and bounded polling paths below remain. On exit 2 with
`host_config_missing` (or another host configuration code), exit 3 or 5, the
scrutineer uses the fallbacks and never creates credentials itself. On exit 5
with `no_required_checks`, the watch is rerun once without `--required` before
any fallback. Test for it with `vk watch --help`, not by `vk` version. Set-up
is in
[the vk users' guide](https://github.com/leynos/vk/blob/main/docs/users-guide.md#set-up-the-github-app).
A passing `--required` watch covers required checks only, and exit 0 is a
verdict unless `evidence_complete` is false or, when present,
`requirements_complete` is false. Reinstall the agents and skills to pick up
the change.

## PR CI waits prefer GitHub Event Streams

`pr-babysitting` now selects a stream-first wait for hosted pull-request CI.
When the PR is on github.com, `gh` is 2.105.0 or later, Event Streams preview
access is enabled for the account, and the runtime can run the joined
foreground observer loop, the scrutineer runs `gh event listen` for
`com.github.pull_request.check_suite.status.changed.v1`. The observer
reconciles the live head and complete check set on every attach or reconnect
notice, every event, and each status checkpoint, treats exit 8 as an
observation checkpoint, and stops when every applicable check is terminal. It
reads the complete `statusCheckRollup`, not the deduplicated `gh pr checks`
view, and each bounded call writes its own `stream-call-*` evidence directory.
It never treats one suite event as proof that all CI passed.

`comenq-coderabbit` links to the same procedure but keeps the CodeRabbit commit
status, substantive replies, and queue delivery as separate evidence. A suite
event is not a completed review and authorizes no readiness, dispatch, or merge.

The bounded `gh run watch` fallback remains for standalone Actions runs,
exact-commit or post-merge jobs, older CLIs, non-github.com hosts, accounts
without preview access, runtimes that cannot run the joined observer loop, and
commit statuses the stream does not carry. A pull request with Actions checks
and an uncovered commit status keeps the stream for the Actions checks and
polls only that status; `gh run watch` remains the fallback for waits with no
eligible stream coverage. A status-only wait reads the PR rollup directly
rather than starting `gh run watch`; the watcher remains for Actions runs.
Refresh the skills with `install-skills`, and refresh the provider-native
Scrutineer definition through the downstream `agent_tools` role procedure
described above; `install-skills` alone leaves an existing definition
unchanged. No installer code or review-policy change is required. The readiness
model was re-checked against `PRR-DELIV-01` for the revised waiting section and
`make model-check` passes, so no model change is needed.

## Lody automation waits

`pr-babysitting` and `comenq-coderabbit` now prefer a Lody automation wait to a
long foreground poll when the session runs under Lody. Lody re-checks a
JavaScript predicate on the host after the agent's turn ends, survives a daemon
restart, and resumes the session as a new turn when the predicate holds. The
templates for the four waits that can outlast a turn live in
[waiting through Lody automation](../skills/pr-babysitting/references/lody-automation-waits.md):
a queued `comenq` request leaving the queue (`comenq isdone`, with a
`comenq list` fallback for an older `comenq` or `comenqd`, which exit `2` with
a message when asked for `isdone`), every CI check in the complete
`statusCheckRollup` becoming terminal with every expected check present,
CodeRabbit's formal review reaching a terminal status, and a reply to a posted
assessment question. A wait counts as monitoring only once registration has
returned a wait ID.

The `comenq` predicate treats exit `0` from `isdone` as posted or removed and
reads standard output to tell which, `1` as still queued, and `2` as unknown,
neither done nor not done. A posted comment is not a CodeRabbit review. To use
`isdone`, install a `comenq` and `comenqd` that have it, as comenq's
[v0.4.0 to v0.5.0 migration guide](https://github.com/leynos/comenq/blob/main/docs/migration-0.5.0.md)
describes, and restart the daemon.

The preference applies only when `LODY_SESSION_ID` is set or the
`lody_automation` tool is available. Without either, every procedure keeps its
foreground form unchanged, so a session outside Lody needs no migration.

The scrutineer cannot register a wait itself. When `LODY_SESSION_ID` is set and
a templated wait is still pending after one complete foreground round, it stops
polling and reports the status `lody-wait-proposed` with a ready-to-register
`register` command. The supervising agent registers it, ends its turn, and
dispatches the scrutineer again on the wake. The foreground round that precedes
it follows the order in
[PR CI waits try `vk watch` first](#pr-ci-waits-try-vk-watch-first): `vk watch`
when installed and set up, then GitHub Event Streams, then bounded polling. A
CI wait still pending after that round goes to the Lody wait, which reads `gh`
on the Lody host and does not need `vk watch`. Waits with no template, such as
a named Actions run, a post-merge job or a remote queue, stay foreground-only.

Refresh the skills with `install-skills`, and refresh the provider-native
Scrutineer definition with `install-sub-agents`; `install-skills` alone leaves
an existing definition without the `lody-wait-proposed` handoff. No
review-policy change is required. The decision is recorded in
[ADR 0008](adrs/adr-0008-lody-automation-waits-by-supervisor-handoff.md).

## Repository scratch sidecars

The `scratch` skill standardizes repository-specific experiments, recovery
artefacts, evidence and reproducible caches in a `<repository>.scratch`
sidecar. Linked Git worktrees remain in the separate `<repository>.worktrees`
sidecar; system temporary storage remains for short-lived process scratch. The
authoritative categories, `scratch.toml` contract, retention rules and cleanup
checks are in the
[scratch layout contract](../skills/scratch/references/layout.md).

### Migrating a flat projects directory

Inventory the projects directory and classify registered worktrees separately
from standalone repositories, directories, symlinks and files. Move related
scratch artefacts into a task directory under the matching category in
`<repository>.scratch` with `git scratch migrate` (or by hand, with a
`scratch.toml`, where the command is missing), and verify paths recorded in
patches, receipts and scripts. Keep registered worktrees under
`<repository>.worktrees`. Migration is not mandatory immediately when the
existing flat layout remains usable; migrate before cleanup or when adopting
the sidecar conventions.

## Shared spelling consumption

Moving from a vendored generator and phrase-check script to the pinned
`typos-config-builder gate` command.

### Previous model

A consumer vendored `scripts/generate_typos_config.py` alongside the
`typos_rollout*.py` modules, fetching `data/typos-oxendict-base.toml` from this
repository's `main`. The consumer tracked the generated `typos.toml` and ran
its own repository-local phrase-check script over Git-tracked text.

### New model

A consumer runs `typos-config-builder gate`, pinned to a released tag:

```bash
uvx --from "git+https://github.com/leynos/typos-config-builder.git@v0.1.3" \
  typos-config-builder gate
```

`gate` fetches the shared dictionary live from this repository's `main`, merges
the consumer's optional `typos.local.toml` overlay, rewrites `typos.toml` on
every run, runs the pinned `typos` binary, and enforces the shared phrase
corrections. The fetched dictionary is cached in ignored
`.typos-oxendict-base.toml`, with freshness metadata in
`.typos-oxendict-base.json`, so a valid cache still supports offline runs.

### Migrating an existing consumer

1. Delete the vendored generator and phrase-check scripts, and their tests.
2. Replace the repository's spelling Makefile targets with the single
   `gate` call.
3. Decide whether `typos.toml` stays tracked. Either untrack it — add it to
   `.gitignore` and run `git rm --cached typos.toml` — or keep it tracked only
   as a convenience snapshot that continuous integration never checks for
   drift. This repository (agent-helper-scripts) keeps it tracked because it
   curates the shared dictionary the snapshot is rendered from.
4. Add `.typos-oxendict-base.toml` and `.typos-oxendict-base.json` to
   `.gitignore`; `gate` writes both files as cache files, and neither is a
   policy source.
5. Run `gate` once to regenerate.

### Narrowed Tokio runtime spelling exception

The shared exception now covers complete Tokio main/test attributes within its
bounded spelling grammar, including the minimal
`#[tokio::main(flavor = "local")]` form for `main` only. The former bare-key
exemption is removed: runtime-key occurrences in ordinary source or prose, and
in non-Tokio APIs, can now fail spelling checks when consumers obtain the
updated live dictionary. Pinning the builder release does not freeze that
shared input.

Correct unintended spellings. For intentional fixed external API text, keep the
required API or wire spelling and add an exact or context-scoped exception to
the consumer's `typos.local.toml`; do not accept the word globally. Run the
consumer's gate to regenerate `typos.toml` and check the result; never edit the
generated file by hand. See the
[users' guide](users-guide.md#proposing-a-shared-word) for the bounded
exception and local-overlay policy.

### This repository

As of 2026-09-16 the generator is gone from here too. The
`scripts/typos_rollout*.py` modules and their tests are deleted, and
`make spelling` runs the pinned `gate` command against this checkout's own
`data/typos-oxendict-base.toml` with `--scope all`. A repository that copied
those scripts should migrate rather than keep a copy: nothing here maintains
them any longer.

`scripts/oxford_form_harvest_cli.py` remains, because proposing a new shared
word still starts from evidence. It is a curation tool for this repository, not
something a consumer runs.

### Backward compatibility

This rollout is staged, not complete. Migration order and status are tracked in
`docs/execplans/audit-missing-functionality.md` in
`leynos/typos-config-builder`. Until a repository migrates, it keeps its legacy
tooling, which receives dictionary updates but enforces no phrase corrections.

## Whitaker installs refuse source builds

`get-rust-tooling` installed `whitaker-installer` 0.2.6 when `WITH_WHITAKER`
was set. When a published lint library or Dylint tool archive was missing, that
installer compiled it from source, and the install succeeded slowly.

### New behaviour

The default is now 0.2.9, and the installer always runs with
`--no-source-fallback`. A missing published lint library or Dylint tool now
fails the Whitaker install. The script then prints its existing warning,
"Whitaker is not currently available in this environment", and the rest of the
bootstrap continues.

### Migrating

- If you set `WHITAKER_INSTALLER_VERSION`, set it to 0.2.9 or later, or unset
  it to take the default. Older installers reject `--no-source-fallback`, so an
  older pin always ends in the warning.
- If you relied on a source build, for example to try an unpublished lint
  change, run `whitaker-installer` yourself from a Whitaker checkout. This
  script no longer builds from source.

## Tag-pinned guide vendoring

A repository that carries a library's users' guide under `docs/` can now
generate that copy from the upstream repository at a released tag, instead of
copying it by hand or merging it from the library. The converter lives in this
repository as `scripts/vendor_tagged_guides_cli.py`.

### Migrating

If the copy is a verbatim snapshot of an upstream guide:

1. Check out the upstream repository at the tag to pin.
2. From the repository root, run the converter against that checkout, mapping
   each upstream file to the name that `docs/` uses. The invocation and the
   exact note are documented in the
   [users' guide](users-guide.md#vendoring-a-guide-from-the-command-line); the
   [library README](../documentation-library/README.md#importing-a-guide-at-a-pinned-tag)
   states the hand-edit policy.
3. Commit the generated file. Do not edit it by hand afterwards. To refresh
   it, check out the upstream repository at the new tag and rerun the converter
   with that `--tag`; the converter does not verify the checkout against it.

A copy that carries repository-specific notes is not a verbatim import and
should not be converted, because conversion replaces those notes. Keep such a
document as repository-owned, or move its local notes elsewhere and vendor the
upstream text separately, as the library README describes. The converter also
refuses a source that already carries the canonical note outside protected
text, so a previously vendored file cannot serve as input. Repositories that
refresh by merging the library edition are unaffected by this change.

## ADR serial namespace sweep

`adr-serial-sweep` is a new read-only, repository-agnostic command that reports
collisions between canonical ADR paths across every visible local and
remote-tracking ref. The helper bootstrap installs it at
`~/.local/bin/adr-serial-sweep` as a symlink into the managed checkout and
warms its Python 3.14 dependency environment, so a later offline invocation can
reuse the cache.

Refresh the refs and run the sweep from the repository being checked. A remote
with `remote.<name>.skipFetchAll=true` needs an explicit
`git fetch --prune <name>`, and the sweep reads only `refs/heads/` and
`refs/remotes/`:

<!-- tested-example: adr-serial-sweep-migration -->
```bash
git fetch --all --prune &&
adr-serial-sweep --repository .
```

Exit status `0` means the visible namespace is clean, `1` means at least one
serial is held by two or more distinct paths, and `2` means the scan was
incomplete or a Git command failed. The command is a contributor-side
pre-publication gate, not a CI job. See the
[users' guide](users-guide.md#adr-serial-namespace-sweep) for output, the
visibility limits, and the tie-break.

## Weave managed user-wide enrolment

The `dev-env-rocky` deployment now enrols Weave user-wide, superseding the
repository-only activation described under
[Weave v0.5.1 opt-in baseline](v0-2-0-migration-guide.md#weave-v051-opt-in-baseline)
in the previous guide. The `weave-git-merge` skill and both guides record the
new baseline.

### Previous model

The driver was registered globally and a repository selected it only through
its own reviewed attributes, such as `src/*.rs merge=weave`.

### New model

Driver registration still defines `merge.weave` and does not select it. A
managed, marker-delimited block in the global attributes file Git reads now
selects `merge=weave` for `rs`, `py`, `ts`, and `tsx` by default. Provisioning
owns only that block and refuses data, Markdown, and lock-file extensions
user-wide. The deployment also leaves `merge.default` unset and configures no
`merge.text.driver`.

### Migrating

- Expect `git check-attr merge` to report `merge: weave` for enrolled paths in
  a repository without its own attributes. That selection is ambient, not
  repository consent for an unattended multi-commit replay.
- Keep bypassing Weave for unattended long-lived branch rebases. The
  command-scoped
  `-c merge.weave.driver='git merge-file --zdiff3 --marker-size=%L %A %O %B'
  -c merge.weave.recursive=text`
  override replaces the driver without editing any attribute file, and must be
  repeated on every `--continue` and any authorized `--skip`.
- To bypass Weave persistently in one clone, prefer a bare `merge` rule in the
  clone's `info/attributes`, resolved with
  `git rev-parse --git-path info/attributes`. A `!merge` rule still leaves the
  path to `merge.default`, and `merge=text` still resolves a host custom
  `merge.text.driver` first.
- Check `merge.default` and `merge.text.driver` on a host before relying on
  either bypass. Neither setting is present on a reconciled host.
- Do not run `weave setup --global`. Managed provisioning owns user-wide
  enrolment, and the command writes outside the managed block.

## Weave v0.7.1 baseline and gated merges

The `weave-git-merge` skill now assumes Weave `v0.7.1`, replacing the `v0.5.1`
baseline, and makes a full commit gate and a resolved-diff review mandatory for
every Weave-resolved merge, rebase, or cherry-pick. The baseline depends on the
matching `dev-env-rocky` deployment in
[dev-env-rocky#469](https://github.com/leynos/dev-env-rocky/pull/469); the two
changes take effect together. The procedures live in the
[skill](../skills/weave-git-merge/SKILL.md), and the operator summary in the
[users' guide](users-guide.md#entity-aware-git-merges).

### Previous model

- Weave `v0.5.1` was the expected installed version.
- A clean Weave result could be committed, continued, or pushed once a parser
  or structural check passed, and a multi-commit rebase guarded each replay
  with a bare `git rebase --exec` check on the real branch.
- `weave check` output that verified nothing was not treated specially.
- The skill named `weave unsetup` to remove repository configuration.

### New model

- Both binaries must report `0.7.1`, from the versions resolved on `PATH`.
- Every Weave-resolved result passes the repository's full commit gate, and
  its author reviews the resolved diff, with particular scrutiny for non-code
  content and for constants and literals, before it is committed, continued, or
  pushed.
- Merges and cherry-picks run with `--no-commit`. The gate runs over exactly
  the staged result, in a throwaway linked worktree checked out from a
  temporary commit of the index, and a gate that rewrites a tracked file fails.
- A rebase replays on a detached `HEAD` with
  `--onto "$TARGET" "$BRANCH_BASE"`, `--no-update-refs`, and an `--exec` step
  that runs the gate and then stops for a line-numbered review of every replay.
  The branch moves only through a compare-and-swap `git update-ref`, after a
  ledger shows every replayed commit passed the gate and reached its review
  stop.
- The `weave check` wrapper takes its operation-state fingerprint before any
  scope decision, rejects a stale `REBASE_HEAD`, discards a verdict when the
  operation changes during the check, and records `NOTHING WAS CHECKED` or
  `NOTHING WAS VERIFIED` as unchecked rather than clean, even though Weave exits
  `0` for them.
- `weave setup --off` removes repository configuration; the hidden
  `weave unsetup` still answers.

### Migrating

- Deploy [dev-env-rocky#469](https://github.com/leynos/dev-env-rocky/pull/469)
  before relying on the skill, and confirm `weave --version` and
  `weave-driver --version` both report `0.7.1`.
- Treat work produced under the previous procedure that has not yet been
  pushed as unreviewed: run the full commit gate over it and review its
  resolved diff as the skill's "Scrutinize non-code content and constants"
  section describes before pushing.
- For a branch rebased under the previous procedure, compare the branch's own
  change with what landed on the target, using the skill's `changed_lines`
  comparison and `git range-diff`, and gate each replayed commit before
  publishing it.
- Re-run `weave check` through the documented wrapper for any operation whose
  earlier verdict read `NOTHING WAS VERIFIED`, and record that verdict as
  unchecked.
- Replace `weave unsetup` with `weave setup --off` in local notes and scripts.

## The vidai-mock skill targets VidaiMock 0.5.0

The [`vidai-mock`](../skills/vidai-mock/SKILL.md) skill previously targeted
VidaiMock 0.3.1. It now targets 0.5.0 and documents scripted scenario playback,
added in VidaiMock 0.4.0, and request recording with `--seen`, which needs
0.5.0.

### Migrating

- Run `install-skills` to refresh the deployed skill.
- If VidaiMock is already installed, check its path and version before
  upgrading to 0.5.0 for scenario playback or `--seen`. Run
  `command -v vidaimock` and `vidaimock --version`. The bootstrap helper
  `get-ai-tooling` still downloads v0.1.2 into `~/.local/bin`.
- Check Cargo's install root. In order of precedence, Cargo uses
  `CARGO_INSTALL_ROOT`, the `install.root` configuration key or `$CARGO_HOME`
  (normally `~/.cargo`). If `<install-root>/bin/vidaimock` is free, run
  `cargo install vidaimock --version '=0.5.0'`. If it already contains the
  bootstrap binary or another copy, select a fresh root with `--root` as in the
  [users' guide](users-guide.md#vidaimock).
  Leave existing copies in place.
- Verify `<install-root>/bin/vidaimock --version` by absolute path under the
  chosen root. Use that path directly. To change the default, prepend
  `<install-root>/bin` to `PATH` and run `hash -r` in Bash. Repeat
  `command -v vidaimock` and `vidaimock --version` to confirm the installed
  path and version 0.5.0.

## Firecrawl research routing and Alexandria approval

The [`firecrawl-mcp`](../skills/firecrawl-mcp/SKILL.md) skill previously pinned
its examples to one hosted profile and listed the tools of each profile. It now
targets Firecrawl MCP 3.46.0 and asks the agent to check the connected tool
list and input schemas.

- Academic questions go to the Research Index, implementation history to the
  Developer Index, and structured provider records to Alexandria.
- The agent asks for approval before an Alexandria search exceeds 10 credits,
  or when its cost cannot be bounded. The total covers batches, retries and
  follow-up calls.
- The rule is an instruction to the agent. It does not configure a billing
  limit on the account.
- `sources` examples for `firecrawl_search` use strings such as `["web"]`.
  Version 3.46.0 accepts strings or objects with a `type` field.
- The documented category filters are `developer`, `gov`, `research` and `pdf`.
  The skill no longer documents the `github` category; use `developer` instead.

### Migrating

- Run `install-skills` to refresh the deployed skill.
- Reconnect the MCP client to refresh its tool list after a server upgrade.
- Check the live schema before passing `sources` as strings to an older server,
  which may require objects.
- Replace the `github` category in saved prompts and scripts.

## `install-sub-agents` installs every managed agent

`install-sub-agents` now renders all of `agents/subagents.yml` for Claude Code,
Codex CLI, Factory Droid and Antigravity, instead of writing `wyvern` and
`scribe` for Codex from its own copies. See
[Installing sub-agents without Ansible](users-guide.md#installing-sub-agents-without-ansible).

Run it again after updating. Before doing so, note that:

- files named after managed agents in the four destinations are overwritten, so
  move any local edits to a differently named file;
- the block between the `agent-helper-scripts sub-agent config` sentinels in
  `~/.codex/config.toml` is removed, including anything added or edited inside
  it, and its default settings are added to the file's own tables;
- user-set Codex settings outside that block are no longer overwritten,
  including `suppress_unstable_features_warning`, the feature flags and the
  `agents` limits; a default is added only where a key is missing. The
  `[agents.<slug>]` entries of managed agents are still enforced;
- a `config.toml` that is otherwise invalid TOML, for example with a repeated
  table, now stops the installer, where it was previously appended to;
- `uv` is required.

## The scrutineer runs installed scripts

The `scrutineer` agent no longer carries its monitoring procedures as shell in
its instructions, and the `vk watch` wait is no longer a block to copy from the
`pr-babysitting` operations reference. They are the `scrutineer-*` scripts under
`agents/scripts`, declared under `agent_tools_subagent_scripts` in
`agents/subagents.yml`. Evidence file names and contents are unchanged, except
that each `watch-call-*` directory also holds `call.deadline` and a
review-thread collection writes its own `review-threads-*` directory. A missing
or malformed base or deadline now makes `scrutineer-vk-watch` exit 2 naming the
option, where the published block reported `vk_outcome=bad-input`.

Some outcomes change where the embedded shell could report a finding it had not
made:

- `scrutineer-verify-run` reports `run-unread`, not `sha-mismatch`, when the run
  cannot be read.
- The run resolvers, the first verification read and the failed-log download
  are bounded. A read that fails or times out is reported as
  `resolution=incomplete`, `run-unread` or `failed-log.incomplete`, not as an
  empty answer. A recheck reply without an attempt number writes
  `verification.incomplete`.
- `scrutineer-verify-run --attempt-root` creates the `run-<id>-attempt-<n>`
  directory itself, after the read that names the attempt.
- `scrutineer-failed-log` requests nothing once its call deadline has passed.
- `scrutineer-review-threads` reports an incomplete collection when a thread
  does not say whether it is resolved.

### Migrating

Install the scripts together with the agent definition, with
`install-sub-agents` or through the provisioning role that reads the manifest.
A definition installed without them reports `infrastructure-error` for every
monitoring assignment. The decision is recorded in
[ADR 0010](adrs/adr-0010-scrutineer-procedures-ship-as-scripts.md).
