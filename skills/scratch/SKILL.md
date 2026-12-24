---
name: scratch
description: >-
  Create, audit, migrate and retire repository scratch sidecars; excludes linked
  Git worktrees and system temporary files.
---

# Repository Scratch Sidecars

Keep a project's scratch data in the sibling `<repository>.scratch`, and linked
worktrees in `<repository>.worktrees/`. Placement does not make data
disposable: authority to delete is separate from authority to create or use. Use
`git scratch` rather than handwritten manifests; see
[the layout contract](references/layout.md) for the manifest and for hosts
without the command.

## Choose the right location

- `<repository>.scratch/experiments/`: clones, extracted trees and prototypes.
- `<repository>.scratch/recovery/`: the only copies of unpublished work.
- `<repository>.scratch/evidence/`: test logs, review reports and captures.
- `<repository>.scratch/cache/`: reproducible downloads and generated data.

Data that need not outlive the session belongs in the system temporary
directory, and build output in the project's build cache. Keep credentials and
unredacted secrets out of scratch.

## Create and change tasks

The default root is the current checkout with `.scratch` appended, which is
wrong in a linked worktree. Always pass `--root` with the main checkout's
sidecar there; Git lists the main checkout first (check the name if that entry
is a bare repository):

```shell
root="$(git worktree list --porcelain -z |
  { IFS= read -r -d '' first && printf %s "${first#worktree }.scratch"; })"
: "${root:?not in a Git repository}"
git scratch create experiments issue-42-probe --root "$root" \
  --purpose "Reproduce issue 42" --issue 42
git scratch create cache issue-42-deps --root "$root" \
  --purpose "Downloaded dependencies" --reproducible
git scratch create recovery pr-7-rebase --root "$root" \
  --purpose "Old head of PR 7" --verification "git bundle verify passed"
git scratch update experiments issue-42-probe --root "$root" --hours 72
git scratch update experiments issue-42-probe --root "$root" --to evidence
git scratch audit --root "$root"
```

Create the task before producing data. It expires after 48 hours unless
`--hours` says otherwise, and `update --hours` renews it from now. A `cache`
task needs `--reproducible` and a `recovery` task `--verification`; recovery
cannot be downgraded. For existing material, run
`git scratch inventory DIRECTORY`, then
`git scratch migrate CATEGORY TASK SOURCE --purpose TEXT --root "$root"` for
one reviewed item at a time, never a registered worktree. `update --to`,
`migrate` and `clean` refuse while a same-user process cannot be inspected: pass
`--reviewed-pid PID` for each only after checking that it is unrelated.

Before retiring an experiment, publish wanted source changes and promote unique
work to `recovery` or `evidence`. A clean working tree does not prove
publication: check unpushed and detached commits, submodules, untracked files
and ignored data.

## Clean up safely

Treat cleanup as a reviewed deletion operation:

1. Run `git scratch audit --root "$root"`; with the wrong root an empty audit
   looks like a clean one. Stop if an unclassified path has no known owner.
2. Detect processes whose current directory, open workspace or watcher lies
   inside a candidate. Coordinate their shutdown; do not kill another task.
3. Inspect Git repositories and recovery artefacts for unpublished or unique
   work. Promote anything still needed before deletion.
4. Check expiry and retention policy. Expiry makes data due for review; it
   never authorizes deletion. An `active` task must first be reclassified.
5. Produce an exact dry-run list with path, category, size and deletion reason.
   `git scratch clean CATEGORY TASK --root "$root"` previews one task and
   prints a token when nothing blocks it.
6. Delete only reviewed candidates with `--confirm TOKEN`; recovery data also
   needs `--authorize-recovery`. Repeat any `--reviewed-pid` on both preview
   and confirmation.
7. Run `git scratch audit --root "$root"` again and report what was removed,
   retained and failed.

Routine cleanup may remove reviewed expired experiments and reproducible cache
entries. It must not remove `recovery/` material without explicit authorization
for those exact recovery items. Evidence follows its stated retention policy,
subject to active review, incident and audit needs.

Cleanup refuses symlinks, mounts and special files. Before removing anything by
hand from such a task, find and unmount every mount inside it, following
[retiring a task that holds links][retire].

[retire]: https://github.com/leynos/git-donkey/blob/main/docs/users-guide.md#retiring-a-task-that-holds-links

## Report the result

After creating a task, report its category, path and expiry. After cleanup,
report the deletion authority, failures, retained recovery data and space
reclaimed.
