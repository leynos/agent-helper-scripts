---
name: comenq-coderabbit
description: >-
  Run managed CodeRabbit review and remediation loops through comenq until
  findings reach evidence-backed convergence.
---

# CodeRabbit reviews via comenq

Use the managed queue for new full reviews and retries. Repair valid findings,
reply to every thread with `@coderabbitai`, then reconcile the current
pre-merge checks. A posted request, completed review, resolved thread,
approval, green CI, and successful integration are different facts. Never
substitute one for another.

This is a portable distribution of the review workflow, extended with the
September 2026 implementation-postmortem lessons. Deployment-specific hosts,
sockets, credentials, seat limits, and approved identities remain installation
configuration, not defaults supplied by this skill. Do not copy credentials
into comments or evidence records.

Use this workflow for review requests, queue delays or duplicate reviews, clone
or service failures, stale pre-merge tables, documentation-coverage disputes,
unresolved threads, stale CHANGES_REQUESTED decisions, review evidence
invalidated by a restack, and agent-team triage and remediation of findings.

## Read the relevant recovery guide

Read [Failure modes and recovery](references/failure-modes-and-recovery.md)
whenever execution is incomplete, feedback recurs, a percentage is disputed, a
review decision disagrees with thread dispositions, or the candidate changes.
Each case separates the recorded incident, recovery, and evidence needed to
exit.

[Evidence and rehearsal](references/evidence-and-rehearsal.md) contains the
handoff and reconciliation templates, incident references, and offline
scenarios for checking this workflow. Historical counts and outcomes are
examples, not current PR status or estate-wide thresholds.

## Why the first review can be rate limited

On a busy shared host, expect CodeRabbit to report `Review rate limited` on the
first automatic review or after a push. An initial refusal is a normal wait.
Queue wait time is never an intractable blocker, even when the ETA moves or
several observation windows expire.

The shared deployment uses paid CodeRabbit seats, each limited to one review
per hour. Two different orders matter:

- **Requests** normally leave the queue in first-in, first-out (FIFO) order.
  Agents keep their place by waiting on the same queue ID. Racing to post at
  the next reset or deleting and requeuing defeats that coordination.
- **Seats** take turns in round-robin order. The dispatcher rotates through
  the paid seats, so successive requests can use different seats. An hour is
  the per-seat allowance, not a promised wait for any individual PR.

Check the live queue for the posting estimate. A service reset time says when a
limit may clear. It cannot say how many requests are ahead. On other
deployments, check the configured allowance and dispatcher policy.

## Connection and routing

Use the existing authorized daemon and account configuration. On its host, call
`comenq` locally. Elsewhere, use the configured SSH host only when authorized.
Do not start a second daemon, select another seat, change cooldowns, or read an
alternate token to work around a queue delay or connection failure.

The examples below use the managed queue interface documented by the deployed
skill: `list`, `put`, `hist`, and `del`. Confirm the installed interface from
its source or an approved non-mutating probe. A different CLI is a deployment
issue, not permission to install or invoke a guessed replacement.

```bash
comenq list
comenq hist -n 20
```

