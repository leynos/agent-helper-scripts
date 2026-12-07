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
status_state_dir=${status_state_dir:-${assignment_bundle_dir:-$bundle_dir}}
preflight_backoff=$(cat "$status_state_dir/status-check.backoff" 2>/dev/null || echo 0)
if [ -f "$status_state_dir/status-check.blocked" ] \
  || [ "$(date +%s)" -lt "$preflight_backoff" ]; then
  printf 'preflight deferred: backoff or block\n' \
    > "$bundle_dir/preflight.deferred"
else
  preflight_status=0
  timeout 30s gh pr view PR_NUMBER --repo OWNER/REPO \
    --json state,isDraft,headRefOid,baseRefOid,url \
    2> "$bundle_dir/preflight-view.stderr" || preflight_status=$?
  if [ "$preflight_status" -eq 0 ]; then
    timeout 30s gh pr checks PR_NUMBER --repo OWNER/REPO \
      2> "$bundle_dir/preflight-checks.stderr" || true
  fi
fi
```

Record `execution_allowance_seconds` from the runtime's foreground limit
(default 1800), `status_checkpoint_seconds` from the assignment (default 60),
and `reconcile_timeout_seconds` (default 30). Record the expected check or
workflow names for this candidate in `$bundle_dir/expected-checks.txt`, one per
line, and capture the expected head and base. Check the shared
`status-check.backoff` and `status-check.blocked` state before resolving the
URL; while it is active, record `stop_reason=backoff` and start no listener. A
rate-limited URL read records the shared state too. A failed copy of a
non-empty expected-checks input is an observation error, not an empty list. Run
the listener as a joined background child of one foreground observer call; the
call does not return until that child is joined. The observer reads the child's
local logs, reconciles after every attach or reconnect notice and every event,
and performs an independent status checkpoint at each interval. Each call
writes to its own `stream-call-*` directory:

```bash
call_start=$(date +%s)
execution_allowance_seconds=${execution_allowance_seconds:-1800}
status_checkpoint_seconds=${status_checkpoint_seconds:-60}
reconcile_timeout_seconds=${reconcile_timeout_seconds:-30}
expected_checks_file=${expected_checks_file:-$bundle_dir/expected-checks.txt}
remaining_assignment=$(( deadline_epoch - call_start ))
call_seconds=$execution_allowance_seconds
if [ "$remaining_assignment" -le 0 ]; then
  call_seconds=0
elif [ "$remaining_assignment" -lt "$call_seconds" ]; then
  call_seconds=$remaining_assignment
fi
if [ "$call_seconds" -gt 1800 ]; then call_seconds=1800; fi
call_deadline=$(( call_start + call_seconds ))
record_rate_limit() {
  rate_stderr=$1
  status_state_dir=${status_state_dir:-${assignment_bundle_dir:-$bundle_dir}}
  rate_retry_after=$(sed -n \
    's/.*[Rr]etry-[Aa]fter: *\([0-9][0-9]*\).*/\1/p' \
    "$rate_stderr" 2>/dev/null | head -n 1)
  rate_reset_at=$(sed -n \
    's/.*[Xx]-[Rr]ate[Ll]imit-[Rr]eset: *\([0-9][0-9]*\).*/\1/p' \
    "$rate_stderr" 2>/dev/null | head -n 1)
  now=$(date +%s)
  rate_backoff=0
  if [ -n "$rate_reset_at" ] && [ "$rate_reset_at" -gt "$now" ]; then
    rate_backoff=$rate_reset_at
  fi
  if [ -n "$rate_retry_after" ]; then
    rate_retry_until=$(( now + rate_retry_after ))
    if [ "$rate_retry_until" -gt "$rate_backoff" ]; then
      rate_backoff=$rate_retry_until
    fi
  fi
  if [ "$rate_backoff" -le "$now" ] && [ -z "$rate_retry_after" ]; then
    rate_api_reset=$(timeout 5s gh api rate_limit \
      --jq '.resources.core.reset' 2>/dev/null) || rate_api_reset=""
    if [ -n "$rate_api_reset" ] && [ "$rate_api_reset" -gt "$now" ]; then
      rate_backoff=$rate_api_reset
    fi
  fi
  if [ "$rate_backoff" -gt "$now" ]; then
    printf '%s\n' "$rate_backoff" \
      > "$status_state_dir/status-check.backoff"
    printf 'backoff until %s\n' "$rate_backoff" \
      > "$status_state_dir/status-check.deferred"
  else
    : > "$status_state_dir/status-check.blocked"
    printf 'blocked: status read needs a reset\n' \
      > "$status_state_dir/status-check.deferred"
  fi
}
if [ "$call_seconds" -gt 0 ]; then
  status_state_dir=${status_state_dir:-${assignment_bundle_dir:-$bundle_dir}}
  stream_backoff=$(cat \
    "$status_state_dir/status-check.backoff" 2>/dev/null || echo 0)
  stream_paused=0
  if [ -f "$status_state_dir/status-check.blocked" ] \
    || [ "$(date +%s)" -lt "$stream_backoff" ]; then
    stream_paused=1
    pr_url=""
  else
    url_timeout=$call_seconds
    if [ "$url_timeout" -gt 30 ]; then url_timeout=30; fi
    pr_url_status=0
    pr_url=$(timeout "${url_timeout}s" \
      gh pr view "$pr_number" --repo "$repo" --json url --jq .url \
      2> "$bundle_dir/stream-url.stderr") \
      || pr_url_status=$?
    if [ "$pr_url_status" -ne 0 ]; then
      if grep -qiE 'rate limit|HTTP 403|HTTP 429' \
        "$bundle_dir/stream-url.stderr" 2>/dev/null; then
        record_rate_limit "$bundle_dir/stream-url.stderr"
        stream_paused=1
      fi
      pr_url=""
    fi
  fi
