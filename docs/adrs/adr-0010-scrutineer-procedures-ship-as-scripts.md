# ADR 0010 — Scrutineer's monitoring procedures ship as scripts

**Status:** Accepted: the procedures are scripts declared in the subagent
manifest and installed beside the agent. **Date:** 2026-12-23

## Context and problem statement

The `scrutineer` entry in `agents/subagents.yml` embedded its GitHub Actions
monitoring as ten shell blocks, about 2,000 lines. A small model loaded all of
it at every start, including starts that only ran local gates, and had to
reproduce it by hand. A copying mistake could change the evidence. The
`vk watch` wait was a further block of about 100 lines in the `pr-babysitting`
operations reference, copied by hand in the same way.

## Decision

Ship each procedure as an executable under `agents/scripts`, with shared code
in three libraries. Declare them in the manifest, so whatever installs the
agent installs them too. The instructions keep the judgement: which script to
run, what its result means and how to report it. A missing script is an
infrastructure error; the agent never reconstructs a procedure.

Inputs are options and state passes through the evidence bundle. The
review-thread GraphQL paging, previously described in prose, becomes a script
for the same reason.

## Consequences

- The agent definition and the scripts must be deployed together. A host with
  the definition and no scripts cannot monitor CI.
- The scripts, not the manifest, are the authoritative copy of each procedure,
  and the behavioural tests run them.
- Each step is a separate process, so shell variables no longer carry over.
  `scrutineer-watch-run` records its call deadline in the bundle for the steps
  that follow it.
- Hosts need `bash`, `gh`, `jq` and `timeout` on `PATH`; `scrutineer-vk-watch`
  also needs `vk`, and is run only where `vk watch` is available.
- The `pr-babysitting` operations reference publishes the invocation and
  contract of `scrutineer-vk-watch` rather than its source.
- Each entry script still owns the reads and writes of one procedure, so that
  the order of requests and evidence can be read in one place; the libraries
  hold the rules they share, and the shared writes listed below. Options are
  set only by the option parser, never taken from the caller's environment.
- Writing evidence is what every entry script is for, including shared
  rate-limit state when a read meets a limit. Each script's usage lists what it
  writes and removes, and a test runs every script and compares. The scripts
  keep their names, and rate-limit recovery stays inside the steps that need
  it: a separate step would be one more thing for the agent to remember or skip.

Some writes sit in the libraries, because more than one entry script needs the
same files:

- `fetch_provider_rollup_to` in `scrutineer-checks` owns the shared provider
  evidence: `provider-pages.jsonl`, `provider.json`, `provider-graphql.headers`
  and `provider-graphql.stderr`. That evidence is a record of the read itself,
  both waits need the same files, and moving the writes into the entry scripts
  would copy the code into each.
- `fetch_live_candidate` in `scrutineer-checks` writes the files its caller
  names, and `record_superseded` writes `attempt.superseded`.
- `scrutineer-rate-limit` writes and removes the shared rate-limit state,
  `status-check.*`.

## Shared variables

The library functions share their caller's variables on purpose. The moved
procedure bodies run in one process with one option parser, and their behaviour
had to stay unchanged, so these dependencies are kept and recorded here and in
each library's header rather than threaded through as arguments.

| Variable                            | Set by                                                                                                                           | Why the libraries use it                |
| ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------- |
| `status_state_dir`                  | the option parser; `probe_and_record_rate_limit`, `record_rate_limit` and the entry scripts fill it from `bundle_dir` when empty | one rate-limit state for the assignment |
| `bundle_dir`                        | the option parser; `scrutineer-verify-run` when it makes the attempt directory                                                   | where evidence goes                     |
| `repo`                              | the option parser                                                                                                                | the host of the quota and check reads   |
| `pr_number`, `expected_head`        | the option parser                                                                                                                | the live candidate and provider reads   |
| `reconcile_timeout_seconds`         | the option parser, defaulted by the wait scripts                                                                                 | the bound on each read                  |
| `deadline_epoch`, `active_deadline` | the option parser and each script's call bound                                                                                   | no quota probe past the caller's time   |
| `scrutineer_script`                 | each entry script                                                                                                                | the name in error messages              |
| `dc_*`                              | `scrutineer-stream-wait`                                                                                                         | the observations a pure decision reads  |

The functions answer through these variables: `repo_host` and `repo_path`;
`watch_call`, `call_deadline` and `active_deadline`; `parsed_retry_after`,
`parsed_reset_at`, `policy_backoff`, `probe_state` and `probe_recovery_due`;
`provider_result` and `provider_rate_stderr`; and `checkpoint_decision`.

## Alternatives considered

- Keeping the shell in the manifest and having the agent write it to files:
  rejected, because the model would still copy it.
- One script with subcommands: rejected, because each step has its own inputs
  and outputs, and a short script name is easier to run correctly.
