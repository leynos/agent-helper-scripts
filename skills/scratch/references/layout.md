# Scratch sidecar layout and manifest contract

Use this contract when establishing a repository scratch sidecar or deciding
whether its contents can be retired.

## Layout

For a repository at `~/Projects/Example`, use:

```text
~/Projects/
|-- Example/
|-- Example.worktrees/
`-- Example.scratch/
    |-- README.md
    |-- active/
    |-- recovery/
    |-- evidence/
    |-- experiments/
    `-- cache/
```

The category directories have distinct meanings:

| Category      | Contents                                                                            | Default cleanup rule                                                                    |
| ------------- | ----------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `active`      | Session hand-offs and temporary coordination state that do not fit another category | Retain while owned; reclassify when the task ends                                       |
| `recovery`    | Git bundles, binary patches, untracked-file archives and verified recovery receipts | Explicit item-by-item authorization only                                                |
| `evidence`    | Gate logs, review reports, reproduction captures and decision inputs                | Remove after recorded retention when no review, incident or audit still depends on them |
| `experiments` | Standalone clones, extracted source trees, apply checks and disposable prototypes   | Remove when expired, inactive and checked for unique work                               |
| `cache`       | Reproducible downloads and generated data                                           | Remove when inactive and affordable to rebuild                                          |

`active` is a coordination category rather than a dumping ground. Move durable
recovery or evidence out of it at task closeout.

Keep `README.md` short. State who owns the sidecar, how task identifiers are
chosen, which retention durations apply locally and how cleanup is authorized.
Do not duplicate individual task manifests in it.

## Task directories

Group files by task below a category:

```text
Example.scratch/
|-- recovery/
|   `-- pr-123-rebase/
|       |-- scratch.toml
|       |-- old-head.bundle
|       `-- working-tree.patch
`-- experiments/
    `-- issue-456-parser-probe/
        |-- scratch.toml
        `-- checkout/
```

Task identifiers should be stable and meaningful. Prefer `pr-123-rebase`,
`issue-456-parser-probe` or `session-<id>-<purpose>` over timestamps alone. Add
a suffix only to distinguish concurrent attempts.

## `scratch.toml`

Every task directory holds one `scratch.toml`, written by `git scratch`:

```toml
schema_version = 1
owner = "codex-session-id"
purpose = "Rehearse PR 123 rebase and preserve its old head"
source_repository = "/home/user/Projects/Example"
created_at = "2026-09-20T12:00:00Z"
expires_at = "2026-10-04T12:00:00Z"
retention = "recovery"
reproducible = false
related_pull_requests = [123]
related_issues = []

[provenance]
source_ref = "refs/heads/feature/example"
source_commit = "0123456789abcdef0123456789abcdef01234567"
capture = "git bundle plus binary working-tree patch"
verification = "bundle lists source commit; patch passes git apply --check"
```

Required fields are `schema_version`, `owner`, `purpose`, `source_repository`,
`created_at`, `retention` and `reproducible`. Use RFC 3339 UTC timestamps,
ending in `Z` or `+00:00`; the command writes `+00:00`. The optional fields are
`expires_at`, `related_pull_requests`, `related_issues` and `provenance`. The
command always sets `expires_at` when it creates a task, records `reproducible`
as false and `owner` as the login name unless told otherwise, and writes a
related list only for `--issue` or `--pr`, replacing it on update. It keeps
fields it does not know.

For `retention = "recovery"`, the structured `[provenance]` table is required
and its `verification` field must be a non-empty string. The `source_ref`,
`source_commit` and `capture` fields are optional. For non-recovery material,
`provenance` may be omitted when no source-specific provenance is needed. A
`cache` task must be reproducible.

Allowed retention values are `active`, `recovery`, `evidence`, `experiment` and
`cache`. The value should agree with the parent category. A mismatch blocks
automatic cleanup until a person or owning agent resolves it.

Use `provenance` for data whose value depends on a particular ref, commit,
input, tool version or capture method. Recovery material must describe how its
contents were verified. Reproducible data should name the command or source
needed to rebuild it.

## Hosts without a current `git scratch`

The command is current when `git scratch update --help` says that an update
without a category change reads only `scratch.toml`. If the command is missing,
create the task directory and write the manifest above by hand, with
`expires_at` 48 hours ahead unless there is a reason for another time. Edit the
manifest by hand to renew it. An older command still creates and cleans tasks,
but its update inspects the task even without a category change, so it refuses
one that holds links, or one while a same-user process cannot be inspected and
has no `--reviewed-pid`. Edit the manifest by hand where it refuses. Without
the command, promote a task by moving its directory and changing `retention`,
and clean up by following the skill's review steps. Hand-made tasks follow the
same review and authorization rules.

## Retention and deletion decisions

Evaluate candidates in this order:

1. **Ownership:** An active owner, process or watcher blocks deletion.
2. **Classification:** Missing or invalid manifests require manual review.
3. **Uniqueness:** Unpublished commits, working changes, untracked files and
   sole recovery copies block deletion until preserved or discarded explicitly.
4. **External dependency:** Active pull requests, incidents, audits or reviews
   may extend evidence retention.
5. **Expiry:** Only then does the expiry timestamp make the path eligible.
6. **Rebuild cost:** Cache cleanup may still be deferred when regeneration is
   unusually expensive.

The cleanup preview should be machine-readable when practical and include, at
minimum, the absolute path, category, owner, size, expiry, Git state and reason
for the proposed action. Preserve that preview as evidence when the deletion is
large or discards explicitly authorized recovery data.

## Migration from a flat projects directory

Inventory before moving anything. Classify registered worktrees separately from
standalone Git repositories, ordinary directories, symlinks and files. Do not
infer safety from a filename such as `offline`, `review`, `proof` or `old`.

Move related artefacts into one task with `git scratch migrate` and verify that
paths recorded inside patches, receipts or scripts remain meaningful. Keep
registered worktrees under the worktree manager's layout. After migration, the
projects directory should contain the repository, its `<repository>.worktrees`
sidecar and its `<repository>.scratch` sidecar rather than a flat collection of
project-prefixed artefacts.
