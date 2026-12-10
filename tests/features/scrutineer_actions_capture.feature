Feature: Scrutineer captures GitHub Actions evidence
  The scrutineer sub-agent's instructions publish shell procedures for
  observing pull-request CI and capturing evidence: a bounded
  `gh event listen` wait for the next check-suite completion, a deadline-bounded
  `gh run watch` fallback, an attempt-specific `gh run view` snapshot, and a
  `--log-failed` retrieval.

  These scenarios extract those procedures from `agents/subagents.yml` and run
  them verbatim against a doubled `gh`, so the manifest and the specification
  cannot drift apart. The double replays representative real `gh` output,
  including the `UNKNOWN STEP` attribution that `--log-failed` genuinely emits.

  Background:
    Given the manifest publishes the Actions capture procedures

  Scenario: A failing watcher still yields metadata and failure logs
    Given a run that completed with conclusion "failure"
    And the watcher exits with status 1
    When the capture procedures run with 300 seconds of budget remaining
    Then the watcher status is recorded as 1
    And the attempt snapshot is captured
    And the recorded conclusion is "failure"
    And the failed-step log is captured

  Scenario: An exhausted budget starts no watcher at all
    Given a run that completed with conclusion "failure"
    When the capture procedures run with -5 seconds of budget remaining
    Then the watcher status is recorded as 124
    And no watcher was started
    And no commit-status checkpoint was refreshed
    And the attempt snapshot is captured

  Scenario: Bounded fallback calls preserve watcher evidence
    Given a run that completed with conclusion "failure"
    And the watcher exits with status 1
    When the capture procedures run twice with 300 seconds of budget remaining
    Then both watcher records are preserved

  Scenario: A watcher outliving its budget is stopped by the deadline
    Given a run that completed with conclusion "failure"
    And the watcher hangs for 30 seconds
    When the capture procedures run with 5 seconds of budget remaining
    Then the watcher status is recorded as 124
    And the watcher was started
    And the procedures finish before the watcher would have
    And the attempt snapshot is captured

  Scenario: The execution allowance bounds the watcher
    Given a run that completed with conclusion "failure"
    And the execution allowance is 60 seconds
    When the capture procedures run with 300 seconds of budget remaining
    Then the watcher status is recorded as 0
    And the watcher bound is at most 60 seconds
    And the attempt snapshot is captured

  Scenario: The fallback status checkpoint wakes the watcher
    Given a run that completed with conclusion "failure"
    And the status checkpoint is 1 seconds
    And the watcher hangs for 5 seconds
    When the capture procedures run with 300 seconds of budget remaining
    Then the watcher status is recorded as 124
    And the watcher bound is at most 1 seconds
    And the commit-status checkpoint is refreshed

  Scenario: A commit status transitions across bounded fallback calls
    Given a run that completed with conclusion "failure"
    And the watcher hangs for 5 seconds
    And the status checkpoint is 1 seconds
    And the execution allowance is 5 seconds
    And the commit status transitions from pending to pass
    When the capture procedures run twice with 300 seconds of budget remaining
    Then the second status checkpoint is pass
    And the fallback calls stayed within the execution allowance

  Scenario: The fallback refreshes status before the watcher
    Given a run that completed with conclusion "failure"
    And the execution allowance is 5 seconds
    And the watcher hangs for 30 seconds
    When the capture procedures run with 300 seconds of budget remaining
    Then the watcher status is recorded as 124
    And the watcher bound is at most 5 seconds
    And the commit-status checkpoint is refreshed
    And the commit-status checkpoint precedes the watcher

  Scenario: A stalled fallback status refresh is bounded
    Given a run that completed with conclusion "failure"
    And the status checkpoint is 1 seconds
    And the watcher hangs for 5 seconds
    And the commit-status read stalls for 30 seconds
    And the reconciliation timeout is 2 seconds
    When the capture procedures run with 300 seconds of budget remaining
    Then the watcher status is recorded as 124
    And the watcher bound is at most 1 seconds
    And the fallback call finishes before the status read would have

  Scenario: A log retrieval failure stays separate from the run's conclusion
    Given a run that completed with conclusion "failure"
    And the watcher exits with status 1
    And failed-step log retrieval exits with status 1
    When the capture procedures run with 300 seconds of budget remaining
    Then the log retrieval status is recorded as 1
    And the watcher status is recorded as 1
    And the recorded conclusion is "failure"
    And the retrieval error is preserved in the bundle

  Scenario: A successful run manufactures no failure evidence
    Given a run that completed with conclusion "success"
    When the capture procedures run with 300 seconds of budget remaining
    Then every recorded status is zero
    And the recorded conclusion is "success"
    And no failure-log artefact is written
    And the omission records status "completed" and conclusion "success"

  Scenario: A run still pending at the deadline yields no failure log
    Given a run that is still "in_progress"
    When the capture procedures run with 300 seconds of budget remaining
    Then the attempt snapshot is captured
    And no failure-log artefact is written
    And the omission records status "in_progress" and conclusion "unknown"

  Scenario Outline: The snapshot survives any watcher outcome
    Given a run that completed with conclusion "failure"
    And the watcher exits with status <watcher_status>
    When the capture procedures run with 300 seconds of budget remaining
    Then the watcher status is recorded as <watcher_status>
    And the attempt snapshot is captured

    Examples:
      | watcher_status |
      | 0              |
      | 1              |
      | 124            |
      | 143            |

  Scenario: A stream listener records the attach notice and suite event
    Given the checks are still pending
    When the stream wait procedure runs with 300 seconds of budget remaining
    Then the stream listener status is recorded as 0
    And the stream stop reason is none
    And the stream listener attach notice is preserved
    And the suite event is preserved

  Scenario: A listener timeout is recorded as an observation checkpoint
    Given the checks are still pending
    And the stream listener exits with status 8
    And the listener emits no events
    When the stream wait procedure runs with 300 seconds of budget remaining
    Then the stream listener status is recorded as 8
    And the stream stop reason is none
    And the stream listener attach notice is preserved

  Scenario: A listener timeout re-reads live state
    Given the checks are still pending
    And the stream listener exits with status 8
    And the listener emits no events
    And the checks become terminal after the listener exits
    And the status checkpoint is 2 seconds
    When the stream wait procedure runs with 300 seconds of budget remaining
    Then the stream listener status is recorded as 8
    And the stream stop reason is terminal
    And a post-exit reconciliation is recorded

  Scenario: The execution allowance bounds the listener
    Given the checks are still pending
    And the execution allowance is 60 seconds
    When the stream wait procedure runs with 300 seconds of budget remaining
    Then the stream listener status is recorded as 0
    And the listener timeout is bounded by 55 seconds
    And the stream stop reason is none

  Scenario: A reconnect is preserved as a second attach notice
    Given the checks are still pending
    And the stream listener attaches 2 times
    When the stream wait procedure runs with 300 seconds of budget remaining
    Then the stream listener status is recorded as 0
    And the stream stop reason is none
    And the stream listener attach notice is preserved twice

  Scenario: An exhausted budget starts no stream listener
    When the stream wait procedure runs with -5 seconds of budget remaining
    Then the stream listener status is recorded as 124
    And the stream stop reason is deadline
    And no stream listener was started
