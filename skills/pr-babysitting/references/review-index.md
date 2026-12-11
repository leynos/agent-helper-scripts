# Review index and scratch ledger

GitHub's PR, issue comments, reviews and review threads are the source of truth
for published findings, dispositions and confirmations. Use one compact PR
issue comment as the published review index and one local delivery ledger for
coordination, retained observations and pending work.

## Find or recover the ledger and index

Use the [scratch skill](../../scratch/SKILL.md) and its
[layout and manifest contract](../../scratch/references/layout.md). In a linked
worktree, locate the main checkout with `git worktree list --porcelain` and use
its sibling sidecar. Use `active/pr-<number>-review/` for the ledger, ownership
and unposted drafts, and `evidence/pr-<number>-review/` for retained logs and
captures. Set the owner, purpose, retention and candidate provenance in each
task's `scratch.toml`. Coordinate writes with the current owner and record
ownership changes during handoff. Keep credentials out of both areas.

Read all relevant GitHub discussion pages before relying on a ledger entry or
creating an index. Find the existing index by the agreed comment ID or the
`<!-- pr-review-index -->` marker. Verify that the matching comment belongs to
this PR and is the maintained index. Coordinate with the index owner when there
are competing matches or the current identity cannot edit the comment. Save the
index ID and URL after readback and update that comment in place.

Run `scripts/review_index.py find` over the saved paginated comment JSON before
creating an index. It reports `absent` with `create`, `found` with `update` or
`coordinate`, and `competing` with `coordinate`. Use `rebuild` after a lost
ledger to recover the published rows while keeping unsent drafts pending. Use
`confirmation` to report whether each recovered finding's confirmation still
covers the candidate pair. Pass any GitHub findings not yet in the index to
`rebuild` so recovery preserves them. Pass `--no-edit` to `rebuild` when the
current identity cannot edit the selected index, and coordinate with the index
owner before recovery. The helper never posts or edits; publish through the
comment routes below.

To update the index in place, select the comment-token whose login matches the
index author, scope it to the PATCH, and read the body back. The posting helper
only creates comments, so use the same token-selection and identity rules with
`gh api --method PATCH repos/<owner>/<repo>/issues/comments/<id> -F
body=@<file>`.
Never print the token.

If the ledger is lost, rebuild it from the current GitHub objects and available
local execution evidence. Preserve findings whose disposition is unknown. Label
any recovered local result as local and any unsent draft as pending. Publish
only through the existing
[comment routes and identity contract](comments.md#route-and-identity-rules).
An ambiguous create or edit requires a fresh readback before retrying.

A persisted `conflicted` flag is not cleared by recovery. To reconcile it, read
the finding's retained `github_*` observations and conflict messages, update
the published index or the GitHub evidence, then edit the handoff to align its
primary confirmation, candidate, disposition, request and confirmation notes
with the reconciled row, remove `conflicted`, the reconciled `github_*` fields
and the stale conflict messages, and preserve the old evidence. When the
reconciled row keeps an unrecognized confirmation cell as a note and the
handoff carries a different note, keep both observations and align the note
list so the next rebuild does not report the same notes conflict. Rebuild only
after the evidence is reconciled, and never clear the flag without recording
the resolution.

When `rebuild` uses `--prior-conflicts`, remove resolved messages from that
input as well as from the handoff; otherwise they are reintroduced into the
rebuilt ledger.

## Maintain the published index

Include the repository, PR, full head/base and last reconciliation time. Name
the pull request on its own line as `PR: #<number>`, so a lookup selects the
complete number rather than a prefix. Link each stable source object and keep
the table short.

| Finding                             | Disposition                                                      | Evidence or follow-up                                    | Confirmation                                                 |
| ----------------------------------- | ---------------------------------------------------------------- | -------------------------------------------------------- | ------------------------------------------------------------ |
| Original source permalink and label | Fixed, rejected, deferred, awaiting clarification, or superseded | Repair commit, evidence, follow-up issue, or replacement | Request and reviewer response links, pending, or unavailable |

- Keep the original scope and severity where supplied. Reconcile new
  observations by object identity, processed revision and candidate. For a
  banner edited in place, read the changed body and update the affected rows.
  Link any materially superseded finding to its replacement.
- Record a published repair separately from a reviewer's confirmation.
  A resolved thread without a supported disposition remains unexplained.
  Confirmations carry the candidate they covered. A confirmation covers both
  the base and head of the candidate it assessed, so a retarget that changes
  the base invalidates it even when the head is unchanged. After a push or
  retarget, retain old evidence for that revision and check what needs
  reassessment.
- When several findings share one source banner, add a short label after the
  permalink; the source and label pair is the finding identity.
- Write confirmation cells as
  `<response permalink> for <base>..<head>; request: <request permalink>`,
  `pending`, or `unavailable`, so `scripts/review_index.py rebuild` can recover
  the binding and both links. A pending cell may carry its request link; retain
  that link without treating it as a confirmation.
- If an agreed index ID is not present, report it and coordinate rather than
  selecting another index.
- Recovery rejects an index whose table header is not recognized rather than
  returning no findings.
- When a supplied GitHub finding carries evidence or a candidate-bound response
  the index does not, preserve it beside the published state rather than
  overwriting the disposition.
- Reject duplicate supplied finding identities and report competing request
  links rather than producing a lossy ledger.
- Report a supplied disposition or candidate that differs from the published
  record, and retain an unbound response URL as evidence without treating it as
  confirmation.
- Report a confirmation conflict when a supplied response or candidate differs
  from the published pair, including a bound response edited to an unbound one.
- A supplied finding with no index row is retained but reported conflicted;
  a supplied record alone never confirms. Restore the row or reconcile first.
- An unrecognized confirmation cell becomes `unavailable` and keeps its
  original text as a note, so it can be reconciled without blocking a handoff.
- Link evidence for a rejection. For a deferral, link the maintainer's
  authorization and the follow-up issue, and ensure that issue links the
  original finding. Apply the existing readiness and merge rules.
- Record the reviewer or tool, exact revision, inspected paths, conclusion
  and omissions. Identify partial reviews, skipped files, paused reviews,
  quotas and unavailable reassessment. A focused confirmation covers its named
  scope. Record absent source links or missing confirmations as gaps.
- Link each standalone response to the exact sources it answers via the
  [comment templates](comments.md#standalone-responses). Reply to inline
  findings in their native threads and link those threads from the index.
  Preserve the original finding and update the index with links to its
  disposition and confirmation.

At closeout, publish consequential decisions and link the index in the final
readiness record. Reclassify retained evidence and follow the scratch retention
rules. Keep evidence required by an active review or audit, including after a
merge or an expiry date.
