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
GitHub Event Streams when the pull request is on github.com, `gh` is 2.105.0 or
later, Event Streams preview access is enabled for the authenticated account,
and the runtime can run the joined background observer loop below, read its
local logs, and stop the listener during the call. Use the
[bounded polling fallback](#bounded-ci-polling-fallback) for standalone Actions
runs, exact-commit or post-merge jobs, older CLIs, non-github.com hosts,
accounts without preview access, runtimes that cannot run the joined observer
loop, and required commit statuses, which the stream does not carry. Check
`gh --version` before selecting the stream; an older CLI uses the fallback.

### Prefer the event stream

Record the live PR URL, base, head, and the complete applicable check set
before listening. The set includes non-required, skipped, and non-Actions
checks; do not reduce it to `gh pr checks --required`.

```bash
pr_url=$(gh pr view PR_NUMBER --repo OWNER/REPO --json url --jq .url) \
  || pr_url=""
gh pr view PR_NUMBER --repo OWNER/REPO \
  --json state,isDraft,headRefOid,baseRefOid,url
gh pr checks PR_NUMBER --repo OWNER/REPO
```

Record `execution_allowance_seconds` from the runtime's foreground limit,
defaulting to 1800 when the runtime does not state one, and
`status_checkpoint_seconds` from the assignment, defaulting to 60. Run the
listener as a joined background child of one foreground observer call; the call
does not return until that child is joined. The observer reads the child's
local logs, reconciles after every attach or reconnect notice and every event,
and performs an independent commit-status checkpoint at each interval. Keep
stdout and stderr in the evidence bundle:

```bash
remaining_seconds=$(( deadline_epoch - $(date +%s) ))
execution_allowance_seconds=${execution_allowance_seconds:-1800}
status_checkpoint_seconds=${status_checkpoint_seconds:-60}
listen_seconds=$execution_allowance_seconds
if [ "$remaining_seconds" -lt "$listen_seconds" ]; then
  listen_seconds=$remaining_seconds
fi
if [ "$listen_seconds" -gt 1800 ]; then listen_seconds=1800; fi
if [ "$listen_seconds" -lt 1 ]; then listen_seconds=1; fi
cleanup_margin=5
if [ "$listen_seconds" -gt "$cleanup_margin" ]; then
  listener_seconds=$(( listen_seconds - cleanup_margin ))
else
  listener_seconds=$listen_seconds
fi

checkpoint=0
reconcile() {
  gh pr view "$pr_number" --repo "$repo" \
    --json state,isDraft,headRefOid,baseRefOid,url \
    > "$bundle_dir/reconcile-$checkpoint.json" \
    2> "$bundle_dir/reconcile-$checkpoint.stderr" || true
  gh pr checks "$pr_number" --repo "$repo" \
    > "$bundle_dir/reconcile-$checkpoint.tsv" \
    2> "$bundle_dir/reconcile-$checkpoint-checks.stderr" || true
  checkpoint=$(( checkpoint + 1 ))
}

all_terminal() {
  latest=$(( checkpoint - 1 ))
  [ -s "$bundle_dir/reconcile-$latest.tsv" ] || return 1
  ! awk -F '\t' \
    '$2 ~ /^(pending|queued|in_progress|waiting|requested)$/ { found = 1 }
     END { exit found ? 0 : 1 }' \
    "$bundle_dir/reconcile-$latest.tsv"
}

stream_status=0
stop_reason=none
if [ -z "$pr_url" ]; then
  stop_reason=pr-url-unavailable
  stream_status=1
elif [ "$remaining_seconds" -le 0 ]; then
  stop_reason=deadline
  stream_status=124
else
  stdout_log="$bundle_dir/event-stream.jsonl"
  stderr_log="$bundle_dir/event-stream.stderr"
  : > "$stdout_log"
  : > "$stderr_log"
  gh event listen --resource "$pr_url" \
    --event com.github.pull_request.check_suite.status.changed.v1 \
    --follow --timeout "${listener_seconds}s" \
    > "$stdout_log" 2> "$stderr_log" &
  listen_pid=$!
  seen_stdout=0
  seen_stderr=0
  last_status_check=$(date +%s)
  while kill -0 "$listen_pid" 2>/dev/null; do
    stderr_lines=$(wc -l < "$stderr_log")
    if [ "$stderr_lines" -gt "$seen_stderr" ]; then
      new_notices=$(sed -n "$(( seen_stderr + 1 )),$(( stderr_lines ))p" \
        "$stderr_log")
      seen_stderr=$stderr_lines
      case "$new_notices" in
        *"Listening for events"*)
          reconcile
          if all_terminal; then stop_reason=terminal; break; fi
          last_status_check=$(date +%s)
          ;;
      esac
    fi
    stdout_lines=$(wc -l < "$stdout_log")
    if [ "$stdout_lines" -gt "$seen_stdout" ]; then
      seen_stdout=$stdout_lines
      reconcile
      if all_terminal; then stop_reason=terminal; break; fi
      last_status_check=$(date +%s)
    fi
    now=$(date +%s)
    if [ $(( now - last_status_check )) -ge "$status_checkpoint_seconds" ]; then
      reconcile
      if all_terminal; then stop_reason=terminal; break; fi
      last_status_check=$now
    fi
    sleep 1
  done
  if [ "$stop_reason" = terminal ]; then
    kill "$listen_pid" 2>/dev/null || true
  fi
  wait "$listen_pid"
  stream_status=$?
fi
printf '%s %s %s\n' "$stop_reason" "$stream_status" "$(date +%s)" \
  >> "$bundle_dir/event-stream.exit"
```

The listener's own timeout leaves a five-second cleanup margin inside the
selected bound. The observer polls only local log files between GitHub reads;
the independent status checkpoint is the only periodic API read. A terminal
stop kills the listener intentionally and records `stop_reason=terminal`; a
listener timeout records `stop_reason=none` and is a checkpoint. Treat any
other listener or API error as a transport failure, not a conclusion. Let
`gh event listen` handle its own reconnects and `Retry-After` backoff; do not
replace them with a tight retry loop.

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
2. If every applicable check is terminal, stop the listener and report the
   observed results. Do not wait for a suite event that may never arrive.
3. If the head or base changed, retain the earlier evidence as superseded and
   reassess the new candidate from its own live state.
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
8. Treat any other listener or API error as a transport failure, not a check
   conclusion, and preserve it separately. A `403` naming Event Streams
   enablement means preview access is unavailable: record that and use the
   fallback. Do not retry it.

Creating or reusing the subscription is only part of observation. Do not delete
subscriptions, edit the PR, or mutate checks as part of this wait. GitHub's
check-suite events do not cover REST commit statuses, and the absence of an
event does not mean every check completed.

### Bounded CI polling fallback

Use the scrutineer's published Actions monitoring procedure in
[`agents/subagents.yml`](../../../agents/subagents.yml) when the stream does
not apply, and to capture run and attempt evidence after a stream event. That
procedure resolves candidates, verifies every run identity, watches with
`gh run watch --exit-status`, snapshots the observed attempt, and captures
private failure logs.

Keep each Actions refresh bounded to about 30 seconds, and bound each watcher
call by the smaller of the runtime's foreground allowance and the remaining
assignment budget. Read commit statuses that the stream does not cover no more
often than every 60 seconds while pending, and use the same observation budget.
For mixed checks, keep suite events for the covered CI and give the uncovered
commit statuses their own bounded refresh checkpoints. Respect `Retry-After`
and rate-limit reset; do not switch transports to bypass backoff. If the wait
extends past the deadline, record incomplete evidence rather than a pass.

The fallback preserves the exact run ID, attempt, tested commit, workflow
event, conclusion, and failure logs. A PR-level suite event is transport
evidence: it does not identify a workflow run or attempt. Re-resolve and verify
the candidate after an event before attributing any outcome to a run or attempt.

## Scrutineer assignment

```text
Observe hosted CI for <repository/PR>, published head <SHA>, base <SHA>, with
observation budget <DURATION>. Use the PR CI wait procedure above: prefer the
Event Streams path when eligible and use bounded gh run watch polling
otherwise. Identify every relevant run/check, event, tested commit, and attempt;
retrieve failing-step logs. Do not mutate the repository, rerun/cancel CI, post
comments, request reviews, or merge.

Return the candidate, run/check URLs, conclusions, failed job/step summaries,
redacted log extracts, superseded-run mappings, missing/pending checks, and
watcher/API failures separately from actual CI failures. Preserve the evidence
bundle and identify the next observation or supervisor decision needed.
```

Fallback watcher operations:

```bash
gh run watch RUN_ID --repo OWNER/REPO --exit-status
gh run view RUN_ID --repo OWNER/REPO --attempt ATTEMPT --log-failed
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
