# Documentation style guide

This guide outlines conventions for authoring documentation for software
created by df12 Productions. Apply these rules to keep documentation clear,
consistent, and easy to maintain across projects.

## Spelling

- Use British English based on the
  [Oxford English Dictionary](https://public.oed.com/) locale `en-GB-oxendict`,
  which denotes English for the Great Britain market in the Oxford style:
  - suffix -ize in words like _realize_ and _organization_ instead of
     -ise endings,
  - suffix ‑lyse in words not traced to the Greek ‑izo, ‑izein suffixes,
     such as _analyse_, _paralyse_ and _catalyse_,
  - suffix -our in words such as _colour_, _behaviour_ and _neighbour_,
  - suffix -re in words such as _calibre_, _centre_ and _fibre_,
  - double "l" in words such as _cancelled_, _counsellor_ and _cruellest_,
  - maintain the "e" in words such as _likeable_, _liveable_ and _rateable_,
  - suffix -ogue in words such as _analogue_ and _catalogue_,
  - and so forth.
- The words **"outwith"** and **"caveat"** are acceptable.
- Keep United States (US) spelling when used in an API, for example, `color`.
  Wrap such API names in backticks: the spelling gate ignores backticked spans,
  so quoting an identifier both documents its origin and exempts it from the
  Oxford-spelling check.
- The project uses the filename `LICENSE` for community consistency.
- Markdown prose is checked against this spelling policy with
  [`typos`](https://github.com/crate-ci/typos).

## Punctuation and grammar

- Use the Oxford comma: "ships, planes, and hovercraft" where it aids
  comprehension.
- Company names are treated as collective nouns: "df12 Productions are
  releasing an update".
- Avoid first and second person personal pronouns outside the `README.md`
  file.

## Headings

- Write headings in sentence case: capitalize only the first word and any
  proper nouns, acronyms, or other words that are always capitalized, for
  example `Context and problem statement` and `RFC number`.
- Treat a bold label in a list of required or conditional sections as a
  heading for this rule because readers write it as the section heading. Spell
  it in sentence case and match the corresponding template heading.
- Where such a label offers alternatives separated by a slash, for example
  `Proposed design / proposed change`, treat the whole label as one heading.
  Capitalize only its first word and any proper nouns or acronyms, and use one
  alternative consistently within the document.
- Labels that describe a metadata field or give guidance rather than name a
  heading, such as `Title` or `Opening section`, are prose and are exempt from
  this rule.
- Use Markdown headings (`#`, `##`, `###`, and so on) in order without skipping
  levels.

## Markdown rules

- Follow [markdownlint](https://github.com/DavidAnson/markdownlint)
  recommendations[^1].
- Provide code blocks and lists using standard Markdown syntax.
- Always provide a language identifier for fenced code blocks; use `plaintext`
  for non-code text.
- Use `-` as the first level bullet and renumber lists when items change.
- Prefer inline links using `[text](url)` or angle brackets around the URL.
- Ensure blank lines before and after bulleted lists and fenced blocks.
- Ensure tables have a delimiter line below the header row.

## Expanding acronyms

- Expand any uncommon acronym on first use, for example, Continuous Integration
  (CI).

## Formatting

- Wrap paragraphs at 80 columns.
- Wrap code at 120 columns.
- Do not wrap tables.
- Use GitHub-flavoured numeric footnotes referenced as `[^1]`.
- Footnotes must be numbered in order of appearance in the document.
- Exception: roadmap-shaped Markdown processed by the `mapsplice` tool must
  cite references with inline links instead of footnotes, because the
  `mapsplice` roadmap grammar rejects footnote references.
- Caption every table, and caption every diagram.

## Standard document types

Repositories that adopt this documentation style should keep a small set of
high-value documents with clearly separated audiences and responsibilities.
These document types are complementary: the contents file helps readers find
material, the user's guide explains how to use the project, the developer's
guide explains how to work on the project, the migration guide carries a reader
across one release boundary, the design document explains why the system is
shaped the way it is, and the repository layout document explains where
important things live. For discoverability, use canonical filenames unless a
stronger repository-specific constraint applies: `docs/contents.md`,
`docs/users-guide.md`, `docs/developers-guide.md`, `docs/repository-layout.md`,
and `docs/documentation-style-guide.md`, plus a primary design document under
`docs/*-design.md`, for example `docs/query-planner-design.md`, and one
migration guide per release that changes observable behaviour.

### Contents file

Use a dedicated contents file, typically `docs/contents.md`, as the index for
the documentation set.

- Make the document title explicit, for example `# Documentation contents`.
- Begin with the contents file linking to itself so readers can confirm they
  are at the index.
- List each document exactly once with an inline link and a short descriptive
  phrase explaining why someone would open it.
- Group related material together, such as decision records, reference
  documents, guides, and plan directories.
- Keep the descriptions audience-focused. Explain the purpose of the document,
  not merely its filename.
- Prefer stable ordering so repeated readers can scan predictably. Grouping by
  topic is usually better than strict alphabetic ordering.
- When listing a directory, add one nested level only where it materially
  improves navigation, for example to enumerate execution plans beneath an
  `execplans/` entry.
- Update the contents file whenever a document is added, renamed, or removed.

### User's guide

Use the user's guide, canonically `docs/users-guide.md`, for readers who need
to apply the project rather than modify its internals. In a library, this means
consumers of the application programming interface (API). In an application,
this means operators, end users, or integrators.

- Open with one short paragraph that states the audience and scope.
- Organize the guide around user-facing tasks, concepts, and guarantees rather
  than internal module boundaries.
- Introduce the primary workflow early, with a minimal working example that a
  reader can adapt immediately.
- Put public-facing reference material here when users need it to succeed, for
  example CLI usage, configuration keys, file-format rules, or API surface
  summaries.
- Present rules, constraints, defaults, and error behaviour near the feature
  they affect, rather than scattering them across the document.
- Use tables where they clarify field sets, command options, or compatibility
  matrices.
- Include concrete examples in code or data form when describing formats,
  schemas, or command usage.
- Higher-level user workflows belong here, for example "load a document",
  "configure the service", or "interpret diagnostics".
- Link to design documents or maintainer references when deeper rationale would
  otherwise overload the guide.
- Exclude maintainer-only concerns such as internal layering debates, future
  refactor plans, or enforcement tooling unless they directly affect users.
- **Empathy.** Follow the example set by the Netsuke user's guide: open by
  naming the exact release and stating plainly when it is an early-adopter
  release whose interfaces may change, so a reader can decide whether to pin
  the version. Phrase headings as imperative statements of the reader's task,
  for example "Run the first build", "Author a manifest", and "Interpret
  failures". Answer the question a reader is about to ask at the point they ask
  it, cover a complete setup for every supported platform rather than assuming
  one, and state honestly where a feature is unimplemented in the current
  release.
- **Accessibility.** Treat accessibility as two related concerns. Document the
  project's accessible behaviour as a first-class topic: how accessible output
  is selected, by flag and by environment variable; that meaning is never
  carried by colour or glyph alone, so semantic text labels are always present;
  and how output streams are separated so redirection and assistive technology
  behave predictably. Apply the same care to the document itself: expand
  acronyms, use descriptive link text, give tables headers, and describe
  diagrams.
- **Comprehensiveness.** Cover the whole user-facing surface in one place, in
  the order a reader meets it: install, first run, the model, authoring, the
  command-line interface, configuration, diagnostics, output control, network
  access, failure interpretation, the safety boundary, complete worked
  examples, and where to look next. Place reference material beside the feature
  it governs. State the safety and privacy boundary explicitly, including what
  the project deliberately does not record.
- **Tested correctness.** Make every fenced example in a user-facing document
  executable and exercised by the test suite. Precede each fence immediately
  with a marker comment carrying a stable identifier, written
  `<!-- tested-example: <identifier> -->`. Load the examples from the published
  document with a shared loader, rather than a copied fixture, so the tests
  exercise the shipped text; fail the build on an unmarked fence, an
  unterminated fence, a missing identifier, or a duplicate identifier. Share
  that loader between integration tests and behaviour-driven scenarios, so a
  documented example becomes a contract the implementation must satisfy and
  cannot drift from the behaviour it claims. For a published example without
  execution coverage, use
  `<!-- illustrative-example: <identifier> | <reason> -->` and explain why it
  is illustrative. Syntax checks alone count as illustrative coverage. Keep
  identifiers unique across both marker types.

### Migration guide

Use a migration guide, named `docs/v<major>-<minor>-<patch>-migration-guide.md`
with dots written as dashes, for a release that changes observable behaviour. A
repository vendoring a library's guide prefixes the filename with the library
name, for example `docs/rstest-bdd-v0-5-0-migration-guide.md`.

- Cover exactly one step, from the previous release to the named release. A
  guide is never a cumulative "upgrade from any earlier version" document. A
  reader crossing several releases follows the guides in sequence, one per
  release. Keep each guide small enough to review against a single changelog
  and correct forever; a cumulative document decays as later releases change
  the ground it already described.
- Skip the guide only when a release changes nothing observable. A tiny
  release that does change observable behaviour still gets its own guide,
  however short.
- Title the guide with both endpoints, for example
  `# Migration guide: v0.8.0 to v0.9.0`.
- Sequence the guide's sections in this order:
  - **Who should read this:** state which callers are affected and
    summarize what changes.
  - **Impact at a glance:** a table classifying every item by obligation.
  - **Numbered task sections:** one section per required or recommended
    change, in the order the reader should perform them.
  - **What does not need to change:** an explicit statement of unaffected
    behaviour, even when short.
  - **Migration checklist:** a Markdown task list so a reader can track
    progress.
  - **Common errors and fixes:** the exact diagnostic text a reader will
    encounter, paired with its fix.
- Classify every impact-table item by obligation, using this vocabulary:
  Required, Required if called, Review if enabled, Recommended, Optional. Do
  not interleave required work with optional adoption in the same list.
- Show a mechanical change as a Before and After pair of fenced code blocks,
  not as a prose description.
- Quote the exact diagnostic text a reader will encounter, so pasting a
  compiler or runtime error into a search finds the fix.
- Write the checklist with Markdown task-list syntax (`- [ ]`) so a reader can
  track progress.
- Link rationale to the accepted ADR or RFC that decided it rather than
  restating the reasoning.
- Hold the guide's examples to the same tested-correctness rule the user's
  guide follows, rather than restating that rule here.

#### Migration guide skeleton

<!-- tested-example: migration-guide-skeleton -->
````markdown
# Migration guide: v0.8.0 to v0.9.0

## Who should read this

<Which callers are affected and what changes.>

## Impact at a glance

| Priority | Area   | What to do |
| -------- | ------ | ---------- |
| Required | <Area> | <Action>   |

_Table 1: Obligations when moving from v0.8.0 to v0.9.0._

## 1. <First required change>

### Before

```rust,ignore
<old code>
```

### After

```rust,ignore
<new code>
```

## What does not need to change

<Explicit statement of unaffected behaviour.>

## Migration checklist

- [ ] <Checklist item>

## Common errors and fixes

- **Error:** `<exact diagnostic text>`
  - **Fix:** <remedy>
````

### Developer's guide

Use the developer's guide, canonically `docs/developers-guide.md`, for
maintainers and contributors. Treat this as the operating manual for working on
the existing system, not as the place for the project's primary design document.

- Open with one short paragraph that states the audience and the operational
  scope of the guide.
- Link early to the design document, repository layout document, accepted
  decision records, and other normative references that explain architecture or
  rationale in depth.
- Put maintainer-facing implementation guidance here, for example build, test,
  lint, release, debugging, extension, and contribution workflows.
- Use numbered sections for long-form technical documents to improve
  cross-referencing in reviews and follow-up discussions.
- Separate normative rules from informative explanation. Mark source-of-truth
  sections clearly.
- Include compact interface maps or workflow diagrams where they materially
  improve implementation guidance.
- Keep subsystem descriptions focused on current responsibilities,
  integration points, and operational expectations. Put design rationale, major
  trade-offs, and proposed architecture in design documents instead.
- Do not embed repository-layout guidance here. The canonical location for
  file-tree and path-responsibility documentation is
  `docs/repository-layout.md`.
- Keep the document synchronized with decision records, roadmap items, and the
  codebase. A stale developer's guide is worse than a shorter one.

### Design document, ADR, and RFC

Use these document types for different jobs. Do not collapse them into one
catch-all "design note".

- A **design document** explains the shape of a system or subsystem: its
  architecture, constraints, data flow, rationale, and intended evolution. It
  is usually a living document and may describe the current implementation, the
  target implementation, or both.
- An **Architecture Decision Record (ADR)** captures one accepted decision. It
  should be narrow, stable, and explicit about context, decision, consequences,
  and status. Use an ADR when the important thing to preserve is the outcome,
  not the full exploratory discussion that led to it.
- A **Request for Comments (RFC)** proposes a change before acceptance. It is
  the right format for changes that need reviewing, alternatives analysis,
  migration planning, or cross-team discussion. An RFC may later be accepted,
  rejected, superseded, or distilled into one or more ADRs.

In short: use a design document to explain the system, an ADR to record a
decision, and an RFC to propose a change.

### Design document

Use a dedicated design document, conventionally named
`docs/<product-or-topic>-design.md`, to explain the architecture, constraints,
rationale, and intended evolution of a system or subsystem. This document is
the correct location for design intent; that material must not be buried in the
user's guide or developer's guide.

- Start with a concise front matter section that states status, scope, primary
  audience, and the decision records or other documents that take precedence.
- Open the main body with the problem statement, product thesis, or design goal
  before describing the solution. Readers should understand the problem the
  design is solving before they inspect the structure.
- State the non-negotiable constraints explicitly. These are the rules later
  sections assume rather than re-justify.
- Separate normative definitions from informative explanation. If another
  document is the source of truth for a schema, protocol, or naming rule, say
  so plainly and link to it.
- Describe the high-level architecture before diving into file-level or
  module-level details. A reader should understand the major subsystems,
  boundaries, and data flow early.
- Use numbered sections for substantial designs so review comments, follow-up
  changes, and decision records can cite stable anchors.
- Include diagrams, tables, or pipeline sketches when they materially improve
  comprehension, especially for flows, layered boundaries, or generated
  artefacts.
- Record risks, trade-offs, rejected alternatives, and future extension points.
  A design document should explain not only what the system looks like, but why
  it takes that shape.
- Keep examples concrete and representative. Prefer one realistic example that
  exercises the important structure over several toy fragments.
- Keep the design document synchronized with accepted decision records and the
  implemented system. If the code or the governing decision changes, update the
  design or mark the divergence explicitly.

### Request for Comments (RFC)

Use RFCs for proposed changes that need technical review before they become
binding. Store them under `docs/rfcs/`.

#### RFC naming convention

Name RFC files using the pattern `rfcs/rfc-nnnn-title-slug.md`, relative to the
`docs/` directory, for example `docs/rfcs/rfc-0007-streaming-step-results.md`.

- `nnnn` is a four-digit, zero-padded serial number, unique among the RFCs in
  the repository. RFC and ADR numbers are allocated independently, so
  `rfc-0003` and `adr-0003` may both exist.
- `title-slug` is a kebab-case American Standard Code for Information
  Interchange (ASCII) rendering of the RFC title, without the `RFC nnnn:`
  prefix: lowercase letters, digits, and single hyphens only, with no leading
  or trailing hyphen. Transliterate accented letters to their ASCII base
  letters, and drop other punctuation and symbols.
- Number RFCs sequentially in allocation order rather than by date.
- Do not renumber existing RFCs after publication. Gaps are acceptable when
  numbers are reserved, drafted on another branch, or intentionally skipped.
  Exception: where two RFCs share a number, the document that takes precedence
  keeps the number and the other moves to the next free number; record
  "Renumbered from NNNN on YYYY-MM-DD (duplicate number)" under its title, and
  update every inbound link, including number-only references. Determine
  precedence with the first of these criteria that distinguishes the two
  documents. The introducing pull request of a document is the pull request
  that first introduced its first-appearance commit, and that commit is the one
  on the pull request's branch that first adds the document, before any rebase,
  squash merge or retarget. Later history rewriting does not create ancestry or
  change stack position for this rule:

  1. If one first-appearance commit was already an ancestor of the other when
     both documents were introduced, the earlier document takes precedence.
  2. If both documents first appear in the same commit, the title that sorts
     earlier alphabetically takes precedence.
  3. If the commits have no ancestry order and the introducing pull requests
     share a stack, the document whose pull request is nearer the stack's base
     branch, normally `main`, takes precedence. Judge stack position from the
     base branches the pull requests targeted before any retarget caused by a
     lower pull request merging, whether or not the pull requests have since
     merged. If those base branches cannot be recovered, treat the pull
     requests as unrelated.
  4. If the commits have no ancestry order and the introducing pull requests
     do not share a stack, the document with the lower pull request number
     takes precedence.
  5. If either document has no introducing pull request, the title that sorts
     earlier alphabetically takes precedence.
  6. If the introduction facts cannot be recovered, the document with the
     lower pull request number takes precedence.
  7. If the criteria above do not distinguish the two documents, the title
     that sorts earlier alphabetically takes precedence.

  This exception resolves a duplicate number claimed by exactly two documents.
  Where three or more documents share a number, the maintainers choose the
  document that keeps it, so the outcome does not depend on the order in which
  pairs are compared. Where either document is still on an unmerged branch,
  apply the criteria to the introducing pull requests, whether open or merged.
  The losing document takes the next free number, before publication when it is
  unpublished and after publication when it is already published.
- Keep the slug stable once the RFC is published. If the title changes
  materially, rename the file, keep the number, and update every inbound link.

#### RFC required sections

Every RFC must include the following sections in order:

- **Title:** Start the document with a numbered title in this form:
  `# RFC 0001: Concise subject`.
- **Preamble:** Follow the title with a dedicated `## Preamble` section.
- **RFC number:** Include the allocated sequence number.
- **Status:** State the document status. Use `Proposed` unless a later process
  explicitly promotes, rejects, withdraws, or supersedes the RFC.
- **Created:** The date the RFC was created (format: YYYY-MM-DD).
- **Opening section:** Keep the first substantive section near the top.
  `## Summary`, `## Executive summary`, or `## Problem` are all acceptable if
  used consistently within the document.

#### RFC conditional sections

Include these sections as appropriate to the scope and complexity of the
proposal:

- **Problem:** Describe the deficiency, risk, or missing capability that
  motivates the RFC.
- **Current state:** Explain the relevant current behaviour or architecture when
  the proposal depends on existing constraints.
- **Goals and non-goals:** Clarify what the RFC intends to change and what it
  deliberately leaves out of scope.
- **Proposed design / proposed change:** Describe the recommended design with
  enough detail to support implementation review.
- **Requirements:** Separate functional, technical, safety, or operational
  requirements when the proposal has multiple kinds of constraints.
- **Compatibility and migration:** Explain rollout expectations, compatibility
  impact, and migration sequencing when adoption is not trivial.
- **Alternatives considered:** Record rejected options and the reasons they
  were not chosen.
- **Open questions / outstanding decisions:** Identify unresolved issues that
  still need reviewing before the proposal can be treated as settled.
- **Recommendation:** End with a clear statement of the preferred direction
  when the preceding analysis presents multiple viable choices.

#### RFC formatting guidance

- Use second-level headings (`##`) for major sections.
- Use third-level headings (`###`) for subsections such as phases, options,
  requirements groupings, or rollout stages.
- Use numbered major sections for long RFCs when stable review anchors will
  help discussion.
- Use tables to compare design alternatives, rollout paths, or capability
  trade-offs when multiple dimensions matter.
- Include code snippets with language identifiers when illustrating interfaces,
  payloads, or implementation seams.
- Add screen reader descriptions before complex diagrams or code blocks.
- Update links when RFC filenames change, especially cross-references from one
  RFC to another.

#### RFC template

<!-- tested-example: rfc-template -->
```markdown
# RFC 0001: <title>

## Preamble

- **RFC number:** 0001
- **Status:** Proposed
- **Created:** YYYY-MM-DD

## Summary

<Concise statement of the proposal and why it matters.>

## Problem

<Describe the current deficiency, risk, or missing capability.>

## Current state

<Summarize the relevant current implementation or constraints.>

## Goals and non-goals

- Goals:
  - <Goal 1>
  - <Goal 2>
- Non-goals:
  - <Non-goal 1>
  - <Non-goal 2>

## Proposed design

<Describe the recommended design in enough detail for technical review.>

## Requirements

### Functional requirements

- <Functional requirement 1>
- <Functional requirement 2>

### Technical requirements

- <Technical requirement 1>
- <Technical requirement 2>

## Compatibility and migration

<Describe compatibility impact, rollout constraints, and migration sequencing.>

## Alternatives considered

### Option A: <Name>

<Description, consequences, and trade-offs.>

### Option B: <Name>

<Description, consequences, and trade-offs.>

| Topic     | Option A | Option B |
| --------- | -------- | -------- |
| <Factor>  | <Value>  | <Value>  |

_Table 1: Comparison of options._

## Open questions

- <Open question 1>
- <Open question 2>

## Recommendation

<State the preferred direction and why it should be adopted.>
```

## Architectural decision records (ADRs)

Use ADRs to document significant architectural and design decisions. ADRs
capture the context, options considered, and rationale behind decisions,
providing a historical record for future maintainers.

### Naming convention

Name ADR files using the pattern `adrs/adr-nnnn-title-slug.md`, relative to the
`docs/` directory, for example `docs/adrs/adr-0001-async-fixtures-and-tests.md`.

- `nnnn` is a four-digit, zero-padded serial number, unique among the ADRs in
  the repository and allocated independently of RFC numbers.
- `title-slug` is a kebab-case ASCII rendering of the ADR title, without the
  `Architectural decision record (ADR) nnnn:` prefix, following the same slug
  rules as RFC filenames.
- Number ADRs sequentially in allocation order rather than by date, and do not
  renumber an ADR after publication. Exception: where two ADRs share a number,
  the document that takes precedence keeps the number and the other moves to
  the next free number; record "Renumbered from NNNN on YYYY-MM-DD (duplicate
  number)" under its title, and update every inbound link, including
  number-only references. Determine precedence with the first of these criteria
  that distinguishes the two documents. The introducing pull request of a
  document is the pull request that first introduced its first-appearance
  commit, and that commit is the one on the pull request's branch that first
  adds the document, before any rebase, squash merge or retarget. Later history
  rewriting does not create ancestry or change stack position for this rule:

  1. If one first-appearance commit was already an ancestor of the other when
     both documents were introduced, the earlier document takes precedence.
  2. If both documents first appear in the same commit, the title that sorts
     earlier alphabetically takes precedence.
  3. If the commits have no ancestry order and the introducing pull requests
     share a stack, the document whose pull request is nearer the stack's base
     branch, normally `main`, takes precedence. Judge stack position from the
     base branches the pull requests targeted before any retarget caused by a
     lower pull request merging, whether or not the pull requests have since
     merged. If those base branches cannot be recovered, treat the pull
     requests as unrelated.
  4. If the commits have no ancestry order and the introducing pull requests
     do not share a stack, the document with the lower pull request number
     takes precedence.
  5. If either document has no introducing pull request, the title that sorts
     earlier alphabetically takes precedence.
  6. If the introduction facts cannot be recovered, the document with the
     lower pull request number takes precedence.
  7. If the criteria above do not distinguish the two documents, the title
     that sorts earlier alphabetically takes precedence.

  This exception resolves a duplicate number claimed by exactly two documents.
  Where three or more documents share a number, the maintainers choose the
  document that keeps it, so the outcome does not depend on the order in which
  pairs are compared. Where either document is still on an unmerged branch,
  apply the criteria to the introducing pull requests, whether open or merged.
  The losing document takes the next free number, before publication when it is
  unpublished and after publication when it is already published.

  The
  [ADR serial namespace sweep](#checking-the-adr-serial-namespace-before-publication)
  reports the committed-ref evidence for the first two criteria and the facts
  used by the remaining criteria where Git can determine them; apply the full
  rule above when that evidence is incomplete.

### Checking the ADR serial namespace before publication

Serials are allocated from a namespace shared by every open branch, so a serial
that is free in the current checkout can already be taken elsewhere. Refresh
every configured remote, then run the shared sweep:

<!-- tested-example: adr-serial-namespace-sweep -->
```sh
git fetch --all --prune &&
adr-serial-sweep --repository .
```

The helper bootstrap installs a symlink at `~/.local/bin/adr-serial-sweep` that
resolves into the managed helper checkout. A contributor without the bootstrap
runs
`uv run --script scripts/adr_serial_sweep_cli.py --repository /path/to/consuming-repository`
from an `agent-helper-scripts` checkout once while online, which prepares the
uv cache for later offline runs. See the
[helper users' guide](https://github.com/leynos/agent-helper-scripts/blob/main/docs/users-guide.md#adr-serial-namespace-sweep)
for installation, options, output, and exit statuses. The command is
repository-agnostic: it assumes only the canonical `docs/adrs/` path shape and
the Git repository named by `--repository`.

The sweep reads committed trees without checking out or changing a branch. In a
partial clone it refuses to scan unless the installed Git honours
`GIT_NO_LAZY_FETCH` (Git 2.45 or newer), so reading an ADR blob that the clone
omitted cannot fetch it into the checkout; a full clone works with older Git.
It enumerates every non-symbolic local branch and every remote-tracking ref for
every configured remote, and it adds a detached `HEAD`. It matches
`docs/adrs/adr-nnnn-title-slug.md`, compares serials numerically, and prints:

- the serial, each distinct ADR path, and every ref that holds that path, in
  numeric serial order, then path and ref order;
- a collision only when two or more distinct paths share a serial, with each
  path's holding refs and introduction evidence;
- the highest visible serial, or an explicit empty namespace.

A single ADR inherited by many branches is not a collision. Ordinary edits to a
shared ADR do not change which path holds a serial and are not collisions.
Independently introduced ADRs that happen to use the same path cannot be
distinguished by this sweep; the path is the identity the scan can see.

Exit status `0` means the visible namespace is clean, `1` means at least one
collision was found, and `2` means the scan was incomplete or a Git command
failed. Status `2` takes precedence over `1`. A clean result is evidence about
fetched refs only. It cannot see unfetched branches, forks that are not
configured as remotes, prose-only reservations, uncommitted changes, or an
allocation made after the scan. The sweep reads `refs/heads/` and
`refs/remotes/`; a remote whose fetch refspec writes to another namespace is
not visible, so map its branches under `refs/remotes/<name>/` or scan that
namespace separately. This is a contributor-side pre-publication gate, not an
atomic reservation, and it is deliberately not a CI job: an ordinary CI
checkout cannot see every open branch or fork. If the refresh fails, do not
treat a stale report as a valid publication check. In a `--single-branch` clone,
`git fetch --all --prune` updates only the configured branches; add fetch
refspecs for every relevant branch, or use a clone that tracks them, before
treating a clean result as estate-wide. A remote configured with
`remote.<name>.skipFetchAll=true` is skipped by `git fetch --all`; run
`git fetch --prune <name>` explicitly for each such remote. Run the sweep
before allocating a serial, after every rebase, and again immediately before
publication; a single run at the start of a long-lived branch is not enough.

For each collision the report prints the distinct paths, their holding refs,
the introduction commit, the author date where Git can determine it, and a
`retrieve` command for each path. The canonical precedence rule is the one in
the naming convention above. The sweep can decide its first two criteria from
committed refs: whether one introduction commit is an ancestor of the other,
and, when both appear in the same commit, which title sorts earlier. It sees
the current history, so if a rebase or other rewrite changed ancestry after
introduction, confirm the introduction-time relationship from the introducing
pull requests. For incomparable introduction commits it cannot recover the
introducing pull request or stack position offline, so it reports the pair as
unresolved and prints the refs, commits, and author dates as evidence. Apply
criteria 3-7 from the naming convention before publication. Author dates are
evidence only: clock skew, `GIT_AUTHOR_DATE`, and history rewrites can make
them unreliable, and the canonical rule does not use them to choose between
incomparable commits. For a same-commit pair, if the titles are equal, the
order is unresolved.

If the evidence is incomplete, the report says the order is unresolved instead
of guessing. In particular, run `git fetch --unshallow` before relying on
ancestry evidence in a shallow clone, and investigate a path whose history
shows more than one addition. A path first added in a merge resolution may be
reported as having no determinable introduction; inspect the merge before
applying the precedence rule. The document that takes precedence keeps the
serial; the other moves to the next free serial, records the existing
`Renumbered from NNNN on YYYY-MM-DD (duplicate number)` annotation, and updates
every inbound link, including number-only references. An unpublished earlier
claimant may yield voluntarily, but the historical record must say that the
claimant yielded; it must not claim the yield reversed the rule. The sweep
never renumbers files and never fills gaps.

### Required sections

Every ADR must include the following sections in order:

- **Status:** One of `Proposed`, `Accepted`, `Superseded`, or `Deprecated`. For
  `Accepted` status, include the date and a brief summary of what was decided.
- **Date:** The date the ADR was created or last updated (format: YYYY-MM-DD).
- **Context and problem statement:** Describe the situation, constraints, and
  the problem or question that prompted the decision. Include enough background
  for readers unfamiliar with the history.

### Conditional sections

Include these sections as appropriate to the decision's complexity:

- **Decision drivers:** Key factors, requirements, or constraints that
  influenced the decision. Use bullet points.
- **Requirements:** For complex decisions, separate functional and technical
  requirements into subsections.
- **Options considered:** Describe the alternatives evaluated. Use a comparison
  table when contrasting multiple options across several dimensions.
- **Decision outcome / proposed direction:** State the chosen approach and
  summarize the rationale. For `Proposed` ADRs, describe the recommended
  direction.
- **Goals and non-goals:** Clarify what the decision aims to achieve and what
  is explicitly out of scope.
- **Migration plan:** For decisions requiring phased implementation, break the
  work into numbered phases with clear goals and deliverables.
- **Known risks and limitations:** Document trade-offs, potential issues, and
  constraints of the chosen approach.
- **Outstanding decisions:** For `Proposed` ADRs, list open questions that must
  be resolved before acceptance.
- **Architectural rationale:** Explain how the decision aligns with broader
  architectural principles and project goals.

### Amendment and supersession

An accepted ADR is a historical record of the decision made at that time.
Preserve its original context, decision, and consequences; do not rewrite them
to describe later behaviour.

When an accepted ADR needs a targeted correction rather than replacement, add an
`Amended by ADR-nnnn (YYYY-MM-DD)` banner to its Status section and an
`## Amendments` section that preserves the original decision as history.

For a changed decision, create a new ADR with the next sequence number and link
to the decision it supersedes. Set the original ADR's status to `Superseded`
and link to the new ADR. Preserve both records.

Link the replacing ADR from every design document and index that referenced the
superseded decision.

Run the documentation and spelling gates after either change so links and
terminology stay current.

### Formatting guidance

- Use second-level headings (`##`) for major sections.
- Use third-level headings (`###`) for subsections (e.g. phases, option names).
- Use tables to compare options when multiple dimensions are relevant. Include
  a caption below the table (e.g. “_Table 1: Trade-offs between X and Y._”).
- Include code snippets with language identifiers when illustrating technical
  approaches. In Rustdoc, `no_run` still compiles the snippet, so reserve it
  for complete Rust code that compiles but does not execute, for example
  because it needs external resources, environment-specific setup, or a
  long-running service. Use `ignore` for an incomplete snippet or one that
  cannot compile: `ignore` skips both compilation and execution.
- Add screen reader descriptions before complex diagrams or code blocks.
- Reference external sources using inline links or footnotes.

### ADR template

<!-- tested-example: adr-template -->
```markdown
# Architectural decision record (ADR) nnnn: <title>

## Status

<Proposed | Accepted | Superseded | Deprecated>.

## Date

YYYY-MM-DD.

## Context and problem statement

<Describe the situation, constraints, and the question being addressed.>

## Decision drivers

- <Driver 1>
- <Driver 2>

## Requirements

### Functional requirements

- <Functional requirement 1>
- <Functional requirement 2>

### Technical requirements

- <Technical requirement 1>
- <Technical requirement 2>

## Options considered

### Option A: <Name>

<Description, consequences, and trade-offs.>

### Option B: <Name>

<Description, consequences, and trade-offs.>

| Topic     | Option A | Option B |
| --------- | -------- | -------- |
| <Factor>  | <Value>  | <Value>  |

_Table 1: Comparison of options._

## Decision outcome / proposed direction

<State the chosen or recommended approach and summarize the rationale.>

## Goals and non-goals

- Goals:
  - <Goal 1>
  - <Goal 2>
- Non-goals:
  - <Non-goal 1>
  - <Non-goal 2>

## Migration plan

<Use numbered phases with clear goals and deliverables where phased
implementation is required.>

## Known risks and limitations

- <Risk or limitation 1>
- <Risk or limitation 2>

## Outstanding decisions

- <Open question 1>
- <Open question 2>

## Architectural rationale

<Explain how the decision aligns with broader architectural principles
and project goals.>
```

## Repository layout document

Use a repository layout document, canonically `docs/repository-layout.md`, to
explain the shape of the tree and the responsibilities of its major paths. Use
this standalone document as the canonical location for repository-layout
guidance rather than embedding that material in the developer's guide.

- Document the top-level directories and any critical subdirectories that a new
  contributor must understand quickly.
- Explain the purpose, ownership boundary, and notable conventions of each
  path, not just its name.
- Prefer a compact tree, table, or both. Use the tree for orientation and the
  prose or table for semantics.
- Distinguish between authoritative structure and illustrative sketches. If the
  tree is incomplete or simplified, say so explicitly.
- Highlight where source code, tests, generated artefacts, plans, and
  long-lived reference documents belong.
- Call out any directories with unusual constraints, such as generated output,
  fixtures, snapshots, or capability-restricted paths.
- Ensure the contents file links directly to `docs/repository-layout.md` so
  readers can find it without scanning the developer's guide.
- Update the layout document when the repository structure changes enough that
  a contributor could otherwise follow outdated guidance.

## Example snippet

<!-- tested-example: rust-example-snippet -->
```rust,no_run
/// A simple function demonstrating documentation style.
fn add(a: i32, b: i32) -> i32 {
    a + b
}
```

## API doc comments (Rust)

Use doc comments to document public APIs. Keep them consistent with the
contents of the manual.

- Begin each block with `///`.
- Keep the summary line short, followed by further detail.
- Explicitly document all parameters with `# Parameters`, describing each
  argument.
- Document the return value with `# Returns`.
- Document any panics or errors with `# Panics` or `# Errors` as appropriate.
- Place examples under `# Examples`. Let examples run as documentation tests
  when they can execute correctly, so the compiler verifies that they compile
  and behave as documented.
- Refer to the documented item through an import or a qualified path in each
  example. Rustdoc compiles a doctest as an external crate that depends on the
  documented crate, so a bare reference cannot resolve without one. When the
  example calls a free function by an unqualified name, import it directly with
  a hidden line such as `# use crate_name::function;`; a qualified call such as
  `crate_name::function()` needs no import. For a method such as
  `Widget::render`, import the enclosing type, such as
  `# use crate_name::Widget;`, and call the method through the type or on a
  receiver. A trait method needs its trait in scope unless it is already in
  scope, for example through the prelude. A bound such as
  `T: crate_name::Trait` or a fully qualified call also makes the method
  callable without a separate import. A method cannot be imported on its own.
- Use `no_run` for complete examples that must compile but must not execute,
  such as examples that require external resources, environment-specific setup,
  or a long-running service.
- Use `ignore` for examples that are incomplete or otherwise cannot compile.
  `no_run` only suppresses execution, so it cannot carry uncompilable code;
  `ignore` skips both compilation and execution.
- Put function attributes after the doc comment.

<!-- tested-example: rust-api-doc-comment -->
```rust,no_run
/// Returns the sum of `a` and `b`.
///
/// # Parameters
/// - `a`: The first integer to add.
/// - `b`: The second integer to add.
///
/// # Returns
/// The sum of `a` and `b`.
///
/// # Examples
///
/// ```rust
/// # use mycrate::add;
/// assert_eq!(add(2, 3), 5);
/// ```
#[inline]
pub fn add(a: i32, b: i32) -> i32 {
    a + b
}
```

Only the outer fence needs `no_run`, because it is a complete item that must
compile but is not a program to execute; the inner doctest compiles and runs.

## Diagrams and images

Where it adds clarity, include [Mermaid](https://mermaid.js.org/) diagrams.
When embedding figures, use `![alt text](path/to/image)` and provide brief alt
text describing the content. Add a short description before each Mermaid
diagram, so screen readers can understand it.

For screen readers: The following flowchart outlines the documentation workflow.

```mermaid
flowchart TD
    A[Start] --> B[Draft]
    B --> C[Review]
    C --> D[Merge]
```

_Figure 1: Documentation workflow from draft through merge review._

## Roadmap task writing guidelines

When documenting development roadmap items, write them to be achievable,
measurable, and structured. This ensures the roadmap functions as a practical
planning tool rather than a vague wishlist. Do not commit to timeframes in the
roadmap. Development effort should be roughly consistent from task to task.

### Principles for roadmap tasks

- Define outcomes, not intentions: Phrase tasks in terms of the capability
  delivered (e.g. “Implement role-based access control for API endpoints”), not
  aspirations like “Improve security”.
- Quantify completion criteria: Attach measurable finish lines (e.g. “90%
  test coverage for new modules”, “response times under 200ms”, “all endpoints
  migrated”).
- Break into atomic increments: Ensure tasks can be completed in weeks, not
  quarters. Large goals should be decomposed into clear, deliverable units.
- Tie to dependencies and sequencing: Document prerequisites, so tasks can be
  scheduled realistically (e.g. “Introduce central logging service” before “Add
  error dashboards”).
- Bound scope explicitly: Note both in-scope and out-of-scope elements (e.g.
  “Build analytics dashboard (excluding churn prediction)”).

### Hierarchy of scope

Roadmaps should be expressed in three layers of scope to maintain clarity and
navigability:

- Phases (strategic milestones) – Broad outcome-driven stages that represent
  significant capability shifts. Why the work matters.
- Steps (epics / workstreams) – Mid-sized clusters of related tasks grouped
  under a phase. What will be built.
- Tasks (execution units) – Small, measurable pieces of work with clear
  acceptance criteria. How it gets done.

This hierarchy should align with the GIST framework:

- Phases correspond to strategic themes or milestones.
- Steps correspond to GIST-style workstreams. A step must describe a coherent
  body of delivery work with one clear objective, explicit sequencing value,
  and a practical learning loop. A step is not just a heading used to group
  unrelated tasks.
- Tasks correspond to implementation-level execution units. A task should be a
  concrete build activity, not an aspiration, research topic, or status label.

### Roadmap formatting conventions

- **Dotted numbering:** Number phases, steps, and headline tasks using dotted
  notation:
  - Phases: 1, 2, 3, …
  - Steps: 1.1, 1.2, 1.3, …
  - Headline tasks: 1.1.1, 1.1.2, 1.1.3, …
- **Checkboxes:** Precede task and sub-task items with a GitHub Flavored
  Markdown (GFM) checkbox (`[ ]`) to track completion status.
- **Dependencies:** Note non-linear dependencies explicitly. Where a task
  depends on another task outside its immediate sequence, cite the dependency
  using dotted notation (e.g. “Requires 2.3.1”).
- **Success criteria:** Include explicit success criteria only where not
  immediately obvious from the task description.
- **Design document citations:** Where applicable, cite the relevant design
  document section for each task (e.g. “See design-doc.md §3.2”).

### Roadmap example

<!-- tested-example: roadmap-example -->
```markdown
## 1. Core infrastructure

### 1.1. Logging subsystem

- [ ] 1.1.1. Introduce central logging service
  - Define log message schema. See design-doc.md §2.1.
  - Implement log collector daemon.
  - Add structured logging to API layer.
- [ ] 1.1.2. Add error dashboards. Requires 1.1.1.
  - Deploy Grafana instance.
  - Create error rate dashboard (target: <1% error rate visible within 5 min).

### 1.2. Authentication

- [ ] 1.2.1. Implement role-based access control (RBAC). Requires 1.1.1.
  - Define role hierarchy. See design-doc.md §4.3.
  - Add RBAC middleware to API endpoints.
  - Write integration tests for permission boundaries.
```

### Writing GIST-aligned steps

When writing a roadmap step, make it function as a real workstream:

- Give the step a concrete objective that describes what will exist when the
  workstream is complete.
- State the learning opportunity for the step when that learning affects later
  sequencing or design choices.
- Group only tasks that serve the same delivery objective. If the tasks do not
  share one operational purpose, split the step.
- Sequence steps so each workstream either unlocks the next one or reduces a
  specific class of delivery risk.

Avoid using steps as passive document structure. Headings such as “Backend
changes”, “Frontend work”, or “Other tasks” are not sufficient unless they are
framed as real workstreams with a defined outcome.

______________________________________________________________________

[^1]: A linter that enforces consistent Markdown formatting.
