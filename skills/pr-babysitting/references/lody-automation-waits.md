# Waiting through Lody automation

When the session runs under Lody, prefer a Lody automation wait to a long
foreground poll. Lody re-checks a JavaScript predicate on the host after the
agent's turn ends, survives a daemon restart, and resumes the session as a new
turn when the predicate holds. The agent's turn is then free, and no foreground
watcher has to outlive its execution allowance.

## When it applies

Lody automation is **available** when either of these holds:

- the agent has the Lody `lody_automation` tool (in Claude Code it appears as
  `mcp__lody__lody_automation`); or
- `LODY_SESSION_ID` is set in the agent's environment, which Lody sets for
  every process it starts for a session. A subagent without the tool, such as
  the scrutineer, uses this to detect Lody and hand the wait to its supervisor.

Prefer a Lody wait for external state that may take longer than one bounded
foreground call to change:

- a queued `comenq` request leaving the queue;
- the required CI checks on a pull request becoming terminal;
- CodeRabbit's formal review reaching a terminal commit status;
- a reply to a posted assessment question.

Keep short, bounded reads in the foreground. Builds, tests and gates stay in
the current turn; Lody's own guidance says duration alone is not a reason to
automate them. When Lody automation is unavailable, use the foreground
procedures in [awaiting CodeRabbit](awaiting-coderabbit.md) and
[operations](operations.md) unchanged.