Before any formal review dispatch, verify the live PR is ready, not draft. When
`pr-babysitting` owns delivery, follow its
[assessment and readiness order](../pr-babysitting/SKILL.md#5-assess-applicable-delivery-gates-then-mark-green-drafts-ready).
An unanswered completeness/correctness or proof question is a pending chat
assessment, not a formal review request; never enqueue that conversation. Use
its
[response-wait procedure](../pr-babysitting/references/awaiting-coderabbit.md)
instead. A draft-skip notice does not justify dispatching a review on a draft.

After readiness, inspect the current head's `CodeRabbit` commit status and the
rate-limit notice in CodeRabbit's summary issue comment. The status state is
`success` even when nothing was reviewed, so read its description, such as
`Review rate limited`, `Review paused`, or `Review completed`. CodeRabbit does
not report through a check run. Await an active or automatic review instead of
duplicating it; use this queue for a current explicit review rate limit, or a
separately diagnosed and authorized formal-review recovery. An absent status or
check is not proof of rate limiting. Each push to a ready PR starts a new
incremental review that can be rate-limited again: re-read both signals for the
new head and queue at most one request per rate-limited candidate. Verify
readiness again immediately before enqueueing. When `pr-babysitting` owns
delivery, use its
[formal-review observation procedure](../pr-babysitting/references/awaiting-coderabbit.md#formal-review-after-readiness).

Before enqueueing, inspect both the pending queue and recent PR activity. Reuse
an existing request rather than adding another. Record the intended repository,
PR, base/head commits, queue ID, selected posting identity when observable, and
ETA. The comment body does not pin a review to a commit: verify the commit that
CodeRabbit actually inspected after it runs.

```bash
comenq put OWNER/REPO PR_NUMBER "@coderabbitai review"
```

Use `comenq await` to wait in the foreground for a queued comment to be posted.
Confirm its arguments with `comenq await --help` and run
`comenq await QUEUE_ID` for the recorded ID. If the foreground wait ends early,
check the queue and history. Resume waiting on that ID if pending. Comment
posting does not mean CodeRabbit has completed the review; continue observing
the review on the intended candidate after the comment is posted.

When the session runs under Lody, prefer a Lody automation wait to a long
`comenq await`, because a queued request can sit for longer than one turn.
Register the comenq template in
[waiting through Lody automation](../pr-babysitting/references/lody-automation-waits.md#a-queued-comenq-request-has-left-the-queue),
then end the turn. The predicate is `comenq isdone QUEUE_ID`: exit `0` means
the request was posted or removed (read standard output, because a removed
request was not necessarily posted), `1` that it is still queued, and `2` that
it could not tell, which is neither done nor not done. Done means the comment
was posted, not that CodeRabbit has reviewed. `isdone` needs a `comenq` and
`comenqd` that have it, and older ones exit `2` with a message. Run
`comenq isdone QUEUE_ID` once before registering: on
`unrecognized subcommand 'isdone'` or `comenqd is too old for isdone`, register
the `comenq list` template instead, which matches the identifier exactly; the
predicate does not fall back by itself. Lody runs the predicate without
`XDG_RUNTIME_DIR`, so pass the daemon socket with `--socket`. On the wake,
confirm the outcome, then wait for the review itself with the formal-review
template. The predicate runs on the Lody host and reaches only a local daemon:
when the queue is on another host, keep the foreground `comenq await` over the
SSH route below.

For remote invocation, preserve the comment body as one remote argument. Use
the configured host in place of the placeholder:

```bash
ssh CONFIGURED_QUEUE_HOST \
  'comenq put OWNER/REPO PR_NUMBER "@coderabbitai review"'
```

Do not send a new full review through a direct GitHub comment or a personal bot
identity. Focused replies to existing findings or pre-merge rows are a
different operation: use only the project's already authorized reply route and
identity. An available credential does not authorize that route. If it is
unspecified, retain the response draft and ask the designated owner to route it.

When `pr-babysitting` owns delivery, its
[manual-comment identity contract](../pr-babysitting/SKILL.md#manual-comment-identity-contract)
explicitly specifies that route: the owner-provisioned pool of accounts other
than the lifecycle account is authorized for in-scope manual comments. Do not
reinterpret those accounts as unauthorized merely because they differ from the
repository owner or normal CLI identity, and do not ask again solely about that
difference. This comment authorization does not extend to this queue's
dispatcher or to lifecycle mutations. Keep the managed queue's identity and
cooldowns unchanged.

Use live queue ETA and service activity rather than fixed cooldown assumptions
or minute-by-minute polling. Priority changes require the queue owner's policy
and a recorded blocking dependency. A pending handoff must say it is pending;
it is not a completed review or a promise of an unscheduled background check. A
registered Lody wait is a scheduled check: name its wait ID in the handoff.

## CI wait transport

For hosted pull-request CI, use the
[PR CI wait](https://github.com/leynos/agent-helper-scripts/blob/main/skills/pr-babysitting/references/operations.md#wait-for-pr-ci)
procedure. It prefers
[`vk watch`](https://github.com/leynos/agent-helper-scripts/blob/main/skills/pr-babysitting/references/operations.md#prefer-vk-watch)
when it is installed and set up, then GitHub Event Streams for an eligible
check-suite wait, and retains bounded polling for standalone Actions runs,
older CLIs, unavailable preview access, runtimes without live listener output,
and commit statuses the stream does not carry. Under Lody, one complete
foreground round of that order comes first; a CI wait still pending after it
moves to a Lody wait, as the
[Lody wait reference](https://github.com/leynos/agent-helper-scripts/blob/main/skills/pr-babysitting/references/lody-automation-waits.md)
describes.

A passing `vk watch` covers CI only: it does not replace `comenq await` or
reading the review surfaces. The SSE wait observes CI only. A check-suite event
is not a completed review and does not authorize dispatch, readiness, or merge.
Read CodeRabbit's current-head commit status and its description, the
substantive replies in every affected thread, and comenq queue delivery as
separate evidence. Green CI does not substitute for any of them.

## The review-response loop

1. Establish the intended base/head and changed paths. Have a scrutineer agent
   run the repository's required deterministic gates under its existing
   gate-ownership rules and summarize the results. Keep failed or superseded
   evidence labelled separately from the accepted run.
2. Commit and publish only the validated scope. Confirm the remote head matches
   the intended candidate. Use [GitHub stacks](../github-stacks/SKILL.md) for
   stack mechanics; a replay requires fresh candidate verification.
3. Inspect pending requests, queue history, and automatic review activity. Queue
   one full review only if the current candidate still needs one. Keep its ID
   and ETA; delivery of the comment is not completion of the review.
4. Read execution warnings as well as findings. A clone failure, missing
   required inspection, or inconclusive check cannot establish a clean review.
5. Use a wyvern agent team to verify each finding against the current source
   before assigning repairs. Fix only still-valid issues; skip unnecessary
   changes with a brief evidence-backed reason. Explain a different remedy when
   the finding is valid, but its proposed implementation is wrong. Follow the
   [delegation workflow](#delegate-verification-repair-and-validation); do not
   weaken a test, safety boundary, or required policy to satisfy a suggestion.
6. Group duplicate reports by underlying defect for implementation, but reply to
   every affected thread with `@coderabbitai`, the relevant commit or path, and
   the disposition. Do not infer that a reply was received or a thread resolved.
7. After inline dispositions are complete, fetch the live walkthrough comment
   and reconcile both warning and error rows against the current candidate and
   already answered threads. Use a focused evidence-backed follow-up for a
   stale row rather than reflexively requesting a full review.
8. Independently read the current review decision, unresolved threads, required
   check results, and remote head. If any required state remains unresolved or
   unknown, stop before merge and record precisely what is missing.

Repeat implementation and validation when a real defect remains. Request
another full review only when the remaining inspection need warrants one; a
corrected comment, title, percentage, or stale table alone does not
automatically require it. Preserve the actual scope of any earlier substantive
review.

## Delegate verification, repair, and validation

Use a wyvern agent team to verify every inline finding and pre-merge row
against the current code before editing. Keep this reconnaissance read-only:
inspect implementations, callers, contracts, tests, and documentation, and
record the current base/head, finding ID, evidence, and disposition. Ask the
scrutineer to execute any reproductions needed to decide validity. An old
comment anchor alone neither invalidates a finding nor proves that it still
needs work.

Fix only still-valid issues. Skip stale, already-fixed, duplicate, or incorrect
repair requests with a brief reason and evidence; duplicate reports still need
individual replies linked to the one underlying repair. Uncertainty is not a
reason to mark a finding resolved or silently discard it: keep it pending and
use the
[uncertain-comment template](references/evidence-and-rehearsal.md#uncertain-comment-disposition).

For large volumes of verified findings, use journeyman and artisan/scribe agent
teams. Group work by underlying defect and affected boundary, assign bounded
batches with explicit file ownership, and avoid competing edits to the same
files. Journeymen own substantive implementation repairs; scribes own
documentation repairs; artisans handle repeated mechanical changes that need an
agent. Keep the supervisor responsible for integration and final dispositions.

Prefer automated fixes and codemods for repeated transformations wherever they
can express the intended change safely. Restrict them to verified findings and
owned paths, preview their diff, and check representative cases before applying
a batch. Do not apply a repository-wide replacement merely because several
comments look similar. Preserve public contracts and avoid unrelated formatting
or refactoring.

For smaller sets, use scribe agents for documentation issues and artisan agents
for repeated mechanical work that cannot be addressed with codemods. Route any
remaining substantive implementation repair to its owning journeyman rather
than treating it as a mechanical substitution. In every case keep changes
minimal, record a brief reason for each skipped repair, and validate the result.

Use a scrutineer agent for execution of tests and summarizing the results. Give
it the exact candidate and relevant focused tests plus required repository
gates. Preserve exclusive sequential ownership of shared build/test resources;
workers must not start competing gates. Its summary must identify the
candidate, commands, exit statuses, passed/failed/skipped results, log
locations, and any unexecuted or unavailable checks. Keep inspection claims
separate from execution evidence. After a repair or replay changes the
candidate, renew the relevant verification and validation before claiming
convergence.

## Collect all review surfaces

The walkthrough and pre-merge table live in a top-level issue comment that may
be edited in place. Inline findings, replies, review submissions, thread
resolution, and required checks are separate surfaces. Read each relevant one.

The following are read-only GitHub queries with placeholders to replace:

```bash
gh pr view PR_NUMBER --repo OWNER/REPO \
  --json headRefOid,baseRefOid,reviewDecision,mergeStateStatus,statusCheckRollup
gh api --paginate repos/OWNER/REPO/pulls/PR_NUMBER/reviews
gh api --paginate repos/OWNER/REPO/pulls/PR_NUMBER/comments
gh api --paginate repos/OWNER/REPO/issues/PR_NUMBER/comments
```

Use the GraphQL `reviewThreads` connection for `isResolved` and `isOutdated`.
Paginate the entire thread list and, where necessary, each thread's comments;
outer pagination does not complete a capped inner connection. An absent reply
in a partial page is not proof of an unanswered thread. An outdated thread is
not necessarily resolved or irrelevant.

Track handled IDs to avoid duplicate replies, but re-read edited walkthroughs
and current review state. A highest-seen comment ID does not detect edits to an
older comment. Retain original evidence URLs and timestamps when stripping
boilerplate for reading.

Use a review submission's `commit_id` to identify that review's candidate. An
inline comment's `original_commit_id` identifies its original anchor, not proof
of what a later follow-up inspected. Recheck older findings against the new
tree rather than assuming that an old anchor makes them false.

Use the shared
[review index and scratch ledger](../pr-babysitting/references/review-index.md)
to record checked paths, omissions, and conclusions for the actual candidate.
Begin standalone responses with their source permalinks. Ask CodeRabbit to link
the sources and evidence in return, name the reviewed candidate, and state the
disposition and reassessment limits for each item. If the reply lacks these
details, record what remains pending and reconcile through the existing
[comment routes](../pr-babysitting/references/comments.md).

## Dispositions and convergence

Treat both warning and error rows as requiring an explicit disposition;
warnings are not optional or aspirational. Mark a row resolved only with
evidence. Mark inherited findings with their comparison and owner; unchanged
test bytes alone do not prove unchanged runtime causality. Argue incorrect or
contradictory recommendations with source or tests. For genuinely out-of-scope
work, look for an existing GitHub issue and reference it, or propose one if
none exists. Do not silently dismiss the work or create duplicate issues.
Observability (o11y), code safety, documentation, and validation coverage for
changes made by this PR remain in scope, even when the implementation change is
small.

Use the
[pre-merge checks template](references/evidence-and-rehearsal.md#pre-merge-checks-reconciliation)
with the live failed checks heading and rows when asking whether repairs have
addressed them. For a comment whose disposition remains uncertain, reply in its
thread using the
[uncertain-comment template](references/evidence-and-rehearsal.md#uncertain-comment-disposition).
Both request an AI agent prompt for remaining work. Verify any returned work
against the current code before assigning it; a generated prompt is not an
instruction to apply unverified changes.

For an inconclusive row, perform the missing bounded validation where possible
and submit its evidence. Do not claim that local evidence retroactively
completed a failed hosted inspection. Required service coverage still needs an
explicit accepted disposition through the existing review policy.

Do not tick an Ignore checkbox, suppress a required check, dismiss a review,
manually approve on the bot's behalf, or bypass branch protection to make the
status look green. Resolved inline threads and no new comments do not imply
`APPROVED`; stale `CHANGES_REQUESTED` needs explicit reconciliation and
read-back.

Convergence requires evidence-backed dispositions for all required findings,
adequate completed inspection of the candidate, the required current review
state, and green required checks on the intended head. Read-only checking does
not grant authority to merge; the designated owner retains that decision.

After any rebase, server replay, or relevant new commit, record the new
base/head and treat previous merge eligibility as stale. Retain prior evidence
for its actual scope, run the required new-candidate gates, and establish the
inspection needed for the new delta. Never relabel an old full review as a new
one.

After an authorized merge, verify the landed commit and required integration
jobs separately. A green PR or approval cannot discharge a failing main job.
Unexpected mutation, incomplete preservation, source/artefact disagreement,
unknown review coverage, or a mismatched head triggers an andon: stop
advancing, preserve evidence, and return the unresolved boundary to its
designated owner.

## Installation boundary

`install-skills` copies immediate skill directories into the agent skill paths.
This directory therefore supplies the `comenq-coderabbit` name in this
repository. Before rollout, compare any independently installed copy with this
distribution and choose one authoritative version. Keep approved connection and
identity settings in deployment configuration; do not rely on installer
ordering to combine two different copies. This change does not modify another
skill repository, install the queue service, or authorize new account access.
