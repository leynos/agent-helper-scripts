# Agent Instructions

Guidance for agents working in this repository. Read this before changing
tracked files.

## Commit gates

Prefer Makefile targets over running commands directly. Run the gates
sequentially rather than in parallel; this repository relies on build caching,
and sequential runs benefit from it.

Run the full sequence before committing:

```bash
make check-fmt
make markdownlint
make lint
make typecheck
make model-check
make vidai-mock-check
make test
make spelling
```

`make ci` runs the same sequence and mirrors the GitHub Actions workflow,
except that the workflow runs the Markdown gate through the `markdownlint-cli2`
action.

`make model-check` checks the FizzBee specifications under `specs/pr-readiness`
with a pinned checker and never downloads it. Run `make fizzbee` once to fetch
and verify the release; the gate fails, naming that target, when the release is
absent. See
[the developers' guide](docs/developers-guide.md#pr-readiness-behavioural-specification)
before changing a specification, the suite, or the skill text an obligation
quotes.

`make lint` first runs `make interrogate`, which needs `uv` and fails on any
Python definition it scans under `scripts`, `tests` and `skills` without a
docstring (and on any `MISSED` row, since interrogate rounds its percentage to
one decimal and so can pass a lone gap in a large codebase). Interrogate 1.7.0
skips a path whose first component below a target begins with `.tox`, `.venv`,
`venv`, `.git` or `.hg`; `tests/test_interrogate_gate.py` fails if a tracked
Python file sits at such a name, or in a directory of that name, directly under
a target, and asserts the rest of the wiring. Add a new Python directory to
`INTERROGATE_TARGETS`.

`make nixie` validates Mermaid diagrams and is not part of `make ci`: it needs
a renderer the CI runner does not provide. Run it alongside the sequence above
when a change touches a diagram.

`make vidai-mock-check` runs the behavioural suite for the `vidai-mock` skill
(`tests/vidai_mock`) against a pinned VidaiMock release and never downloads it.
Run `make vidaimock` once to fetch and verify the release; the gate fails,
never skips, and names that target when the binary is absent or is not the
pinned bytes. `make test` does not collect the suite, so `make ci` runs it
exactly once. See
[the developers' guide](docs/developers-guide.md#vidai-mock-skill-behavioural-suite)
before retargeting the skill.

<!-- typos-config-builder:agents-md:start -->

## Spelling

- `make spelling` runs the pinned `typos-config-builder gate`, which
  regenerates `typos.toml` from the shared en-GB-oxendict dictionary and
  `typos.local.toml`, then checks spelling and the shared phrase corrections.
- `typos.toml` is generated: never edit it by hand. Put narrow
  repository-specific exceptions in `typos.local.toml`, as exact or full-line
  patterns rather than bare accepted words.
- When `make spelling` changes `typos.toml`, commit the regenerated file. If
  the change is unrelated to your work, commit it in a separate base pull
  request and stack your branch on it, so each review diff stays focused.

<!-- typos-config-builder:agents-md:end -->

## Changes under `skills/`

Every skill is a directory containing a `SKILL.md` whose YAML frontmatter is an
Agent Skills manifest. The manifest `name` is the discovery name; a skill whose
manifest omits it is not discoverable by a strict loader.

`make lint` depends on `skill-manifest-check`, so the manifest contract is
already enforced by the standard gate sequence above. When adding, renaming, or
editing anything under `skills/`, the following are required:

- Run `make lint`. It runs `skill-frontmatter-lint` (`yamllint` over each
  extracted frontmatter block) and `skill-manifest-validate`
  (`skills-ref validate` over each skill directory). Both must pass before
  committing.
- Run `make test`. `tests/test_skill_manifests.py` asserts that every shipped
  manifest satisfies the contract, and that `make lint` still enforces it.
- Keep the directory name equal to the manifest `name`.
- Keep `metadata` a mapping of strings to strings. `skills-ref` coerces every
  value with `str(v)` rather than rejecting other shapes, so a list or mapping
  value passes validation but reaches consumers as a Python repr. Encode
  multi-valued entries as a single string.

Do not weaken these checks to make a manifest pass. Fix the manifest instead of
excluding it from `SKILL_DIRS` or relaxing the `yamllint` configuration.

To check one skill or a fixture while iterating:

```bash
make skill-manifest-check SKILL_DIRS=skills/rebase/
```

## ADRs

When a change adds or renumbers an ADR under `docs/adrs/`, refresh every remote
and run the shared serial namespace sweep after the final rebase and before
publication:

```bash
git fetch --all --prune &&
adr-serial-sweep --repository .
```

`adr-serial-sweep` is installed by the helper bootstrap. A contributor without
the bootstrap runs
`uv run --script scripts/adr_serial_sweep_cli.py --repository .` from an
`agent-helper-scripts` checkout. Exit status `2` means the scan was incomplete,
not that the namespace is clean. See the
[documentation style guide](documentation-library/documentation-style-guide.md#checking-the-adr-serial-namespace-before-publication)
for the tie-break and the visibility limits.

## Documentation

Changes that alter skill discovery, installation, or naming belong in
[the users' guide](docs/users-guide.md). Changes to validation tooling,
Makefile targets, or development dependencies belong in
[the developers' guide](docs/developers-guide.md).
