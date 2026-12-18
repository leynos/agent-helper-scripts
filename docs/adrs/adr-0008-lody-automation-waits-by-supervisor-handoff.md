# ADR 0008 — Lody automation waits are registered by the supervisor, not the scrutineer

**Status:** Accepted: the supervisor registers templated Lody waits and the
scrutineer only proposes them. **Date:** 2026-12-17

## Context and problem statement

`pr-babysitting` and `comenq-coderabbit` observe external state that can take
longer than one agent turn to change: a queued `comenq` request, a pull
request's CI checks, CodeRabbit's formal review, and a reply to an assessment
question. The rule for all monitoring was foreground-only: every poll, wait and
watcher finished inside the active turn, and a deadline left items reported as
incomplete. That is safe, but a long wait either held a turn open past its
execution allowance or ended unfinished.

Lody can re-check a JavaScript predicate on the host after the turn ends,
survives a daemon restart, and resumes the session as a new turn. It exposes
this through a `lody_automation` tool that a subagent such as the scrutineer
does not have. Lody also rejects registrations caused by more than 16 chained
machine wakes, runs predicates with a limited environment, and treats a
non-zero exit code as data rather than an error.

## Decision

Prefer a Lody automation wait to a long foreground poll when Lody is detected,
that is, when `LODY_SESSION_ID` is set or the `lody_automation` tool is
available, and only for the four templated waits. The templates live in
`skills/pr-babysitting/references/lody-automation-waits.md`. Outside Lody, and
for any wait without a template, the foreground-only rule is unchanged.

The foreground round keeps the existing transport order: for CI, `vk watch`
when it is installed and set up, then GitHub Event Streams, then bounded
polling. The Lody wait is the preferred mechanism for the long wait that
remains after that round, so it extends the order rather than replacing any
step, and its CI template reads `gh` on the Lody host rather than `vk watch`.

The CI template reads the complete `statusCheckRollup`, as the foreground
observer does, because `gh pr checks` deduplicates checks and can hide a
pending matrix leg. It also carries the expected check identities and waits
while any is missing.

The scrutineer never registers a wait. After one complete foreground round, when
`LODY_SESSION_ID` is set and a templated wait is still pending, it returns the
status `lody-wait-proposed` with a ready-to-register command and every pending
item still marked pending. The supervising agent registers it, records the wait
ID, ends its turn, and re-dispatches the scrutineer on the wake. A wait counts
as monitoring only once registration has returned a wait ID, so a proposal is
never reported as monitoring.

The woken turn treats the resume payload as a pointer and re-reads live state.
A wait fires once; a woken turn registers a new wait rather than the resume
text chaining one, and reports a condition that keeps failing to settle instead
of exhausting the 16-hop limit. The assessment template carries a `SEEN` map
that the foreground procedure seeds with the revisions it has already
processed, so a wait never matches a condition that already held.

## Consequences

- Long waits no longer hold a turn open, and a restart does not lose them.
- The exception to the foreground-only rule is narrow and has one holder of the
  registration authority, so a subagent cannot leave unrecorded background work.
- The templates are code embedded in prose.
  `tests/test_lody_automation_waits.py` and
  `tests/test_lody_automation_waits_properties.py` run them under Node against
  scripted command doubles and the real `jq`, so the test suite now needs
  `node` and `jq`; CI installs Node with `actions/setup-node`.
- The register, wake and re-register protocol and the 16-hop limit belong to
  Lody. They are stated in the reference but not modelled in the FizzBee suite,
  which checks obligations quoted from this repository's own skill text; a
  model of Lody's scheduler would verify an assumption about an external system
  rather than a rule this repository can break.
- A change to a template, the scrutineer handoff or the wording of the
  `comenq-coderabbit` preference fails a test until the change is deliberate.