else
  stream_paused=0
  pr_url=""
fi
remaining_seconds=$(( call_deadline - $(date +%s) ))
listen_seconds=$remaining_seconds
if [ "$listen_seconds" -gt 1800 ]; then listen_seconds=1800; fi
if [ "$listen_seconds" -lt 1 ]; then listen_seconds=1; fi
cleanup_margin=5
if [ "$listen_seconds" -gt "$cleanup_margin" ]; then
  listener_seconds=$(( listen_seconds - cleanup_margin ))
else
  listener_seconds=$listen_seconds
fi

call_dir=$(mktemp -d "$bundle_dir/stream-call-XXXXXX")
call_expected_checks="$call_dir/expected-checks.txt"
expected_checks_error=0
cp "$expected_checks_file" "$call_expected_checks" 2>/dev/null \
  || expected_checks_error=$?
if [ "$expected_checks_error" -ne 0 ]; then
  if [ -s "$expected_checks_file" ]; then
    printf 'expected checks unavailable\n' \
      > "$call_dir/expected-checks.error"
  else
    expected_checks_error=0
    : > "$call_expected_checks"
  fi
fi
checkpoint=0
reconcile_failed=0
reconcile() {
  reconcile_failed=0
  now=$(date +%s)
  remaining_call=$(( call_deadline - now ))
  if [ "$remaining_call" -le 0 ]; then
    reconcile_failed=1
    return
  fi
  view_timeout=$remaining_call
  if [ "$view_timeout" -gt "$reconcile_timeout_seconds" ]; then
    view_timeout=$reconcile_timeout_seconds
  fi
  view_status=0
  timeout "${view_timeout}s" \
    gh pr view "$pr_number" --repo "$repo" \
      --json state,isDraft,headRefOid,baseRefOid,url,statusCheckRollup \
      > "$call_dir/reconcile-$checkpoint.json" \
      2> "$call_dir/reconcile-$checkpoint.stderr" || view_status=$?
  now=$(date +%s)
  remaining_call=$(( call_deadline - now ))
  checks_timeout=0
  if [ "$remaining_call" -gt 0 ]; then
    checks_timeout=$remaining_call
    if [ "$checks_timeout" -gt "$reconcile_timeout_seconds" ]; then
      checks_timeout=$reconcile_timeout_seconds
    fi
  fi
  checks_status=0
  if [ "$view_status" -ne 0 ] \
    && grep -qiE 'rate limit|HTTP 403|HTTP 429' \
      "$call_dir/reconcile-$checkpoint.stderr" 2>/dev/null; then
    record_rate_limit "$call_dir/reconcile-$checkpoint.stderr"
    checks_status=125
    : > "$call_dir/reconcile-$checkpoint.tsv"
    printf 'rate limited on pr view\n' \
      > "$call_dir/reconcile-$checkpoint.rate-limited"
  elif [ "$checks_timeout" -gt 0 ]; then
    timeout "${checks_timeout}s" \
      gh pr checks "$pr_number" --repo "$repo" \
        > "$call_dir/reconcile-$checkpoint.tsv" \
        2> "$call_dir/reconcile-$checkpoint-checks.stderr" || checks_status=$?
  else
    checks_status=124
    : > "$call_dir/reconcile-$checkpoint.tsv"
  fi
  printf 'view=%s checks=%s view_timeout=%s checks_timeout=%s\n' \
    "$view_status" "$checks_status" "$view_timeout" "$checks_timeout" \
    > "$call_dir/reconcile-$checkpoint.status"
  checks_stderr_file="$call_dir/reconcile-$checkpoint-checks.stderr"
  checkpoint=$(( checkpoint + 1 ))
  if [ "$checks_status" -ne 125 ] \
    && grep -qiE 'rate limit|HTTP 403|HTTP 429' \
      "$checks_stderr_file" 2>/dev/null; then
    record_rate_limit "$checks_stderr_file"
  fi
  if [ "$view_status" -ne 0 ] \
    || { [ "$checks_status" -ne 0 ] && [ "$checks_status" -ne 1 ] \
      && [ "$checks_status" -ne 8 ] && [ "$checks_status" -ne 124 ]; } \
    || grep -qiE 'rate limit|HTTP 403|HTTP 429' \
      "$checks_stderr_file" 2>/dev/null; then
    reconcile_failed=1
  fi
}

