# Comment routes and templates

Replace every placeholder and remove unsupported claims before posting. Read
back the posted body and URL. Keep comments specific to the finding, candidate,
and evidence; do not claim that CodeRabbit ran a requested analysis unless its
response establishes that it did.

## Route and identity rules

Follow the
[manual-comment identity contract](../SKILL.md#manual-comment-identity-contract).
Every manually posted comment or inline reply uses an authorized comment
account selected with `shuf`, by one of two routes:

| What is being posted                          | Route                                |
| --------------------------------------------- | ------------------------------------ |
| Reply to one existing PR conversation comment | [`vk reply`](#replies-with-vk-reply) |
| Reply in an existing inline review thread     | [`vk reply`](#replies-with-vk-reply) |
| Any new top-level comment (listed below)      | [posting helper](#posting-helper)    |

A new top-level comment is a review-banner or multi-source response, an
assessment question or follow-up, or the approval request.

`vk reply` answers a comment that already exists; it cannot open a new
top-level comment, which
[leynos/vk#583](https://github.com/leynos/vk/issues/583) tracks. The helper
selects its token from the owner-provisioned `~/.local/share/github-tokens`
pool. Pool accounts deliberately authenticate as identities other than the
lifecycle account, because CodeRabbit rate-limits conversations per commenting
account and the lifecycle account's allowance is kept for its reviews. That
difference is expected and requires no additional permission for comments
already within the assignment. Do not search the pool for the lifecycle
account's token, compare its principal with the PR author, or substitute the
normal CLI account. The configured pool is the authorized comment route, not an
unrelated identity.

This route covers CI investigation, assessment questions and follow-ups,
rebuttals, confirmations, pre-merge reconciliation, and the final approval
request. Select one token for the operation and verify that token's identity
under the same command-scoped credentials. A pool token that authenticates as
the lifecycle account is a pool configuration problem; stop before posting and
report it. Authentication as another account is not itself a permission
failure, but GitHub must still permit the requested operation. Read back the
comment and verify its author against the selected account, not against the
lifecycle account.

Do not use a connector's implicit identity, change `gh auth` configuration, or
export the selected token into the parent shell. The executable path, including
`/usr/bin/gh`, does not select the GitHub account. Git publication, readiness,
and merges retain the normal authorized lifecycle identity without this token.

Full and incremental review requests, retries, and review-resume actions belong
to `comenq-coderabbit`. Its dispatcher retains its own configured identity and
cooldown policy; do not wrap it with a randomly selected manual-comment token.

The completeness/correctness, proof-specific, and original-issue questions in
[ExecPlan assessments](execplan-assessment.md) are assessment conversations,
not formal review requests. Each initial question and necessary candidate-bound
follow-up uses this manual-token procedure after its prerequisites hold. The
original-issue question applies to every PR derived from a GitHub issue and
quotes the issue body, and the comments that fed the requirements, as its
subject. Assessment conversations never go through `comenq`. Formal review
requests and their recovery require verified readiness and `comenq-coderabbit`.
Neither route authorizes duplicate requests or cooldown bypasses.

Before a question is posted, capture its observation baseline. Afterwards,
record its ID, URL, server timestamps, and candidate, then actively await the
substantive reply with [awaiting CodeRabbit](awaiting-coderabbit.md). The user
should not have to copy the bot's answer back into the agent conversation.
Posting, receiving a reply, and satisfying an assessment are separate states.

Reply to an inline finding in its thread. The helper's reply target is the
thread's root review-comment ID, not a review ID, GraphQL thread ID, or another
reply's ID; `vk reply` takes any comment in the thread and replies to its root.
For a review banner, create a new issue comment and link back to the original.
Every response must reach `@coderabbitai`; retain the original reviewer's
identity in the explanation.

A request to confirm a specific fix or disposition is not a request for a new
review. Do not add `review`, `full review`, `resume`, or a natural-language
whole-PR review request to a manually posted disposition comment. Requesting
final approval is an explicit exception described by this skill, not an excuse
to bypass a required review. Assessment conversations above have their own
applicability and prerequisites; do not convert them into queued formal reviews.

On an ambiguous posting failure, fetch the discussion and check whether the
comment already exists before retrying. Honour HTTP retry advice and service
cooldowns. Selecting the configured account before posting is normal routing,
not permission to rotate accounts after a rate-limit response. Authentication,
permission, and rate-limit errors remain their actual errors: do not fall back
to the lifecycle account, try successive tokens, or enqueue the comment. Retain
the draft and report the specific blocker when the authorized operation cannot
proceed.

## Replies with `vk reply`

Use `vk reply` for a reply to one existing PR conversation comment or review
thread comment. It verifies the posting account, refuses the lifecycle account,
posts once, and reads the reply back. It reads its accounts from the `[reply]`
table of the host's vk configuration, which this skill does not provision.

Where that table lists `github_token_files`, each file name is a credential
name. Pick one with `shuf` and pass it as `--posting-credential`. With a single
`github_token_file` there is no name to pass. The lookup is not fatal, and its
Python error is discarded on purpose: `vk reply` checks the same file and
writes the one diagnostic on standard error. The following reads only the
names, never a token. The name is joined with `=`, so that one beginning with a
dash is not read as an option; a name holding a newline or NUL cannot pass
through the shell whole and is skipped. Set `target` and `body_file` first, and
`repo` to `OWNER/REPO`:

```bash
config="${XDG_CONFIG_HOME:-$HOME/.config}/vk/config.toml"
posting=()
if [[ -r "$config" ]]; then
  # A file this cannot read gives no name, so `vk reply` runs and reports it.
  name=$(python3 -c 'import pathlib, sys, tomllib
reply = tomllib.loads(pathlib.Path(sys.argv[1]).read_text()).get("reply", {})
files = reply.get("github_token_files", [])
if isinstance(files, list) and all(isinstance(path, str) for path in files):
    for path in files:
        name = pathlib.PurePosixPath(path).name
        if "\n" not in name and "\0" not in name:
            print(name)' "$config" 2>/dev/null |
    shuf -n 1) || name=""
  if [[ -n "$name" ]]; then
    posting=(--posting-credential="$name")
  fi
fi
vk reply "$target" --repo "$repo" --body-file "$body_file" --json "${posting[@]}"
```

`target` is the comment's URL, or `NUMBER#issuecomment-ID` or
`NUMBER#discussion_rID`. Add `--dry-run` to read the composed message first.
The result's `reply.url`, `reply.comment_id` and `reply.created_at` are the
values to record before [awaiting the response](awaiting-coderabbit.md).

Write the body according to the surface:

- **Conversation comment:** do **not** start the body with `@coderabbitai`. vk
  opens the reply with the answered comment's author and URL, and does not
  remove a repeated mention. When that author is not CodeRabbit, mention
  `@coderabbitai` in a sentence of the body.
- **Inline thread:** **do** start the body with `@coderabbitai`. vk adds
  nothing before it, so leave `--mention` off.

Omit the templates' `In response to:` line: vk links the answered comment. A
response to several sources is a new top-level comment.

### Exit codes and retries

Check `write_state` in the `vk.reply.diagnostic` on standard error before any
retry or fallback:

- `not_posted`: nothing was sent. Correct the reported error before trying
  again, and respect `retry_after_seconds`.
- `posted`: a comment exists. Do not post again. Inspect `reply_url`, or search
  the raw comment bodies for the `tracking_id`.
- `unknown`: inspect the discussion first, allowing time for the write to land.
  To repeat the attempt, reuse the target, body and options with
  `--tracking-id` and the reported ID. That command posts when it finds no
  match, so it can duplicate a delayed write.

| Exit | Meaning                                               |
| ---- | ----------------------------------------------------- |
| 0    | Success                                               |
| 1    | Rejected, or another failure                          |
| 2    | Usage, including the reply configuration and selector |
| 3    | Authentication or permission                          |
| 4    | Target unavailable or not the requested pull request  |
| 5    | Outcome unverified                                    |
| 6    | Rate limit: wait; never change accounts               |
| 7    | Upstream failure                                      |
| 8    | Timeout                                               |
| 130  | Interrupted                                           |

Discard standard output on any non-zero exit.

### When to use the helper instead

| `vk reply` outcome                                          | Action                       |
| ----------------------------------------------------------- | ---------------------------- |
| `vk reply --help` fails: no such command                    | Post through the helper      |
| Exit 2, `invalid_configuration`, `write_state` `not_posted` | Post through the helper      |
| Exit 3: authentication or permission                        | Stop and report; do not post |
| Exit 6: rate limit                                          | Stop and report; do not post |
| Any other failure                                           | Stop and report; do not post |

The first two rows mean that this host cannot use `vk reply`: vk is missing or
predates the command, or the host has no reply set-up. vk reports a malformed
`[reply]` table with the same code; nothing has been sent, so use the helper
and also report the broken configuration. A refusal, a rate limit or a pool
fault, such as a credential that belongs to the lifecycle account, is not that:
do not try the helper or another account. Where `write_state` is not
`not_posted`, read the thread back before anything is retried. For a helper
reply in a conversation, write the body in the standalone form: the helper adds
neither a mention nor a link.

## Posting helper

Post every new top-level comment, and every
[fallback reply](#when-to-use-the-helper-instead), with the shipped helper,
`scripts/post-manual-comment.sh` in the `pr-babysitting` skill directory.
Invoke it by path; do not transcribe, abbreviate, or reimplement it. It is a
tool for a controlled agent runtime, not an autonomous babysitting daemon. It
does not prove that the candidate was pushed or that the body is an authorized
disposition: establish those conditions before calling it.

The helper assumes the token pool is a regular file containing one raw
authorized GitHub token per nonblank line; blank lines and full-line comments
are ignored. It never sources the pool. Where the installation uses another
format, use its documented reader rather than guessing or dumping the contents.
It requires Bash, `awk`, GNU `shuf`, GNU `date`, `jq`, and `gh`.

For each run, the helper:

1. selects one pool token with `shuf`;
2. reads the lifecycle account from the stored `gh` login with `GH_TOKEN` and
   `GITHUB_TOKEN` removed. It uses `PR_BABYSITTING_LIFECYCLE_LOGIN` only when
   that lookup is unavailable, for example when the lifecycle account
   authenticates only through an environment token. When both logins exist and
   differ case-insensitively, it fails closed with
   `lifecycle_identity_mismatch`; a malformed override fails with
   `invalid_lifecycle_override`;
3. verifies the selected token's login, rejecting one that matches the
   lifecycle account case-insensitively; and
4. posts once with that token scoped to the command, printing the comment URL.

It fails closed when the pool, the lifecycle account, or the selected token's
identity cannot be established, and it never retries with another token or the
normal account. It checks only the selected pool token, never every pool entry
looking for the lifecycle account. Standard error receives bounded JSON
diagnostics for the `token_selection`, `lifecycle_identity`,
`identity_preflight`, and `post` stages, with the operation, a random
per-invocation `run_id` shared by every stage, comment surface, repository/PR,
failure category, exit status, elapsed time, and recognized HTTP status. A
failed `gh` call keeps its exit status and is classified as
`authentication_failed`, `permission_denied`, `rate_limited`, `server_error`
(HTTP 5xx), `network_error` (a transport failure with no HTTP status), or
`github_api_failed`, in every stage. Diagnostics omit credentials, comment
bodies, account names, and raw GitHub error text. They are the helper's
complete telemetry: there is no separate metrics sink, and the per-stage
`elapsed_ms` values already give each external call's latency. They come from
the wall clock, so an adjustment during a stage can make a value inaccurate,
and a reading that would be negative is reported as zero.

The credential is scoped to the helper's process; never log the selected
record, enable HTTP debug output, put it in an argument/header string, or write
it into evidence. A successful command returns the comment URL, not proof that
a bot received, resolved, or approved anything. Keep the pool private under the
installation's credential-storage policy.

The
[GitHub CLI environment reference](https://cli.github.com/manual/gh_help_environment)
documents that `GH_TOKEN` and `GITHUB_TOKEN` override stored credentials, in
that precedence order. The identity read and POST both set them explicitly;
normal lifecycle authentication remains unchanged when the helper exits.

Examples, after preparing and inspecting the body file, with `SKILL_DIR` set to
the installed `pr-babysitting` directory:

```bash
# New top-level response to a banner or several sources.
"$SKILL_DIR/scripts/post-manual-comment.sh" OWNER/REPO 123 \
  /tmp/pr-123-response.md

# Fallback reply to an inline finding, using the thread's root comment ID.
"$SKILL_DIR/scripts/post-manual-comment.sh" OWNER/REPO 123 \
  /tmp/pr-123-response.md 456789
```

## CI investigation

Use the exact investigation template in `SKILL.md`. Add this framing outside it:

```text
@coderabbitai

Investigation and an AI coding agent prompt only, please. Do not apply changes,
create commits, or open another PR.

Candidate: <full head SHA>; base: <full base SHA>.
Failed job/attempt: <job name, run ID, attempt>.
Established so far: <facts and reproduction evidence, not guesses>.

<insert the preserved investigation template with redacted logs and run URL>
```

## Addressed inline finding, including Sourcery and Codex

Post only after the repair is pushed and remote parity verified. Use the same
thread even when CodeRabbit was not the original reviewer.

```text
@coderabbitai Has this finding now been resolved in <published head SHA>?

Original finding: <reviewer and finding URL>.
Repair: <commit SHA, paths, and what changed>.
Validation: <candidate-bound commands/results and CI URLs>.

Please use codegraph exploration and the current source to check the fix.
If resolved, please confirm that and mark the thread resolved where permitted.
Otherwise, identify the remaining defect and provide an AI coding agent prompt
for the work still needed. Please state any analysis or access limitations.
```

For duplicate comments, retain individual replies and link each to the same
repair. For already-fixed findings, identify the existing published commit; do
not imply that a new change was made.

## Invalid or incorrect finding

```text
@coderabbitai Please check the disposition of this <original reviewer> finding
against <published head SHA>, based on <base SHA>.

I believe the finding is invalid because <specific claim and reasoning>.
Evidence: <source/contract/test links that discriminate between the claims>.
No code change was made for this finding.

Please confirm whether the finding can be closed. If it remains valid, explain
the remaining defect or a counterexample and provide an AI coding agent prompt
for the necessary fix. Please distinguish an incorrect proposed remedy from
an invalid underlying concern.
```

## Standalone responses

Use the original GitHub object permalink. Issue comments use `#issuecomment-…`,
reviews use `#pullrequestreview-…`, and inline comments use `#discussion_r…`.
For a new question without an antecedent, omit the source header.

```text
In response to: <source permalink>

@coderabbitai For <head SHA> based on <base SHA>, <answer and evidence>.

In your standalone reply, link the source permalink and any fix or evidence
you reviewed. Identify the reviewed candidate, say whether the disposition is
accepted, open or needs clarification, and list what you could not reassess.
```

For several sources, start with one `In response to:` line per permalink. Map
every finding to the permalink it answers, its disposition and its evidence.
Point the published review index at the resulting response.

## Review-banner findings

Post a new top-level issue comment. Each item must identify its original
finding and receive a separate disposition, even when several share one
underlying fix.

```text
In response to: <review banner permalink>
In response to: <additional source permalink, when applicable>

@coderabbitai Please reconcile these findings for <published head SHA>,
based on <base SHA>.

<finding 1 and source permalink>: <disposition and evidence>.
<finding 2 and source permalink>: <disposition and evidence>.

All referenced repairs have been pushed. Please confirm which findings are
resolved and provide an AI coding agent prompt for any valid remaining work.
Link each source, the fix and evidence you assessed, and the reviewed
head/base in your reply; identify any findings you could not reassess. Keep
the reconciliation scoped to these items.
```

## Pre-merge checks

Copy the live failed/warning heading and relevant table rows. Preserve the
check names and severities rather than substituting a remembered summary.

```text
In response to: <pre-merge summary or review permalink>

@coderabbitai Have the following pre-merge findings now been resolved for
<published head SHA>, based on <base SHA>?

<live heading and relevant failed/warning table rows>

Dispositions and evidence:
<check name>: <published repair or evidence-backed rebuttal; validation>.

Documentation scope: <what changed for users, what changed for developers,
and the appropriate documentation or evidence of inapplicability>.

Published review index: <issue comment permalink>.

Do not treat warnings as optional or aspirational. Please confirm the resolved
rows and provide an AI coding agent prompt for any valid remaining work.
In your reply, link each source, each fix or evidence for its disposition, and
the reviewed base/head; identify anything you could not reassess.
Please keep separately planned follow-up actions outside this PR's scope.
```

## Sourcery follow-up scope

```text
@coderabbitai Please confirm the scope disposition of Sourcery's finding at
<finding URL> for <published head SHA> and issue <original issue URL>.

The PR delivers <agreed code changes and acceptance criteria>.
The requested action is <future rollout/operational task/later milestone> and
is outside this PR's accepted scope; it is not an omitted code requirement.
Evidence: <issue/plan scope and current implementation/tests>.
Follow-up: <existing issue or recorded owner, when available>.

Please confirm that no change is required in this PR for that follow-up, or
identify the concrete in-scope code or documentation gap that remains.
```

Do not automatically create new issues unless authorized. The assignment to
create a necessary prerequisite PR is not authority to proliferate unrelated
follow-up issues.

## Final approval request

Before sending, ensure the final-round and substantive-disposition conditions in
`SKILL.md` hold. Use the [posting helper](#posting-helper) to post a new
top-level comment with a bot token from the manual-comment pool. Never queue
`@coderabbitai approve` through `comenq`. Approval does not trigger a review or
require a free review seat. Verify the author and command outcome before
counting the approval.

```text
@coderabbitai approve

Published head: <full SHA>; base: <full SHA>.
The latest completed review round is <clean / documentation or comment
formatting only>. Its valid findings have been addressed and pushed.
Earlier substantive findings: <dispositions and confirmation links>.
Published review index: <issue comment permalink>.
Coverage gaps, approved deferrals and pending confirmations: <links and state>.
Pre-merge checks: <current results or accepted row dispositions>.
CI: <current candidate-bound results>.
Rebase/stack state: <verified target and prerequisites>.

Please approve if those findings are resolved. If approval remains blocked,
identify the specific unresolved finding or missing required inspection.
```

CodeRabbit documents `approve` as resolving its unresolved threads before
attempting approval. It requires the request-changes workflow setting to submit
an approval. Preserve the pre-command finding inventory and inspect the result;
never treat the command's thread-resolution side effect as evidence of a fix.
