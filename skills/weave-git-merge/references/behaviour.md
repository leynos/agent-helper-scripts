# Weave merge behaviour

## Contents

- [Git driver contract](#git-driver-contract)
- [Resolution pipeline](#resolution-pipeline)
- [What resolves cleanly](#what-resolves-cleanly)
- [Known clean-exit corruption](#known-clean-exit-corruption)
- [Version changes since 0.5.1](#version-changes-since-051)
- [What remains conflicted](#what-remains-conflicted)
- [Fallbacks and limits](#fallbacks-and-limits)
- [Driver observability](#driver-observability)
- [Post-merge validation](#post-merge-validation)
- [Supported setup patterns](#supported-setup-patterns)
- [Estate baseline](#estate-baseline)

## Git driver contract

Setup records this command:

```text
weave-driver %O %A %B %L %P
```

Git supplies ancestor, current-side temporary path, other-side temporary path,
marker length, and logical repository path. The driver reads all three inputs,
uses `%P` to select a parser, and overwrites `%A`. This is true for both clean
and conflicted results. It then returns `0` for clean, `1` for unresolved, or
`2` for operational failure and binary input.

Version 0.3.6 records lifetime statistics on a best-effort basis; 0.5.x records
them only when `WEAVE_STATS=1` is set. Statistics and optional conflict-free
replicated data type (CRDT) recording never decide merge success.

From 0.5.x, exit `1` output carries a `refused_by:` comment inside each
enhanced marker box, naming the guard that declined to auto-merge. Since 0.6.0
the pointer to `weave explain <path>` for per-hunk detail and to `weave check`
for verification rides on the closing marker line of the first box, so
resolving that box removes it; before 0.6.0 it was a trailing comment line that
survived resolution (upstream commit `151e644`, first released in 0.6.0; the
`teach_on_marker` documentation in `conflict.rs` explains the move). Lines that
older drivers left behind stay in committed files until removed. That hint is
the whole findings channel; the `.weave-findings.json` sidecar is written only
with `WEAVE_FINDINGS=1`, and the per-entity audit sidecar only with `--audit` or
`WEAVE_AUDIT=1`.

The contract above describes what the driver reports, not what Git or an agent
may safely infer. A return code of `0` means the driver accepted the bytes it
wrote. It is not a semantic proof of the resulting file.

## Resolution pipeline

The engine applies these layers:

1. Preserve an input that already contains conflict markers and report a
   file-level conflict; nested three-way merging of pre-conflicted text is
   deliberately avoided.
2. Take identical sides, or take the side changed from an unchanged base.
3. Fall back when content is binary, over 1 MB, unsupported, unparsable,
   newly created differently on both sides with an empty base, or dominated by
   duplicate entity names.
4. Parse top-level semantic entities and match base-to-branch entities,
   including structural rename detection.
5. Resolve each entity independently, merge text between entities, and
   reconstruct using ours as the ordering skeleton.
6. Clean duplicate/blank-line artefacts and validate a clean, jointly modified
   result. Validation warnings can force a line-level retry when semantic
   reconstruction looks unsafe.

The core bridge is `entity_merge_with_registry`. In 0.3.6 the driver wraps it
in a five-second watchdog, configurable through `WEAVE_TIMEOUT`, and uses
`git merge-file` on timeout. Version 0.5.x removed the watchdog thread and the
`WEAVE_TIMEOUT` variable; `git merge-file` remains the line-level route, but
nothing falls back to it on elapsed time. Version 0.4.0 added statement and
expression-level merging inside one entity body; 0.6.0 withdrew it, so two
edits to one body now compose only at line granularity, as in Git. Some 0.3.6
conflicts therefore merge clean and some 0.5.x results now conflict.

## What resolves cleanly

Common clean cases include:

- only one branch changes, adds, or deletes an entity;
- both branches produce identical entity content;
- branches change different functions or top-level entities;
- branches change different members inside supported container entities;
- one branch changes only whitespace while the other changes content;
- compatible edits within one entity succeed through a three-way text merge;
- compatible decorator/annotation additions merge commutatively;
- many import additions and supported grouped or multiline imports merge
  commutatively;
- some structural renames are tracked so an entity is not emitted twice;
- since 0.6.0, edits to different neighbouring top-level statements, such as
  `A = 2` on one side and `B = 4` on the other, merge statement by statement;
- since 0.6.0, entries that two sides add to one collection merge as a union
  when its order carries no meaning: Go map and keyed struct literals, JS
  object literals and export lists, Python dicts with constant keys, switches
  that cannot fall through, distinctly named declarations, Go `const` blocks
  without `iota`, and list literals in test files. The `weave-set` attribute
  widens that set to containers a repository declares unordered;
- since 0.6.0, a deterministic rule can settle a file the entity merge refused
  when the two edits commute (agreement or subsumption, set union of import
  lines, or a layout-only side); the driver reports it as
  `weave: <path> settled by rule: ...`.

These are implementation strategies, not semantic proofs. Always compile or
test the result, then perform the target/branch audit in the main skill.

Neighbouring-statement composition and collection unions are the cases where
Weave now merges edits that Git would have conflicted on. They deserve the
literal and prose review in the main skill precisely because no conflict marks
the spot.

Do not generalize the import-addition case to import relocation. With
`weave-driver 0.3.6`, relocating symbols between modules while another branch
reorders the same top-level import block has produced duplicated, truncated,
non-parsing Python despite a clean exit. That combination is unsafe for
semantic reconstruction and belongs on the line-level-fallback path.

## Known clean-exit corruption

The following failures have been observed with `weave-driver 0.3.6`. They are
regression evidence for operator and agent policy; they do not establish that a
later version has the same defects.

### Python import relocation

A branch relocating symbols between modules while another branch reordered the
same top-level import block produced duplicated and truncated Python. The
driver returned `0`; the result did not parse. This is the original reason the
skill requires a parser or compiler after every replayed commit.

### Rust cfg-gated sibling replacement

During a rebase, a real test body in `tests/settings.rs` was silently replaced
by the stub body of its sibling test under the opposite `cfg`. Both merge
parents contained the real body, and the branch had not changed the file. The
result parsed, compiled, and passed the test suite because the substituted stub
was itself valid Rust and a valid test.

This is the critical counterexample to “compile after every replay is enough”.
Structural gates can detect malformed output; they cannot prove that a clean
semantic reconstruction retained the correct entity body. The post-operation
audit must therefore require files changed by the target but untouched by the
branch to remain byte-identical to the target, and must inspect unexplained
deletions in branch-touched files.

### Rust re-export duplication

`src/bootstrap/mod.rs` gained a second copy of a `pub use { ... }` block plus
two stray closing braces. The shape reproduced in both a rebase and a merge of
main into another branch. The compiler caught this corruption, so a per-replay
Rust structural gate remains valuable even though it is not sufficient for the
cfg-gated replacement above.

### Markdown doubled blank lines

Two Markdown guides acquired doubled blank lines. Markdownlint rule MD012
caught the damage. Formatting and linting are therefore useful post-merge
sensors, but a clean Markdown result cannot be inferred from the merge driver's
exit status.

Taken together, these incidents establish two independent requirements:

1. run a parser/compiler/formatter/linter tripwire during or immediately after
   replay; and
2. audit semantic preservation against the recorded target and original branch
   after the complete operation.

Neither requirement subsumes the other.

## Version changes since 0.5.1

Facts taken from the upstream changelog and sources at tag `v0.7.1`; none has
been replayed against the corruptions recorded above.

- **0.5.4** stopped the renderer dropping top-level text (statements, comments,
  strings) that every version agreed on, when one side deleted every entity in
  a file while another entity elsewhere survived. On 0.5.1 that text could
  vanish silently, which is why non-code and file-level content gets particular
  scrutiny.
- **0.6.0** made the driver fail closed. A clean exit now means the result
  passed the checks in `weave_core::verify`: no markers, no unanimously kept
  line lost, no line stated more often than applying both sides' edits to the
  base states it (so two sides that each add the same line may yield two
  copies, which the budget permits), no declaration stated more often than
  either side states it, no name used that an input bound and the result no
  longer binds, a result that parses when both sides do, a JSON, TOML, or YAML
  result that still loads without a key stated twice, and no `case` label or
  map key duplicated. A merge that fails a check falls back to Git's line
  merge, or to a single `unverified merge` conflict. Upstream notes to expect
  fewer clean merges than 0.5.4. It also added the closing-marker hint,
  neighbouring top-level statement composition, collection unions, rule-settled
  conflicts, an ARITY finding in `weave check`, rebase and cherry-pick scope
  for working-tree `weave check`, and entity-level `weave edit` with per-entity
  `--revert`.
- **0.6.2** made the CLI and MCP output clearer for agents, shared parses within
  one merge, and made repository-scope `weave check` faster with identical
  findings.
- **0.7.0** made entity region splitting lossless, so CRLF endings, a missing
  final newline, and entities sharing lines survive reconstruction, and it
  recognizes Unicode identifiers in binding analysis. Its sem-core upgrade also
  makes more definitions visible as entities in several languages, which can
  change what is merged as an entity rather than as text.
- **0.7.1** makes `weave edit` take a repository lock and refuse the edit when
  it cannot, so concurrent edits are not silently lost. Its changelog lists no
  change to the merge driver's decisions.

Weave's own verdicts remain narrow. Neither the driver's checks nor
`weave check` can tell that a literal, a pin, or a sentence has the wrong
value, so the main skill's review of non-code content and constants stays
mandatory at every version.

## What remains conflicted

Expect an entity-scoped or file-scoped conflict for:

- incompatible edits to the same entity after all inner strategies fail;
- modify/delete cases;
- different content added under the same new entity identity;
- both branches renaming the same base entity differently;
- rename-plus-modify cases that require human review;
- conflicting text between semantic entities;
- pre-existing markers in any input;
- any fallback merge that `git merge-file` or Diffy cannot resolve.

Container conflicts may be narrowed to an individual method or member. Common
prefix and suffix lines are emitted outside the marker. Enhanced Git-driver
markers annotate the entity and deletion side; standard `-l` mode includes a
diff3 base section.

## Fallbacks and limits

Unknown file types do not receive arbitrary 20-line “semantic” chunks; they go
straight to line-level merging. Code-like fallback text first tries separator
expansion plus Diffy, compares its conflict-marker count with `git merge-file`,
and keeps the result that is no worse by that measure.

Data formats and lock files skip separator expansion and use
`git merge-file --diff3` directly because expansion can worsen alignment. If
Git cannot be executed, the final fallback is Diffy. Routing such formats
through the driver can therefore add a process hop without necessarily adding
semantic merge value; attribute policy should be deliberate rather than a
blanket global default.

The driver rejects NUL-containing input before reaching the core fallback. This
produces exit `2`, allowing Git or the operator to handle the binary path
instead of accepting a text merge. Replacing the driver with `git merge-file`
changes that behaviour: the override hands the path to a line merge, which
searches only the first 8,000 bytes of each input for NUL and refuses a file
with one in that window (`Cannot merge binary files`) with a non-zero exit, so
Git reports a merge error rather than the ordinary binary conflict. A NUL
beyond that window is not detected, so the check cannot classify a large file.
For a path that may be binary, use the attribute-level route: the narrower
prefix leaves it to native Git, or a `-merge` rule selects Git's built-in
binary driver and leaves the conflict for the operator to resolve.

Validation is intended to send an unsafe clean reconstruction through the
line-level fallback. A successful driver exit is not proof that this happened:
version 0.3.6 has been observed returning `0` for both malformed reconstruction
and semantically wrong but valid Rust. Parse or compile intermediate results,
but always perform the semantic post-operation audit as well.

## Driver observability

Driver stderr is evidence and must be retained for agent-driven operations.
Version 0.3.6 has emitted summary lines of the form:

```text
weave: 5 entities auto-resolved (conflict confidence)
```

An auto-resolved count identifies reconstruction work that deserves inspection;
it is not a success certificate. Correlate these lines with the paths touched
by the operation and the post-operation audit.

Weave 0.5.x and later add two machine-parseable stderr channels with stable
prefixes, each followed by a single space:

- `weave-warning:` carries one JSON line per semantic warning. A merge can exit
  `0` and still emit these; upstream calls that "clean with warnings", and the
  exit code never changes because of them.
- `weave-event:` carries one JSON line per merge, for every outcome including
  exit `2`, when `WEAVE_EVENT=1` is set. The fields are described by
  `crates/weave-mcp/schema/weave-event.schema.json` upstream.

Preserve these lines with the operation receipt. The estate baseline sets
`WEAVE_EVENT=1` inside the registered driver command; where it is absent, use a
command-scoped environment override rather than exporting `WEAVE_EVENT` across
an agent session.

Record both binaries before relying on version-specific behaviour:

```text
weave --version
weave-driver --version
```

An unexpected CLI/driver mismatch is an environment finding. Do not assume the
CLI feature set from the driver's version or vice versa.

## Post-merge validation

A parser or compiler remains the first cheap detector for malformed clean
output. For a multi-commit rebase, put that detector first in the gate that the
skill's gated-rebase procedure runs, with its review stop, through
`git rebase --exec` after every replayed commit. For Rust, `rustfmt` provides a
parser-level tripwire while `cargo check --workspace` is the stronger
type-correctness gate when its cost is acceptable. Without a per-replay gate,
Git records a clean-exit corrupt replay as a rewritten commit and hands it to
the next replay as its current side.

That structural gate does not detect the cfg-gated sibling replacement above.
After the full operation, compare the pre-operation branch and target against
the resulting `HEAD`:

- a path changed by the target but untouched by the branch must be
  byte-identical to the target;
- every deletion against the target in a branch-touched path must be explained
  by the original branch intent or a named conflict-resolution decision;
- newly repeated multi-line blocks at `HEAD` that were not repeated at the
  target require inspection.

Weave 0.5.1 and later provide `weave check` in the expected estate baseline.
With no arguments it verifies the merged working tree and can detect leftover
markers, lines that both sides retained but the result lost, content stated
more often than either side supplied, and dangling references. It exits `0`
with nothing found and `1` with findings, in every mode; since 0.6.0 it exits
`2` when it could not verify (a Git failure, or a run outliving `--timeout`,
default 300 seconds).

Working-tree mode derives its three-way scope from Git state: `MERGE_HEAD` when
a merge is in progress, `REBASE_HEAD`, `CHERRY_PICK_HEAD`, or `REVERT_HEAD`
during those operations (since 0.6.0; in 0.5.1 these stops had no scope), or
the two parents when `HEAD` is a merge commit. For a replay the base is the
replayed commit's parent. A completed rebase leaves a single-parent `HEAD` and
no operation ref, and a rebase `--exec` step runs with none, so in those states
the command prints a sentence containing `NOTHING WAS CHECKED` and exits `0`.
Git can leave a stale `REBASE_HEAD` after a conflicted rebase completes, and
0.7.1 selects that ref without checking that a rebase is running. The command
then reports a rebase in progress over the commit the ref names: often zero
files and `NOTHING WAS VERIFIED` with exit `0`, but possibly a real scope, and
a clean verdict, about an obsolete operation. The phrase guard cannot catch the
second case, so the skill's wrapper also requires a rebase state directory
before it accepts a `REBASE_HEAD` scope, and fingerprints the repository state
around the checker. The upstream wording is explicit that the unchecked
sentences are not a clean bill of health. `--base`, `--ours`, and `--theirs`
select a cross-file binding pass between two revisions that emits findings
JSON; it compares three inputs rather than verifying the resolved tree being
accepted. No mode verifies a completed rebase.

The checker examines lost and duplicated lines, markers, and names. It does not
validate values, so an `OK` verdict for a Markdown, configuration, or constants
file says nothing about whether a literal is the right one.

The MCP server exposes the corresponding read-only `weave_check` tool. The
estate baseline does not provision `weave-mcp`. Use either interface when
supported, but retain the independent branch/target audit because tool
self-validation is not an independent semantic oracle.

## Supported setup patterns

Version 0.3.6 setup writes `merge=weave` for a hand-listed set of code and data
formats, including:

```text
ts tsx js mjs cjs jsx py go rs java c h cpp cc cxx hpp hh hxx rb cs php
swift ex exs sh f90 f95 f03 f08 xml plist svg csproj fsproj vbproj json
yaml yml toml md scala sc sbt kojo mill dart
```

Since 0.4.0 the list is derived from the parser registry rather than
hand-listed, covering 38 languages and formats, and it grows whenever a grammar
is added upstream. Four extensions that parse but merge worse than Git, `.hs`,
`.vue`, `.svelte`, and `.erb`, are declined at the source and are never
claimed. Trust `git check-attr merge -- path` for the current repository, and
add an explicit attribute rule only after confirming the installed Weave
version handles that format acceptably.

For unattended agents, a rule arriving from managed user-wide enrolment, or
from other global or clone-local ambient configuration, is not repository
consent for a long multi-commit replay. The main skill therefore defaults such
operations to built-in Git merging with `zdiff3`. A tracked `.gitattributes`
rule is an explicit repository opt-in and is respected for attended work or
when the task explicitly requests dogfooding. An unattended long rebase that
did not request dogfooding applies the command-scoped override before its first
attempt, not only after an authorized recovery: the override preserves the
tracked rule while replacing the driver for that replay. `core.attributesFile`
being absent from Git config means the default
`$XDG_CONFIG_HOME/git/attributes` or `$HOME/.config/git/attributes` path is
consulted, so an absent setting is not an absent rule.

## Estate baseline

The `dev-env-rocky` deployment, as of its September 2026 change "Pin Weave to
v0.5.1 and make merge-driver activation opt-in" and the later upgrade of that
pin to `v0.7.1`, defines the baseline the main skill assumes. That change's
repository-level-only activation clause is superseded by the later managed
user-wide enrolment decision recorded in dev-env-rocky ADR 011 and PR #231:

- `weave-cli` and `weave-driver` are installed from the upstream `v0.7.1` tag
  with `cargo install --git ... --tag v0.7.1 --locked --force` into the owner's
  `~/.cargo`. The CLI package installs the executable named `weave`.
- Provisioning verifies both canonical binary versions, probes
  `weave check --help`, and checks the versions resolved on the managed `PATH`
  with `~/.local/bin` ahead of `~/.cargo/bin`. A shadowing binary fails
  verification and is reported, not deleted.
- The September 2026 migration removed the legacy thirty-extension block from
  the global Git attributes file Git read at the time, delimited by
  `ANSIBLE MANAGED BLOCK - weave merge driver` markers. That removal was a
  one-time migration, not the current write policy: it cleaned historical lines
  in a custom `core.attributesFile` too, while a default-path file Git no
  longer read was inert and left alone. Other entries in the file, repository
  attributes, and unrelated custom attributes files still need inspection.
- Global Git configuration registers the driver with its path shell-quoted,
  and sets `merge.conflictStyle = zdiff3`. Registration does not activate the
  driver:

  ```text
  merge.weave.driver = WEAVE_EVENT=1 '<owner-home>/.cargo/bin/weave-driver' %O %A %B %L %P
  merge.conflictStyle = zdiff3
  ```

- Managed user-wide enrolment writes a marker-delimited block to the global
  Git attributes file that Git reads: `core.attributesFile` when set, otherwise
  `$XDG_CONFIG_HOME/git/attributes`, falling back to
  `~/.config/git/attributes`. When `core.attributesFile` names another file,
  enrolment targets that file; a default-path file Git no longer reads is inert
  and left alone, so its contents are not evidence of the current policy. The
  block selects `merge=weave` for `rs`, `py`, `ts`, and `tsx` by default.
  Provisioning owns only that block and refuses data, Markdown, and lock-file
  extensions user-wide: `csv`, `json`, `json5`, `jsonc`, `lock`, `markdown`,
  `md`, `mdx`, `toml`, `xml`, `yaml`, and `yml`. A repository may still enrol
  such paths through its own reviewed attributes, and a later global line that
  disables an enrolled type fails provisioning.
- The earlier per-repository-only activation policy is superseded: enrolment
  is now user-wide by default. Repository attributes take precedence over the
  global block, so a repository can bypass enrolment persistently.
  `*.rs !merge` in the clone's `info/attributes` makes the attribute
  unspecified for this clone only; because Git then consults `merge.default`,
  it bypasses Weave only when that setting does not name Weave. A bare
  `*.rs merge` rule selects Git's built-in text merge directly, unless a
  higher-precedence attribute source still selects Weave, and
  `git check-attr merge` reports `merge: set`; a `*.rs merge=text` rule in
  `.gitattributes` names the `text` driver instead, which Git resolves through
  custom drivers first, so a host `merge.text.*` section runs in its place, or
  aborts when the section has no driver command, and the form is safe only when
  that section is absent. Verify the effective value with
  `git check-attr merge`. A command-scoped `merge.weave.driver` override
  bypasses Weave for one unattended rebase without editing any attributes.
  `info/attributes` is not inside `.git` when the checkout is a linked
  worktree; resolve it with `git rev-parse --git-path info/attributes`, and
  note that every worktree of the clone shares it.
- A host must leave `merge.default` unset or set to something other than
  `weave`: `git check-attr` still reports `unspecified` for an unselected path,
  but Git consults that fallback and an unspecified path then runs Weave. Any
  `merge.text.*` key is also a host fault: the section registers a custom
  `text` driver that redirects every `merge=text` rule, and a section with only
  `merge.text.name` set aborts the selection with
  `custom merge driver text lacks command line`. Probe the whole section,
  treating its no-match exit status as the clean state and any other failure as
  a configuration read error.
- `weave setup --global` is prohibited. It writes user-wide attributes outside
  the managed block, claims nearly every extension the parser registry supports
  — the registry minus the extensions it declines at the source (`.hs`, `.vue`,
  `.erb`, and the `.svelte*` family) — including refused Markdown and data
  formats such as `*.md` and `*.csv` though not `.lock`, and rewrites user-wide
  Git configuration, which can replace the managed driver registration.
- Both per-repository setup scopes write `merge.weave.driver` to the
  repository's local Git config as the bare driver path plus `%O %A %B %L %P`,
  without `WEAVE_EVENT=1` and without quoting. Local config outranks the
  managed global registration for every Weave-selected path, so verify
  `git config --show-origin --get merge.weave.driver` after any setup, and
  reverse an unexpected local value with `weave unsetup`.
- Unattended long-lived branch rebases use Git's text merge unless dogfooding
  is explicitly requested. The sanctioned bypass for an opted-in repository is
  a command-scoped
  `-c merge.weave.driver='git merge-file --zdiff3
  --marker-size=%L %A %O %B' -c merge.weave.recursive=text`,
  repeated on each `--continue`.
- No `weave-mcp` server, `WEAVE_AUDIT`, or `WEAVE_FINDINGS` sidecar is
  enabled.

The pin is a containment change. The deployment does not claim that 0.7.1 fixes
the 0.3.6 corruptions recorded above, and they have not been replayed against
0.7.1. Whatever the version, a Weave-resolved result must pass the repository's
full commit gate and the review of non-code content and constants before it is
committed, continued, or pushed.