expected_entry_present() {
  entry=$1
  entry_json=$2
  case "$entry" in
    *::*)
      entry_workflow=${entry%%::*}
      entry_name=${entry#*::}
      jq -e --arg w "$entry_workflow" --arg n "$entry_name" \
        '.statusCheckRollup[] | select(
          (.workflowName == $w or .context == $w)
          and (.name == $n or .context == $n or .workflowName == $n)
        )' "$entry_json" >/dev/null
      ;;
    *)
      jq -e --arg name "$entry" \
        '.statusCheckRollup[] | select(
          .name == $name or .context == $name or .workflowName == $name
        )' "$entry_json" >/dev/null
      ;;
  esac
}

expected_checks_present() {
  latest=$(( checkpoint - 1 ))
  latest_json="$call_dir/reconcile-$latest.json"
  [ -s "$latest_json" ] || return 1
  [ -s "$call_expected_checks" ] || return 0
  while IFS= read -r expected || [ -n "$expected" ]; do
    [ -n "$expected" ] || continue
    expected_entry_present "$expected" "$latest_json" || return 1
  done < "$call_expected_checks"
  return 0
}

all_terminal() {
  latest=$(( checkpoint - 1 ))
  latest_json="$call_dir/reconcile-$latest.json"
  [ -s "$latest_json" ] || return 1
  jq -e '
    (.statusCheckRollup | length) > 0
    and ([.statusCheckRollup[] | select(
      (.__typename == "CheckRun" and .status != "COMPLETED")
      or (.__typename == "StatusContext"
        and (.state == "PENDING" or .state == "EXPECTED"))
    )] | length == 0)
  ' "$latest_json" >/dev/null || return 1
  expected_checks_present
}

