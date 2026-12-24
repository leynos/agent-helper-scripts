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
in two libraries. Declare them in the manifest, so whatever installs the agent
installs them too. The instructions keep the judgement: which script to run,
what its result means and how to report it. A missing script is an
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
  hold the rules they share. Shared state directories and inputs are set only
  by the option parser, never taken from the caller's environment.

## Alternatives considered

- Keeping the shell in the manifest and having the agent write it to files:
  rejected, because the model would still copy it.
- One script with subcommands: rejected, because each step has its own inputs
  and outputs, and a short script name is easier to run correctly.
