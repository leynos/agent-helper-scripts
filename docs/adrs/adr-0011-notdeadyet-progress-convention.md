# ADR 0011 — `notdeadyet` follows the shared compiler progress convention

**Status:** Accepted. **Date:** 2026-12-27

## Context and problem statement

The standalone `notdeadyet` wrapper and Buildlimits report progress at
different boundaries. Composing them can produce duplicate progress and cache
layers unless one component explicitly owns those responsibilities. The
standalone wrapper also observes compiler launch asynchronously. Procfs and
clock sampling cannot establish the exact instant of `exec`, and scheduler
delays can bias an elapsed-time estimate in either direction.

Buildlimits defines the shared elapsed-heartbeat convention in
[ADR 023 at the historical sampling decision](https://github.com/leynos/buildlimits/blob/64db432e03b17e465adf2fd02dd35afb07a7b654/docs/adrs/adr-0023-compiler-progress.md).
[Buildlimits issue #139][progress] and
[agent-helper-scripts issue #347][wrapper] describe the paired work implemented
in [PR #364][implementation].

## Decision

Adopt the shared elapsed-heartbeat convention for standalone `notdeadyet`
output while preserving its existing crate label, UTC timestamp and heartbeat
prefix. Use a monotonic boot clock for elapsed seconds.

When `RUSTC_HEARTBEAT_OWNER=external`, `notdeadyet` passes the original
command, standard input and compiler streams through with `exec`. It starts no
observer and adds no sccache layer. The outer owner supplies both progress and
cache composition.

The launch time shown in standalone human-readable heartbeats is a sampled
estimate. Delayed sampling can overstate or understate elapsed runtime, with no
fixed error bound. This estimate is for diagnostics only. It must not drive
admission, accounting, cancellation, timeout or resource-lease decisions.

## Consequences

- Standalone users gain elapsed seconds while retaining the established
  heartbeat identity and timestamp.
- Composed use has one owner for progress and cache selection. Operators must
  configure the external-owner mode when an outer layer already owns them.
- Tests must allow scheduler delay in the displayed estimate and must verify
  command and stream pass-through independently of progress output.
- The sampled estimate has no guaranteed accuracy bound and is not suitable
  for control decisions.

[progress]: https://github.com/leynos/buildlimits/issues/139
[wrapper]: https://github.com/leynos/agent-helper-scripts/issues/347
[implementation]: https://github.com/leynos/agent-helper-scripts/pull/364