checkpoint_cycle() {
  if [ "$expected_checks_error" -ne 0 ]; then
    stop_reason=observation-error
    return 1
  fi
  reconcile
  if [ "$reconcile_failed" -ne 0 ]; then
    stop_reason=observation-error
    return 1
  fi
  latest=$(( checkpoint - 1 ))
  live_head=$(jq -r '.headRefOid // ""' \
    "$call_dir/reconcile-$latest.json") || live_head=""
  live_base=$(jq -r '.baseRefOid // ""' \
    "$call_dir/reconcile-$latest.json") || live_base=""
  if [ -z "$live_head" ] || [ -z "$live_base" ]; then
    stop_reason=observation-error
    return 1
  fi
  if [ "$live_head" != "$expected_head" ] \
    || [ "$live_base" != "$expected_base" ]; then
    stop_reason=superseded
    return 1
  fi
  latest_tsv="$call_dir/reconcile-$latest.tsv"
  if [ ! -s "$latest_tsv" ]; then
    return 0
  fi
  if [ "${checks_status:-0}" -eq 8 ] \
    || [ "${checks_status:-0}" -eq 124 ] \
    || grep -q $'\tpending\t' "$latest_tsv" 2>/dev/null; then
    return 0
  fi
  if all_terminal; then
    confirm_seconds=$(( call_deadline - $(date +%s) ))
    if [ "$confirm_seconds" -gt "$reconcile_timeout_seconds" ]; then
      confirm_seconds=$reconcile_timeout_seconds
    fi
    confirm_status=0
    if [ "$confirm_seconds" -gt 0 ]; then
      timeout "${confirm_seconds}s" \
        gh pr view "$pr_number" --repo "$repo" \
          --json headRefOid,baseRefOid,statusCheckRollup \
          > "$call_dir/confirm-$latest.json" \
          2> "$call_dir/confirm-$latest.stderr" || confirm_status=$?
    else
      confirm_status=124
    fi
    if [ "$confirm_status" -ne 0 ] \
      || [ ! -s "$call_dir/confirm-$latest.json" ]; then
      if [ -s "$call_dir/confirm-$latest.stderr" ] \
        && grep -qiE 'rate limit|HTTP 403|HTTP 429' \
          "$call_dir/confirm-$latest.stderr" 2>/dev/null; then
        record_rate_limit "$call_dir/confirm-$latest.stderr"
        stop_reason=observation-error
        return 1
      fi
      return 0
    fi
    confirm_head=$(jq -r '.headRefOid // ""' \
      "$call_dir/confirm-$latest.json" 2>/dev/null) || confirm_head=""
    confirm_base=$(jq -r '.baseRefOid // ""' \
      "$call_dir/confirm-$latest.json" 2>/dev/null) || confirm_base=""
    if [ -z "$confirm_head" ] || [ -z "$confirm_base" ]; then
      return 0
    fi
    if [ "$confirm_head" != "$expected_head" ] \
      || [ "$confirm_base" != "$expected_base" ]; then
      stop_reason=superseded
      return 1
    fi
    if ! jq -e '
      (.statusCheckRollup | length) > 0
      and ([.statusCheckRollup[] | select(
        (.__typename == "CheckRun" and .status != "COMPLETED")
        or (.__typename == "StatusContext"
          and (.state == "PENDING" or .state == "EXPECTED"))
      )] | length == 0)
    ' "$call_dir/confirm-$latest.json" >/dev/null; then
      return 0
    fi
    if [ -s "$call_expected_checks" ]; then
      while IFS= read -r expected || [ -n "$expected" ]; do
        [ -n "$expected" ] || continue
        if ! expected_entry_present "$expected" \
          "$call_dir/confirm-$latest.json"; then
          return 0
        fi
      done < "$call_expected_checks"
    fi
    stop_reason=terminal
    return 1
  fi
  return 0
}

stream_status=0
stop_reason=none
if [ "$remaining_seconds" -le 0 ]; then
  stop_reason=deadline
  stream_status=124
elif [ "$stream_paused" -eq 1 ]; then
  stop_reason=backoff
  stream_status=124
elif [ -z "$pr_url" ]; then
  stop_reason=pr-url-unavailable
  stream_status=1
else
  stdout_log="$call_dir/event-stream.jsonl"
  stderr_log="$call_dir/event-stream.stderr"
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
    if [ "$(date +%s)" -ge "$call_deadline" ]; then
      stop_reason=deadline
      break
    fi
    stderr_lines=$(wc -l < "$stderr_log") || stderr_lines=0
    if [ "$stderr_lines" -gt "$seen_stderr" ]; then
      new_notices=$(sed -n "$(( seen_stderr + 1 )),$(( stderr_lines ))p" \
        "$stderr_log") || new_notices=""
      seen_stderr=$stderr_lines
      case "$new_notices" in
        *"Listening for events"*)
          if checkpoint_cycle; then :; else break; fi
          last_status_check=$(date +%s)
          ;;
      esac
    fi
    stdout_lines=$(wc -l < "$stdout_log") || stdout_lines=0
    if [ "$stdout_lines" -gt "$seen_stdout" ]; then
      seen_stdout=$stdout_lines
      if checkpoint_cycle; then :; else break; fi
      last_status_check=$(date +%s)
    fi
    now=$(date +%s)
    if [ $(( now - last_status_check )) -ge "$status_checkpoint_seconds" ]; then
      if checkpoint_cycle; then :; else break; fi
      last_status_check=$now
    fi
    sleep 1
  done
  if [ "$stop_reason" != none ]; then
    kill "$listen_pid" 2>/dev/null || true
  fi
  wait "$listen_pid" || stream_status=$?
  if grep -qiE 'rate limit|HTTP 403|HTTP 429' \
    "$stderr_log" 2>/dev/null; then
    record_rate_limit "$stderr_log"
  fi
  if [ "$stop_reason" = none ] \
    && { [ "$stream_status" -eq 0 ] || [ "$stream_status" -eq 8 ]; }; then
    if checkpoint_cycle; then :; fi
  fi