A Lody wait follows one complete foreground round and does not replace it. The
round is one pass of the [PR CI wait](operations.md#wait-for-pr-ci) transport
order for CI, which is [`vk watch`](operations.md#prefer-vk-watch) when it is
installed and set up, then GitHub Event Streams, then bounded polling, or the
matching foreground read for the other waits. Bound it by the time of one
foreground call rather than by the assignment deadline. A verdict from the
round ends the wait. When the round ends with the wait still pending, for
example `vk watch` exit 8 (`timeout`) or a stream or poll checkpoint with
checks pending, a Lody wait is the preferred mechanism for the long wait that
remains. The CI template below reads `gh` on the Lody host and does not depend
on `vk watch`.

A registered Lody wait is an explicitly configured scheduler. It is the one
form of monitoring that continues after the turn ends, and it counts as such
only once registration has returned a wait ID.

## Register, record, end the turn

1. Build the predicate from a template below. Substitute every placeholder
   with a literal value at registration time.
2. Call `lody_automation` with a `register` command:

   ```json
   {
     "command": {
       "type": "register",
       "key": "coderabbit-review-OWNER-REPO-PR",
       "reason": "Wait for CodeRabbit's review of OWNER/REPO#PR at HEAD_SHA",
       "expiresAt": 1797000000000,
       "program": "async ({ ctx }) => { ... }"
     }
   }
   ```

   - Give each kind of wait its own `key`. Registering into a key supersedes
     that key's unfinished wait, so a repeated registration replaces the
     watcher instead of multiplying it.
   - Set `expiresAt` (epoch milliseconds) to the assignment deadline, or to a
     generous bound when there is none, so a predicate that can never hold
     ends as `expired` rather than waiting forever.
   - `program` is the predicate as one string.
3. Record the wait ID, key, condition and registered head in the delivery
   ledger, then end the turn. Do not poll the wait.
4. On the wake, treat the resume text and payload as a pointer, not as
   evidence. Re-read the live state, for example the head SHA, check table or
   commit status, before acting on it.

One wait fires once. Never write resume text that registers the next wait. When
a wake shows the condition is not yet useful (for example an acknowledgement
instead of a substantive reply), register a fresh wait from the woken turn.
Lody rejects registrations caused by more than 16 chained machine wakes, so
report a condition that keeps failing to settle instead of re-registering
indefinitely. Never register a wait whose predicate already holds: it wakes at
once and only spends a hop. Inspect waits with `{ "type": "list" }` and
`{ "type": "show", "id": "WAIT_ID" }`; cancel a superseded wait with
`{ "type": "cancel", "id": "WAIT_ID" }`.

## Writing a predicate

The program is an `async ({ ctx }) => …` function expression. It returns
`false` to keep waiting, or `{ resumeText, payload? }` to resume the session.
Every check must call `ctx.exec`, `ctx.read` or `ctx.fetch`; a result computed
from the clock or constants alone fails the wait.

Call commands directly, not through a shell:

- `ctx.exec({ command, args, cwd? })` takes exactly one object. It runs
  without a shell in the session's working directory. A string, positional
  arguments or a shell pipeline fail the wait at its first check.
- Shell syntax works only through an explicit shell,
  `ctx.exec({ command: 'sh', args: ['-c', '…'] })`. Avoid it: a pipeline's exit
  status is its last command's, so a failed first command can look like a
  satisfied condition. Parse the output in JavaScript instead.
- A non-zero exit code is returned as data, not thrown. Check it explicitly.
  Treat an exit code that means "not yet" as `false`, and throw on one that
  means "could not tell". Lody records a thrown check as an error, retries, and
  fails the wait after five consecutive errors, waking the session with the
  error. Never treat a failed command as the condition holding.
- Each check may make up to 32 read, fetch or exec calls; each command's
  output is capped at 128 KiB and the result at 64 KiB.
- Checks may repeat after an interruption or a restart, so use only
  read-only commands.

The command receives a limited environment: `PATH`, `HOME`, the temporary
directory variables and the proxy variables. `GH_TOKEN`, `XDG_RUNTIME_DIR` and
other session variables are absent.

- `gh` authenticates only through its stored login under `HOME`. Before
  registering a wait that calls `gh`, confirm that login works without a token,
  using the lifecycle identity check:

  ```sh
  env -u GH_TOKEN -u GITHUB_TOKEN gh api user --jq .login
  ```

  If it fails, keep the foreground procedure. Never put a token in the
  predicate or its arguments.
- `comenq` cannot discover its per-user daemon without `XDG_RUNTIME_DIR`.
  Pass the socket explicitly with `--socket`, using the absolute path resolved
  at registration time, for example `"$XDG_RUNTIME_DIR/comenq/comenq.sock"`.
  The predicate runs on the Lody host, so it can reach only a local daemon.
  When the authorized queue runs on another host, use the foreground SSH route
  in `comenq-coderabbit` instead of a Lody wait.
- Keep each command's output small. Filter in the command, for example with
  `gh`'s `--jq`, so the predicate parses only the fields it reads and stays
  under the 128 KiB cap however much the underlying data grows.

## Templates

Replace the upper-case placeholders, such as `OWNER/REPO`, `PR`, `HEAD_SHA`,
`QUEUE_ID` and `SOCKET_PATH`, with literal values before registering. Where a
string is needed the placeholder already sits inside a string literal; `SEEN`
is replaced by an object literal and `EXPECTED_CHECKS` by an array literal of
strings.

### A queued comenq request has left the queue

`comenq isdone QUEUE_ID` asks the daemon once, without waiting and without
changing the queue. Read both its exit status and its standard output:

| Exit | Standard output                        | Meaning                |
| ---- | -------------------------------------- | ---------------------- |
| `0`  | `posted`, then the comment URL if any  | the comment was posted |
| `0`  | `removed`                              | removed, not posted    |
| `0`  | `removed, but it may have been posted` | removed, post unknown  |
| `1`  | `queued (…)` or `removal pending: …`   | still queued           |
| `2`  | nothing; the reason is on stderr       | could not tell         |

_Table: `comenq isdone` results._

Exit `0` alone does not mean a comment was posted, because a removed request
exits `0` too. Exit `2` is neither done nor not done: never resume on it as a
completion, and never treat it as a request that is still queued. It includes
an unknown identifier (never queued, or removed too long ago for the daemon to
tell), an unreachable or unresponsive daemon, and a malformed command line.
"Done" means that GitHub accepted the comment, not that CodeRabbit has reviewed
anything; follow this wait with a review wait.

`isdone` needs both `comenq` and `comenqd` to be built from a comenq revision
that has it, as comenq's
[v0.4.0 to v0.5.0 migration guide](https://github.com/leynos/comenq/blob/main/docs/migration-0.5.0.md)
describes. The version number does not tell them apart, and older builds are
still in use, so run `comenq isdone QUEUE_ID --socket SOCKET_PATH` once before
registering and act on the result:

- exit `0`: read the outcome above; there is nothing to wait for.
- exit `1`: register the `isdone` template.
- exit `2` with `unrecognized subcommand 'isdone'` on stderr (an older
  `comenq`) or `comenqd is too old for isdone` (an older `comenqd`): register
  the `comenq list` template instead. `comenq isdone --help` also exits `2` on
  an older client, but succeeds against an older daemon, so it is not a
  sufficient check.
- any other exit `2`: the state is unknown. Report the message and resolve it
  before registering either template.

The `isdone` predicate does not fall back by itself. It throws on exit `2`, so
a daemon that stops answering fails the wait after five checks and wakes the
session with the error.

```js
async ({ ctx }) => {
  const r = await ctx.exec({
    command: 'comenq',
    args: ['isdone', 'QUEUE_ID', '--socket', 'SOCKET_PATH'],
  });
  if (r.exitCode === 1) return false;
  if (r.exitCode !== 0) {
    throw new Error(
      `comenq isdone could not tell (${r.exitCode ?? r.signal}): ${r.stderr.slice(0, 200)}`
    );
  }
  const outcome = r.stdout.trim();
  if (outcome === 'posted' || outcome.startsWith('posted ')) {
    return {
      resumeText:
        `comenq request QUEUE_ID is done: ${outcome}. The comment was posted; ` +
        'that is not a review. Observe the review on the intended head.',
    };
  }
  if (outcome.startsWith('removed')) {
    return {
      resumeText:
        `comenq request QUEUE_ID left the queue without a confirmed post: ${outcome}. ` +
        'Check the pull request for the comment before queueing it again.',
    };
  }
  throw new Error(`comenq isdone printed an unrecognized outcome: ${outcome.slice(0, 200)}`);
}
```

For an older `comenq` or `comenqd`, register this template instead: read the
queue and match the identifier column exactly. This cannot tell a posted
request from a removed one, so confirm the outcome with `comenq hist` on the
wake.

```js
async ({ ctx }) => {
  const r = await ctx.exec({
    command: 'comenq',
    args: ['list', '--socket', 'SOCKET_PATH'],
  });
  if (r.exitCode !== 0) {
    throw new Error(
      `comenq list failed (${r.exitCode ?? r.signal}): ${r.stderr.slice(0, 200)}`
    );
  }
  if (/^QUEUE_ID\b/m.test(r.stdout)) return false;
  return {
    resumeText:
      'comenq request QUEUE_ID is no longer queued. Check `comenq hist` ' +
      'for its outcome, then observe the review on the intended head.',
  };
}
```

Posting the comment does not mean CodeRabbit has reviewed anything. Follow the
posting wait with a review wait.

### Every CI check is terminal

The template reads the complete `statusCheckRollup` of `gh pr view`, with its
`CheckRun` and `StatusContext` entries, as the scrutineer's foreground observer
does. It does not use `gh pr checks`, which deduplicates checks that share a
job name, workflow and event and keeps the later-started one, so a pending
matrix leg can be hidden and the wait would wake early. A `CheckRun` is pending
until its `status` is `COMPLETED`; a `StatusContext` is pending while its
`state` is `PENDING` or `EXPECTED`. The filter evaluates pending and missing
checks across the entire rollup before returning the head, decisions, failure
count and up to 16 failing names of at most 128 characters each. This bounds
both command output and wake payload. Reconcile all failures in the woken turn.

`EXPECTED_CHECKS` is an array literal of the check identities the foreground
observer was given, the contents of its `expected-checks.txt`, which come from
the assignment or the required checks recorded for the candidate. Use the same
forms: a plain name matches a check name or commit-status context, and
`WORKFLOW::NAME` matches a check by its workflow name as well. The wait returns
`false` while any expected identity is missing, even when every visible check
is terminal, because a check such as `integration` may not have appeared yet.
Use `[]` only when the assignment names none; the wait then waits for every
check that is visible. A `provider::name` entry, which the foreground observer
resolves through a provider query, has no form here: keep the foreground
procedure for it.

The template waits for every visible check, not only the required ones, so the
woken turn finds no check still pending. The head check makes a push during the
wait end it rather than report on the wrong candidate.

```js
async ({ ctx }) => {
  const expected = EXPECTED_CHECKS;
  const filter = `
    def pending:
      if .__typename == "StatusContext" then .state == "PENDING" or .state == "EXPECTED"
      else .status != "COMPLETED" end;
    def passing:
      if .__typename == "StatusContext" then .state == "SUCCESS"
      else .conclusion == "SUCCESS" or .conclusion == "NEUTRAL" or .conclusion == "SKIPPED" end;
    def matches($id):
      if ($id | contains("::")) then ((.workflowName // "") + "::" + (.name // .context)) == $id
      else (.name // .context) == $id end;
    ${JSON.stringify(expected)} as $expected |
    .statusCheckRollup as $checks |
    [$checks[] | select(passing | not) | (.name // .context)] as $failed |
    {headRefOid,
     pending: (($checks | length) == 0 or any($checks[]; pending)),
     missing: any($expected[]; . as $id | any($checks[]; matches($id)) | not),
     failureCount: ($failed | length),
     failed: ($failed[:16] | map(.[:128]))}`;
  const r = await ctx.exec({
    command: 'gh',
    args: ['pr', 'view', 'PR', '--repo', 'OWNER/REPO',
      '--json', 'headRefOid,statusCheckRollup', '--jq', filter],
  });
  if (r.exitCode !== 0) {
    throw new Error(`gh pr view failed (${r.exitCode ?? r.signal}): ${r.stderr.slice(0, 200)}`);
  }
  const view = JSON.parse(r.stdout);
  if (view.headRefOid !== 'HEAD_SHA') {
    return { resumeText: 'OWNER/REPO#PR has a new head; HEAD_SHA is superseded. Re-read the candidate.' };
  }
  if (view.pending || view.missing) return false;
  const { failed, failureCount } = view;
  return {
    resumeText: failureCount
      ? `CI on HEAD_SHA finished; not passing: ${failed.join(', ')}. Collect logs for all ${failureCount} failures.`
      : 'Every CI check on HEAD_SHA passed. Reconcile the check set and other providers.',
    payload: { failed },
  };
}
```

`expiresAt` bounds a pull request whose checks never start or whose expected
check never appears. The woken turn still reconciles commit statuses from other
providers, as section 2 of the skill requires. If a check is re-run or a new
one starts after the wake, register this template again only for that changed
check set; a wait whose predicate already holds wakes at once.

### CodeRabbit's formal review reached a terminal status

The `CodeRabbit` commit status on the head carries the review state in its
`description` (see
[formal review after readiness](awaiting-coderabbit.md#formal-review-after-readiness)).
Wake on every terminal description, including a rate limit, which needs the
comenq route, and on a new head, whose review this wait cannot see.

```js
async ({ ctx }) => {
  const head = await ctx.exec({
    command: 'gh',
    args: ['pr', 'view', 'PR', '--repo', 'OWNER/REPO', '--json', 'headRefOid'],
  });
  if (head.exitCode !== 0) throw new Error(`gh pr view failed: ${head.stderr.slice(0, 200)}`);
  if (JSON.parse(head.stdout).headRefOid !== 'HEAD_SHA') {
    return {
      resumeText: 'OWNER/REPO#PR has a new head; the review wait for HEAD_SHA is superseded. Re-read the candidate.',
    };
  }
  const r = await ctx.exec({
    command: 'gh',
    args: ['api', 'repos/OWNER/REPO/commits/HEAD_SHA/status',
      '--jq', '[.statuses[] | select(.context == "CodeRabbit") | {state, description}]'],
  });
  if (r.exitCode !== 0) throw new Error(`status read failed: ${r.stderr.slice(0, 200)}`);
  const status = JSON.parse(r.stdout)[0];
  if (!status || status.state === 'pending') return false;
  const terminal = ['Review completed', 'Review rate limited', 'Review paused',
    'Review skipped', 'Approve command performed'];
  if (!terminal.some((prefix) => status.description.startsWith(prefix))) return false;
  return {
    resumeText: `CodeRabbit status on HEAD_SHA: ${status.description}. Read the summary comment and act on it.`,
    payload: { description: status.description },
  };
}
```

### A reply to an assessment question

Wake on any CodeRabbit issue comment created or edited after the request, then
classify it in the woken turn with the full procedure in
[bounded issue-comment observation](awaiting-coderabbit.md#bounded-issue-comment-observation).
`SINCE` is one second before the request's server `created_at`. `SEEN` maps
each bot comment ID to the `updated_at` revision the foreground procedure has
already processed for this request, such as an acknowledgement observed before
the wait is registered. Seed it from that foreground read: a bot revision left
out of `SEEN` counts as new, so the wait would match it at once and spend a
chained wake on a condition that already held. Use `{}` only when the
foreground procedure has processed no bot comment.

The predicate reads every page with `--paginate`. Its `--jq` filter carries
`SEEN` and prints at most one unseen bot revision per page, one compact line
each. A reply on a later page is still found, and the output grows only with
the number of pages, not with the number of comments already processed, so it
stays far below the command cap.

```js
async ({ ctx }) => {
  const seen = SEEN;
  const filter = `first(.[] | select(.user.login == "coderabbitai[bot]")
    | select(${JSON.stringify(seen)}[.id | tostring] != .updated_at)
    | {id, updated_at})`;
  const r = await ctx.exec({
    command: 'gh',
    args: ['api', '--method', 'GET', '--paginate',
      'repos/OWNER/REPO/issues/PR/comments', '-f', 'since=SINCE', '-F', 'per_page=100',
      '--jq', filter],
  });
  if (r.exitCode !== 0) throw new Error(`comment read failed: ${r.stderr.slice(0, 200)}`);
  const replies = r.stdout.split('\n').filter((line) => line.trim() !== '')
    .map((line) => JSON.parse(line))
    .filter((comment) => seen[comment.id] !== comment.updated_at);
  if (replies.length === 0) return false;
  return {
    resumeText: 'CodeRabbit commented or edited a comment after the assessment request. Classify the reply.',
    payload: { revisions: replies },
  };
}
```

The woken turn reads the full comments before classifying. When it finds only
an acknowledgement, add that revision to `SEEN`, keeping every earlier entry,
and register the same key again from the woken turn, so the next wait fires
only on a new comment or edit.
