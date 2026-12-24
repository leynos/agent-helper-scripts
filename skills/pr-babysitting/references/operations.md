# Observation and merge

These are examples for a runtime with authorized access. Replace placeholders;
do not execute mutations while merely drafting or inspecting this skill. Local
repository instructions and the installed companion skills remain controlling
for their respective operations.

## Read the candidate and separate GitHub surfaces

```bash
gh pr view PR_NUMBER --repo OWNER/REPO \
  --json state,isDraft,headRefName,headRefOid,baseRefName,baseRefOid,\
mergeable,mergeStateStatus,reviewDecision,statusCheckRollup

gh pr checks PR_NUMBER --repo OWNER/REPO

gh api --paginate repos/OWNER/REPO/pulls/PR_NUMBER/reviews
gh api --paginate repos/OWNER/REPO/pulls/PR_NUMBER/comments
gh api --paginate repos/OWNER/REPO/issues/PR_NUMBER/comments
```

The multi-line `--json` argument above is one shell word. Do not inspect only
`gh pr checks --required`: a current non-required red result also needs
attention. Read workflow runs, check runs, and commit statuses where needed to
establish provenance and rerun/supersession. Record the workflow event and the
PR head/base associated with any synthetic merge result.

Use GraphQL `reviewThreads` for `isResolved` and `isOutdated`. Paginate both
the outer connection and each capped inner comments connection; the REST
comment listing alone does not prove that all threads are resolved. Re-fetch
CodeRabbit's known first issue-comment ID to detect edits:

```bash
gh api repos/OWNER/REPO/issues/comments/COMMENT_ID
```