fi
printf '%s %s %s\n' "$stop_reason" "$stream_status" "$(date +%s)" \
  >> "$call_dir/event-stream.exit"
printf '%s\n' "$call_dir" > "$bundle_dir/stream-latest"
```

The listener's own timeout leaves a five-second cleanup margin inside the
selected bound. Each reconciliation reads the complete `statusCheckRollup` from
`gh pr view`, not the deduplicated `gh pr checks` view, so duplicate names from
different providers and optional failures remain visible. If
`$bundle_dir/expected-checks.txt` is non-empty, every named check or context
must appear before the set can be terminal. Each read is bounded by
`reconcile_timeout_seconds` and the remaining call deadline. A failed or
timed-out `gh pr view` records `observation-error`, as does a `gh pr checks`
exit other than `0`, `1`, `8`, or `124` or a rate-limit response named on its
standard error. A `124` is the bounded read itself, not a transport failure. A
rate-limited `gh pr view` skips the `gh pr checks` request for that checkpoint
and records the shared backoff or block; a rate-limited `gh pr checks` records
the same. A `gh pr checks` exit `8` or `124`, or an empty table, keeps the wait
open until the next complete read, because a rerun can start between the two
reads. Before a terminal stop, one bounded `gh pr view` read revalidates the
live head and base; a change records `superseded`. A changed head or base
records `superseded`, never `terminal`.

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

Use the scrutineer's published Actions monitoring procedure in
[`agents/subagents.yml`](../../../agents/subagents.yml) when the stream does
not apply, and to capture run and attempt evidence after a stream event. That
procedure resolves candidates, verifies every run identity, watches with
`gh run watch --exit-status`, snapshots the observed attempt, and captures
private failure logs. When a pull request has no candidate Actions run, it
reads the complete `statusCheckRollup` directly on the same bounded schedule,
without a watcher, revalidates the live head and base, requires every expected
check, and stops on a terminal observation, supersession, a block, or the call
bound. It preserves `status-check.last` across calls so the next read is due no
more often than every 60 seconds, refreshes the Actions run links before a
terminal stop so a newly started run is verified and watched as `new-runs`, and
revalidates the live head and base after that refresh before accepting a
terminal observation. A `bounded-call` stop means the foreground allowance
expired first, while `deadline` means no assignment budget remains.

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
`status-check.blocked` stops further API calls and the evidence is incomplete.
The same shared state gates candidate resolution and verification, so a limit
observed for one run is not bypassed by switching to another; a deferred step
records `<step>.deferred` and reports incomplete evidence. A call under an
active backoff or block skips the watcher and records the bounded-call
checkpoint; it also writes `status-check.deferred`, which defers the attempt
snapshot, latest-attempt recheck, and failure-log read so no further GitHub
request is made until the backoff expires or a reset is available. Those
deferred reads record `view.deferred`, `recheck.deferred`, or
`failed-log.deferred` and leave the evidence incomplete. A post-watcher refresh
runs only when the watcher did not time out and the status checkpoint has
elapsed again. A watcher that reaches the status checkpoint returns `124` and
the refresh is deferred to the start of the next call, before the next watcher.
If all work is terminal, stop rather than restarting the watcher. Each call
writes its own `watch-call-*` directory, so a later checkpoint cannot overwrite
an earlier watcher log or bound. Read those statuses no more often than every
60 seconds while pending, and use the same observation budget. For a PR with
both an eligible check-suite stream and uncovered commit statuses, keep the
stream for the covered CI and give only the uncovered statuses their own
bounded refresh checkpoints; do not switch the whole wait to polling. Respect
`Retry-After` and rate-limit reset; do not switch transports to bypass backoff.
If the wait extends past the deadline, record incomplete evidence rather than a
pass.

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