Prefer actual author login and verified app identity over text in comment
bodies. The observed review identities are `coderabbitai[bot]`,
`sourcery-ai[bot]`, `chatgpt-codex-connector[bot]`, and
`codescene-access[bot]`. Rate-limit, unavailable service, skipped-draft, and
clone-failure messages are execution status, not clean review findings.
CodeRabbit's progress is the `CodeRabbit` commit status on the head, read
through `repos/OWNER/REPO/commits/HEAD_SHA/status`, not a check run; see
[formal review observation](awaiting-coderabbit.md#formal-review-after-readiness).

## Wait for PR CI

Use one transport-selection procedure for hosted pull-request checks. Prefer
[`vk watch`](#prefer-vk-watch) when it is installed and set up; when it is not,
or it exits 3 or 5, prefer GitHub Event Streams when the pull request is on
github.com, `gh` is 2.105.0 or later, Event Streams preview access is enabled
for the authenticated account, and the runtime can run the joined background
observer loop below, read its local logs, and stop the listener during the
call. Use the [bounded polling fallback](#bounded-ci-polling-fallback) for
standalone Actions runs, exact-commit or post-merge jobs, older CLIs,
non-github.com hosts, accounts without preview access, runtimes that cannot run
the joined observer loop, and waits whose only coverage is required commit
statuses, which the stream does not carry. For an eligible PR with Actions
checks and an uncovered required status, keep the stream for the Actions checks
and poll only the uncovered status; reserve full polling for a wait with no
eligible stream coverage. Check `gh --version` before selecting the stream; an
older CLI uses the fallback.

### Prefer `vk watch`

`vk watch` is optional. It needs the `vk` command and a GitHub App installation
set up as described in
[the vk users' guide](https://github.com/leynos/vk/blob/main/docs/users-guide.md#set-up-the-github-app).
Use it for a github.com pull request only when `vk watch --help` succeeds and
lists `--required`; do not decide from the `vk` version, because the subcommand
is newer than some releases. Without it, use the paths below.

Run the wait with the `scrutineer-vk-watch` script, which `install-sub-agents`
installs in `~/.local/bin`. Set `head_sha` and `base_sha` (the candidate's full
40-character head and base SHAs), `pr_url`, `evidence_dir` (an existing
directory) and `vk_deadline`, then run it. `vk_deadline` is the time the
observation must end, as Unix seconds, for example
`vk_deadline=$(( $(date +%s) + 600 ))`. The script works out the time left
before every invocation, including the rerun, and gives `vk watch` that much as
`--timeout`, in whole seconds and never more than 24 hours, the longest
`vk watch` accepts. It keeps stdout, stderr and the exit status of every
invocation in `evidence_dir`, reruns once without `--required` when the base
requires no checks, and, because `vk watch` pins the head but not the base,
reads the live head and base once after a pass, within what is left of the
budget, and reports `superseded` if either differs from `head_sha` or
`base_sha` (an unreadable identity reports `pass-incomplete`, as does a budget
with no time left for the read). It ends by printing `vk_outcome`, `vk_status`
and `vk_run`, the number in the last invocation's file names (`vk_status` is
`none` when no watch ran). Running it again continues the numbering after the
highest number in any earlier file, so a restart keeps the earlier evidence. It
needs `jq`, and it stops and joins `vk watch` when a signal stops it.

```bash
"$HOME/.local/bin/scrutineer-vk-watch" --pr-url "$pr_url" \
  --expected-head "$head_sha" --expected-base "$base_sha" \
  --bundle-dir "$evidence_dir" --deadline "$vk_deadline"
```

The script exits 0 whenever it reported an outcome, whatever that outcome is;
read `vk_outcome`, not the exit status. It exits 2 on a usage error, which
includes a missing or malformed `--deadline` or `--expected-base`: the message
names the option, no watch ran, so correct it once. It exits 3 when a command
it needs is missing; use the fallbacks and record the code.

Act on `vk_outcome` as the exit-code list below states: `pass` is a verdict to
accept; `pass-incomplete` means read the live check set; `failed` is a verdict
whose failure logs are captured; `fallback` means use the Event Streams or
bounded polling paths, which stay with the agent; `usage` means correct the
invocation once; `superseded`, `timeout`, `interrupted` and `unexpected` are
reported. `no-budget` means no time was left to start the watch or its rerun,
so the CI evidence is incomplete: report it as such and start no watch. A
`superseded` that follows exit 0 (`vk_status=0`) is the live head or base
check: the pass belongs to an earlier candidate, so reassess the new one. Only
a timeout may be followed by a new watch, as described below.

Pass the deadline of the assignment's observation budget as `vk_deadline`: the
script sets `--timeout` from the time left, never above 24 hours, so never wrap
it in a shorter `timeout`. Run it as one foreground call that stays open until
the command exits, or as a background task when the runtime reports the task's
completion; an agent restricted to foreground work, such as the scrutineer,
uses the first. A runtime that can do neither for that long passes an earlier
`vk_deadline` and runs the script again after `vk_outcome=timeout`
(`vk_status=8`) while budget remains; the new run takes the next evidence
number. Stop a watch only through the task or process ID started for this wait;
never kill by pattern.

`vk` authenticates only as a GitHub App installation, so its reads spend the
App's request allowance, not the caller's REST quota. `--required` decides on
the checks the base branch requires: a required check that has not reported
keeps the watch waiting until the deadline, so the first check-suite completion
never ends it early, and a check that is not required cannot fail it. It needs
the App to hold `Administration: read`.

Only exit 0 and exit 1 write a result to stdout: one JSON document. Read
`verdict`, `requirements_complete`, `evidence_complete`, `counts` (including
`failed_required`), `target.state`, `target.head_sha`, and
`check_items.items[]` (each with `name`, `kind`, `state`, `required`, and `url`
when GitHub supplies one). Failed checks are listed first, and
`check_items.truncated` says whether `--limit` cut the list. Every other exit
writes nothing to stdout and one diagnostic JSON line to stderr, with `class`,
`code`, `retryable`, `message` and, for exit 8, `last_observation`. Keep stdout
and stderr in separate files and record the exit status, with one set of files
for every invocation, so a retry or a restart never overwrites the diagnostic
that caused it and each diagnostic stays evidence and the reason for any
fallback.

- 0 `satisfied`: every selected check finished with success, neutral or
  skipped. Treat it as a verdict unless `evidence_complete` is false or, when
  present, `requirements_complete` is false; `requirements_complete` appears
  only with `--required`, and an absent field is not false. If either is false,
  read the live check set.
- 1 `checks_failed`: a verdict. Capture the failure logs of every failed item,
  starting from its `url`. Without `--required`, a `failed_required` of 0 means
  only optional checks failed.
- 2 `usage`: the invocation or the host configuration is invalid. With a host
  configuration code (`host_config_missing`, `host_config_invalid` or
  `no_config_directory`), the host is not set up for `vk watch`: use the
  fallbacks at once, record the code, and do not create or edit credentials or
  configuration. For any other usage error, correct the invocation once if the
  message names it, then use the fallbacks.
- 3 `authentication`: the key, the App or the installation cannot read the
  target. Use the fallbacks and record the code.
- 4 `superseded`: the head moved. Report the earlier evidence as superseded.
  Watch the new head only when asked, with its full SHA as `--expect-head`.
- 5 `observation_unavailable`: an unsupported capability, an unreadable policy
  or an unclassifiable check. With code `no_required_checks`, the base requires
  no checks: run once more without `--required` and handle that exit as above,
  before the fallbacks. Otherwise use the fallbacks and record the code.
- 8 `timeout`: not a verdict. Report the pending items from `last_observation`
  as incomplete. Under Lody, a CI wait still pending here is the end of the
  foreground round, and the long wait that remains goes to a
  [Lody wait](lody-automation-waits.md).
- 130 `interrupted`: report it; it is not a verdict.

Exit 0 from `--required` covers required checks only. It is not CodeRabbit
approval, a completed review, resolved threads, or a pass of the non-required
checks that readiness still inspects. When those matter, run `vk watch` without
`--required` or read the live check set, and read the review surfaces
separately.

Use the Event Streams and bounded polling paths below, in that order, when
`vk watch` is not available, when it ends with exit 3 or exit 5 or with exit 2
with a host configuration code, and for standalone Actions runs and
exact-commit or post-merge jobs that are not on a pull request.

### Prefer the event stream

Record the live PR URL, base, head, and the complete applicable check set
before listening. The set includes non-required, skipped, and non-Actions
checks; do not reduce it to `gh pr checks --required`.

The observer, including its bounded preflight, shared-backoff gate, listener
lifecycle, reconciliation, rate-limit persistence, and per-call evidence, is the
`scrutineer-stream-wait` script, published once under
[`agents/scripts`](https://github.com/leynos/agent-helper-scripts/tree/main/agents/scripts)
and installed to `~/.local/bin`. Run it, with `--help` for its options and
exit statuses; do not retype it. This section defines the contract it satisfies.

Pass `--allowance` from the runtime's foreground limit (default 1800),
`--checkpoint` from the assignment (default 60), and `--reconcile-timeout`
(default 30), all in seconds. Record the expected check names for this
candidate in `$bundle_dir/expected-checks.txt`, one per line, and capture the
expected head and base. A plain entry matches a check name or commit-status
context, not a workflow name. Check the shared `status-check.backoff` and
`status-check.blocked` state before resolving the URL; while it is active,
record `stop_reason=backoff` and start no listener. A rate-limited URL read
records the shared state too. A failed copy of a non-empty expected-checks
input is an observation error, not an empty list. Run the listener as a joined
background child of one foreground observer call; the call does not return
until that child is joined. The observer reads the child's local logs,
reconciles after every attach or reconnect notice and every event, and performs
an independent status checkpoint at each interval. Each call writes to its own
`stream-call-*` directory. The listener's own timeout leaves a five-second
cleanup margin inside the selected bound. Each reconciliation reads the complete
`statusCheckRollup` from `gh pr view`, not the deduplicated `gh pr checks`
view, so duplicate names from different providers and optional failures remain
visible. If `$bundle_dir/expected-checks.txt` is non-empty, every named check
or context must appear before the set can be terminal. A `workflow::name` entry
additionally requires a check-suite app slug/name or a status creator login
from one bounded GraphQL query over the commit's `statusCheckRollup.contexts`
when the rollup row omits provider identity. That query must be complete: an
absent connection, a missing cursor, a cursor that does not advance, or more
than ten pages is incomplete evidence, not a missing check, and is left for the
next checkpoint. Each read is bounded by `reconcile_timeout_seconds` and the
remaining call deadline. A failed or timed-out `gh pr view` records
`observation-error`, as does a `gh pr checks` exit other than `0`, `1`, `8`, or
`124` or a rate-limit response named on its standard error. A `124` is the
bounded read itself, not a transport failure. A rate-limited `gh pr view` skips
the `gh pr checks` request for that checkpoint and records the shared backoff
or block; a rate-limited `gh pr checks` records the same. A `gh pr checks` exit
`8` or `124`, or an empty table, keeps the wait open until the next complete
read, because a rerun can start between the two reads. Before a terminal stop,
one bounded `gh pr view` read revalidates the live head and base; a change
records `superseded`. A changed head or base records `superseded`, never
`terminal`.

The observer polls only local log files between GitHub reads; the independent
status checkpoint is the only periodic API read. Each call writes its own
`stream-call-*` directory and points `stream-latest` at it, so a later call
does not overwrite earlier notices, events, reconciliation files, or exit
records. `wait "$listen_pid" || stream_status=$?` preserves the listener status
under `set -e`. Let `gh event listen` handle its own reconnects and
`Retry-After` backoff; do not replace them with a tight retry loop.

The listener prints `Listening for events.` when it attaches, and
`Listening for events on a new subscription.` when it recreates an expired or
missing subscription. Treat both as attachment notices. Events appear on stdout
as one CloudEvent JSON object per line. GitHub does not replay events. An
intentional stop and a transport error are different outcomes: the former
records `stop_reason=terminal`, while the latter preserves the listener's exit
status for the hand-off.

The foreground observer, not the listener, decides when to stop:

1. On every attach or reconnect notice, reconcile the live base/head and the
   complete check set before waiting for another event.
2. If every applicable check is terminal, every expected check is present, and
   the live head/base still match the recorded candidate, stop the listener and
   report the observed results. Do not wait for a suite event that may never
   arrive.
3. If the head or base changed, stop with `stop_reason=superseded` and reassess
   the new candidate from its own live state.
4. On every event, repeat the same live reconciliation. An event is a prompt to
   refresh, never a verdict: one suite completion says nothing about the other
   suites or checks on the PR.
5. The independent status checkpoint covers commit statuses that produce no
   suite event; it is the bounded wake-up when only such a status remains.
6. Treat listener exit status `8` as an observation checkpoint, not a failed
   check or a reason to abandon the assignment. Re-read live state and start
   another bounded call while work remains pending and budget remains.
7. Treat an outer `timeout` status `124` as the observation deadline only when
   the chosen bound was the remaining assignment budget. If the execution
   allowance or the 30-minute cap expired first, record a bounded-call
   checkpoint, re-read live state, and continue while assignment budget remains.
8. A failed or timed-out `gh pr view` records `stop_reason=observation-error`;
   it is a read failure, not a check conclusion. Treat any other listener or
   API error as a transport failure, not a check conclusion, and preserve it
   separately. A `403` naming Event Streams enablement means preview access is
   unavailable: record that and use the fallback. Do not retry it.

Creating or reusing the subscription is only part of observation. Do not delete
subscriptions, edit the PR, or mutate checks as part of this wait. GitHub's
check-suite events do not cover REST commit statuses, and the absence of an
event does not mean every check completed.

### Bounded CI polling fallback

Use the scrutineer's scripts, published under
[`agents/scripts`](https://github.com/leynos/agent-helper-scripts/tree/main/agents/scripts),
when the stream does not apply, and to capture run and attempt evidence after
a stream event: `scrutineer-resolve-pr-runs` or
`scrutineer-resolve-commit-runs`, then for each run `scrutineer-verify-run`,
`scrutineer-watch-run`, `scrutineer-snapshot-attempt`,
`scrutineer-recheck-attempt` and `scrutineer-failed-log`;
`scrutineer-status-wait` covers a pull request with no Actions run. They
resolve candidates, verify every run identity, watch with
`gh run watch --exit-status`, snapshot the observed attempt (`run.json` is
usable only when the snapshot step prints `snapshot=current`), and capture
private failure logs. When a pull request has no candidate Actions run,
`scrutineer-status-wait` reads the complete `statusCheckRollup` directly on the
same bounded schedule, without a watcher, revalidates the live head and base,
requires every expected check, and stops on a terminal observation,
supersession, a block, or the call bound. It preserves `status-check.last`
across calls so the next read is due no more often than every 60 seconds,
refreshes the Actions run links before a terminal stop so a newly started run
is verified and watched as `new-runs`, and revalidates the live head and base
after that refresh before accepting a terminal observation. A `bounded-call`
stop means the foreground allowance expired first, while `deadline` means no
assignment budget remains.

Keep each Actions refresh bounded to about 30 seconds. Bound each watcher call
by the smaller of the runtime's foreground allowance, the remaining assignment
budget, and `status_checkpoint_seconds` (default 60). A due status refresh runs
before the watcher, within the remaining call deadline; if it cannot fit, a
`status-check.due` marker defers it to the start of the next call, before the
next watcher. Only exit `0`, `1`, or `8` with a non-empty `gh pr checks` table
counts as a completed read; exit `1` is a failed check, not a read error. Any
other failure preserves a `status-check-<call>-*.error`, leaves
`status-check.due` set, and records `status-check.backoff` from the later of
`x-ratelimit-reset` and `Retry-After`. If a rate-limit response names neither,
or only a reset that has already passed, the recorder probes the applicable
quota's reset within the call bound; a usable reset writes a timed backoff, and
only when no usable reset is available does `status-check.blocked` stop further
API calls. A read that fails without rate-limit evidence keeps
`status-check.due` and its error file without starting a backoff. The same
shared state gates candidate resolution and verification, so a limit observed
for one run is not bypassed by switching to another; a deferred step records
`<step>.deferred` and reports incomplete evidence. A call under an active
backoff or block skips the watcher and records the bounded-call checkpoint; it
also writes `status-check.deferred`, which defers the attempt snapshot,
latest-attempt recheck, and failure-log read so no further GitHub request is
made until the backoff expires or a reset is available. Those deferred reads
record `view.deferred`, `recheck.deferred`, or `failed-log.deferred` and leave
the evidence incomplete. A post-watcher refresh runs only when the watcher did
not time out and the status checkpoint has elapsed again. A watcher that
reaches the status checkpoint returns `124` and the refresh is deferred to the
start of the next call, before the next watcher. If all work is terminal, stop
rather than restarting the watcher. Each call writes its own `watch-call-*`
directory, so a later checkpoint cannot overwrite an earlier watcher log or
bound. Read those statuses no more often than every 60 seconds while pending,
and use the same observation budget. For a PR with both an eligible check-suite
stream and uncovered commit statuses, keep the stream for the covered CI and
give only the uncovered statuses their own bounded refresh checkpoints; do not
switch the whole wait to polling. Respect `Retry-After` and rate-limit reset;
do not switch transports to bypass backoff. If the wait extends past the
deadline, record incomplete evidence rather than a pass.

The fallback preserves the exact run ID, attempt, tested commit, workflow
event, conclusion, and failure logs. A PR-level suite event is transport
evidence: it does not identify a workflow run or attempt. Re-resolve and verify
the candidate after an event before attributing any outcome to a run or attempt.

## Scrutineer assignment

```text
Observe hosted CI for <repository/PR>, published head <SHA>, base <SHA>, with
observation budget <DURATION>. Use the PR CI wait procedure above: prefer
`vk watch` when it is available, then the Event Streams path when eligible, and
use the bounded polling fallback otherwise. The fallback watches Actions runs with `gh run watch` and reads
commit statuses directly when no Actions run exists. Identify every relevant run/check, event, tested commit, and attempt;
retrieve failing-step logs. Do not mutate the repository, rerun/cancel CI, post
comments, request reviews, or merge.

Return the candidate, run/check URLs, conclusions, failed job/step summaries,
redacted log extracts, superseded-run mappings, missing/pending checks, and
watcher/API failures separately from actual CI failures. Preserve the evidence
bundle and identify the next observation or supervisor decision needed.
```

Fallback watcher operations, each a foreground command that takes `--help`:

```bash
scrutineer-watch-run --repo OWNER/REPO --run-id RUN_ID --pr PR_NUMBER \
  --bundle-dir BUNDLE --state-dir ASSIGNMENT_BUNDLE --deadline EPOCH
# Failed-step logs come only through the gated step: it requires no active
# shared backoff and a current completed non-success attempt snapshot.
scrutineer-failed-log --repo OWNER/REPO --run-id RUN_ID --attempt ATTEMPT \
  --bundle-dir BUNDLE --state-dir ASSIGNMENT_BUNDLE
```

If failed-step logs are unavailable, preserve that error and obtain the
relevant job log using the supported fallback in the scrutineer workflow. Do
not report an empty log as a passing run. On a rerun, refresh the attempt and
candidate metadata; neither the watcher nor a stream event is an immutable
run-attempt receipt.

For repair validation, provide a separate assignment naming focused tests,
required Makefile gates, exact candidate/worktree, sequential resource
ownership, and expected evidence. The supervisor, not the observational
watcher, decides whether a rerun or a repair is appropriate.

## Ready transition

Require green current-candidate CI, clear CodeScene findings, and substantive
responses clearing all applicable assessments first. Follow
[awaiting CodeRabbit](awaiting-coderabbit.md) for issue-comment answers; the
formal-review status does not answer those questions. Do not queue a review on
a draft to obtain them.

```bash
env -u GH_TOKEN -u GITHUB_TOKEN gh api user --jq .login
env -u GH_TOKEN -u GITHUB_TOKEN gh pr ready PR_NUMBER --repo OWNER/REPO
env -u GH_TOKEN -u GITHUB_TOKEN \
  gh pr view PR_NUMBER --repo OWNER/REPO --json isDraft,headRefOid,baseRefOid
```

Use the established authorized lifecycle identity under the
[lifecycle identity contract](../SKILL.md#lifecycle-identity-contract): the
stored login, read with the token variables removed, must succeed and must not
be a pool account. The random-token rule applies to manual comments, not to
changing Git remotes, merge identity, or global CLI authentication. Re-read the
candidate after the ready transition and watch review-triggered checks.

## Managed review dispatch

Read `comenq-coderabbit` before invoking its queue. First verify
`isDraft=false` and inspect the current-candidate `CodeRabbit` commit status
and the summary comment's latest rate-limit notice. In the readiness path, use
the queue for a current explicit review rate limit, not for an unanswered
assessment or a draft-skip notice. Await an active review without enqueueing a
duplicate; without a rate limit, await the automatic review and allow bounded
startup time for its status. Other confirmed review failures need a separately
justified recovery decision. See
[formal review observation](awaiting-coderabbit.md#formal-review-after-readiness).
The managed interface is:

```bash
comenq list
comenq hist -n 20
comenq put OWNER/REPO PR_NUMBER "@coderabbitai review"
```

Confirm the deployed interface, preserve any existing suitable pending request,
and use only its configured authorized connection. Do not start another daemon,
choose another seat, bypass cooldowns, or turn a queue problem into a direct
GitHub review request. Verify the commit actually reviewed after delivery.

## CodeScene validation

Use the installed `codescene-cli` and health-rules skills. Read the hosted
findings first, then reproduce them locally. Example operations:

```bash
gh api --method GET --paginate "repos/OWNER/REPO/commits/HEAD_SHA/check-runs" \
  -F per_page=100 --jq '.check_runs[] | select(.app.slug == "codescene-access")
    | {id, name, conclusion, title: .output.title, summary: .output.summary}'
gh api --paginate repos/OWNER/REPO/pulls/PR_NUMBER/comments \
  --jq '.[] | select(.user.login == "codescene-access[bot]")
    | {id, path, line, body}'
cs version
cs check-rules path/to/affected-file
cs check path/to/affected-file
cs delta BASE_SHA HEAD_SHA
```

The check summary lists failed and passed gates and a table of affected files
with their advisory-rule violations and code-health change. Each listed file,
each inline comment, and each local warning is an outstanding issue until it is
repaired or given an evidence-backed disposition, whatever the check's
conclusion. The table's `Suppress` links are the suppression of last resort
described in the parent skill, not a shortcut.

Use the same comparison basis as hosted analysis. The meaning of a two-ref
delta and any warning-as-error option must match the installed CLI's
documentation. Review the findings as well as the exit status; a CLI that does
not fail on warnings has not thereby established a clean report. Keep hosted
validation separate from the local result.

## Exact-head ordinary squash merge

Only after all merge conditions in `SKILL.md` are satisfied:

```bash
gh pr merge PR_NUMBER --repo OWNER/REPO \
  --squash --match-head-commit ACCEPTED_HEAD_SHA

gh pr view PR_NUMBER --repo OWNER/REPO \
  --json state,mergedAt,mergeCommit,baseRefName
```

Do not add `--admin`. Do not add automatic branch deletion while dependent
branches still need historical boundaries. A mandatory merge queue or native
stack may require its own protected operation; use `github-stacks` and actual
repository policy instead of mechanically applying this ordinary-PR example.

The head guard protects against a changed PR head, not every possible base,
check, or review race. Re-read the base/head, check rollup, review state, and
stack topology immediately before the operation, and rely on enforced
repository protections. Where the required policy cannot be guaranteed, report
the missing guard rather than claiming an atomic gate that the CLI does not
provide.

Verify the final target and landed SHA, then observe required integration jobs.
A successful queue submission is pending delivery, not a completed merge.
