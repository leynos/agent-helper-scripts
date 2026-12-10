"""Contract tests for Scrutineer's Actions evidence-capture procedures.

These execute the published watch, snapshot, and failure-log procedures from
`agents/subagents.yml` verbatim against an argument-validating `gh` double. See
`tests/scrutineer_actions_support.py` for the harness, the network-isolation
guards, and why the double refuses calls addressed at the wrong run or attempt.

`tests/test_scrutineer_actions_discovery.py` covers the resolution and
verification procedures that select a candidate before any of this runs.
"""

from __future__ import annotations

import json
import time
import typing as typ
from pathlib import Path

import pytest
from cmd_mox import CmdMox, EnvironmentManager, skip_if_unsupported
from pytest_bdd import given, parsers, scenarios, then, when
from scrutineer_actions_support import (
    CHECK_SUITE_EVENT,
    MISSING_PREREQUISITES,
    PENDING_ROLLUP,
    TERMINAL_ROLLUP,
    Assignment,
    GhDouble,
    GhDoubleOptions,
    assert_gh_is_doubled,
    child_environment,
    preamble,
    run_script,
    shared_rate_limit_snippet,
    snippet_containing,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

skip_if_unsupported()

if MISSING_PREREQUISITES:  # pragma: no cover - environment guard.
    pytest.skip(
        f"{', '.join(MISSING_PREREQUISITES)} are required to run the Scrutineer "
        "procedure tests",
        allow_module_level=True,
    )

STREAM = "gh event listen"
WATCH = "gh run watch"
SNAPSHOT = "--json status,conclusion"
FAILURE_LOGS = "--log-failed"
WATCHER_MARKER = "watcher-started.marker"
EVENT_MARKER = "event-listener.marker"

scenarios("features/scrutineer_actions_capture.feature")


def _capture_procedure() -> str:
    """Compose the shared block and capture procedures in order."""
    return shared_rate_limit_snippet() + "\n" + "\n".join(
        (
            snippet_containing(WATCH),
            snippet_containing(SNAPSHOT),
            snippet_containing(FAILURE_LOGS),
        )
    )


def _stream_procedure() -> str:
    """Return the published Event Streams wait procedure."""
    return shared_rate_limit_snippet() + "\n" + snippet_containing(STREAM)


def _report() -> str:
    """Ask the shell for the status variables the procedures set."""
    return (
        "\nprintf 'watch_status=%s\\nview_status=%s\\nlogs_status=%s\\n' "
        '"$watch_status" "$view_status" "$logs_status"\n'
    )


def _statuses(stdout: str) -> dict[str, int]:
    """Parse the trailing ``name=value`` status report from the procedures."""
    return {
        key: int(value)
        for key, _, value in (
            line.partition("=") for line in stdout.splitlines() if "=" in line
        )
    }


@pytest.fixture
def capture(tmp_path: Path) -> dict[str, typ.Any]:
    """Hold the run's configuration and, once executed, its evidence."""
    return {
        "bundle_dir": tmp_path,
        "assignment": Assignment(),
        "conclusion": "failure",
        "status": "completed",
        "options": {},
    }


# --------------------------------------------------------------------------- #
# Steps
# --------------------------------------------------------------------------- #


@given("the manifest publishes the Actions capture procedures")
def _manifest_publishes_procedures() -> None:
    """The scenarios must exercise the manifest, not a private copy."""
    for needle in (STREAM, WATCH, SNAPSHOT, FAILURE_LOGS):
        snippet_containing(needle)


@given(parsers.parse('a run that completed with conclusion "{conclusion}"'))
def _run_conclusion(capture: dict[str, typ.Any], conclusion: str) -> None:
    """Set the conclusion the doubled snapshot reports."""
    capture["conclusion"] = conclusion


@given(parsers.parse('a run that is still "{status}"'))
def _run_pending(capture: dict[str, typ.Any], status: str) -> None:
    """Set a non-terminal status, for which no conclusion exists yet."""
    capture["status"] = status
    capture["conclusion"] = ""


@given(parsers.parse("the watcher exits with status {status:d}"))
def _watcher_exit(capture: dict[str, typ.Any], status: int) -> None:
    """Set the exit status the doubled watcher returns."""
    capture["options"]["watch_exit"] = status


@given(parsers.parse("the watcher hangs for {seconds:d} seconds"))
def _watcher_hangs(capture: dict[str, typ.Any], seconds: int) -> None:
    """Make the doubled watcher outlive any plausible budget."""
    capture["options"]["watch_delay"] = float(seconds)


@given(parsers.parse("failed-step log retrieval exits with status {status:d}"))
def _logs_exit(capture: dict[str, typ.Any], status: int) -> None:
    """Set the exit status the doubled `--log-failed` retrieval returns."""
    capture["options"]["logs_exit"] = status


@given(parsers.parse("the stream listener exits with status {status:d}"))
def _stream_exit(capture: dict[str, typ.Any], status: int) -> None:
    """Set the exit status the doubled `gh event listen` returns."""
    capture["options"]["event_exit"] = status


@given("the listener emits no events")
def _no_suite_events(capture: dict[str, typ.Any]) -> None:
    """The listener times out without receiving a suite event."""
    capture["options"]["event_events"] = ()


@given("the checks become terminal after the listener exits")
def _terminal_after_exit(capture: dict[str, typ.Any]) -> None:
    """Serve a pending attach read and a terminal post-exit read."""
    capture["options"]["status_check_rollup_sequence"] = [
        list(PENDING_ROLLUP),
        list(TERMINAL_ROLLUP),
    ]
    capture["options"]["pr_checks_sequence"] = [
        "CI\tpending\t0\t\t\n",
        "CI\tpass\t1s\t\t\n",
    ]
    capture["options"]["pr_checks_exit"] = 0
    capture["options"]["handshake_after_pending"] = True


@given(parsers.parse("the stream listener attaches {count:d} times"))
def _stream_attaches(capture: dict[str, typ.Any], count: int) -> None:
    """Emit the attach notice once per attachment, including reconnects."""
    capture["options"]["event_notices"] = ("Listening for events.\n",) * count


@given(parsers.parse("the execution allowance is {seconds:d} seconds"))
def _execution_allowance(capture: dict[str, typ.Any], seconds: int) -> None:
    """Bind the runtime's foreground execution allowance for the snippet."""
    capture["execution_allowance_seconds"] = seconds


@given("the checks are still pending")
def _checks_pending(capture: dict[str, typ.Any]) -> None:
    """Keep the observer loop waiting after its reconciliation."""
    capture["options"]["pr_checks"] = "CI\tpending\t0\t\t\n"
    capture["options"]["status_check_rollup"] = PENDING_ROLLUP


@given(parsers.parse("the status checkpoint is {seconds:d} seconds"))
def _status_checkpoint(capture: dict[str, typ.Any], seconds: int) -> None:
    """Bind the fallback's independent commit-status checkpoint interval."""
    capture["status_checkpoint_seconds"] = seconds


@given("the commit status transitions from pending to pass")
def _commit_status_transition(capture: dict[str, typ.Any]) -> None:
    """Serve a pending status on the first refresh and a pass on the next."""
    capture["options"]["pr_checks_sequence"] = [
        "legacy-status\tpending\t0\t\t\n",
        "legacy-status\tpass\t1s\t\t\n",
    ]


@given(parsers.parse("the commit-status read stalls for {seconds:d} seconds"))
def _commit_status_stalls(capture: dict[str, typ.Any], seconds: int) -> None:
    """Make the doubled `gh pr checks` read outlive a bounded refresh."""
    capture["options"]["pr_checks_delay"] = float(seconds)


@given(parsers.parse("the reconciliation timeout is {seconds:d} seconds"))
def _reconciliation_timeout(capture: dict[str, typ.Any], seconds: int) -> None:
    """Bind the fallback's bounded status-read timeout."""
    capture["reconcile_timeout_seconds"] = seconds


@when(
    parsers.parse(
        "the capture procedures run with {budget:d} seconds of budget remaining"
    )
)
def _run_procedures(capture: dict[str, typ.Any], budget: int) -> None:
    """Execute the published capture procedures against the `gh` double."""
    assignment = typ.cast("Assignment", capture["assignment"])
    bundle_dir = typ.cast("Path", capture["bundle_dir"])
    candidate: dict[str, object] = {
        "databaseId": int(assignment.run_id),
        "workflowName": "CI",
        "event": "pull_request",
        "headSha": assignment.expected_sha,
        "status": capture["status"],
        "conclusion": capture["conclusion"],
        "attempt": int(assignment.attempt),
        "url": (
            f"https://github.com/{assignment.repo}/actions/runs/"
            f"{assignment.run_id}/attempts/{assignment.attempt}"
        ),
        "jobs": [],
    }
    if capture["status"] != "completed":
        # A pending run reports no conclusion at all, so the key is dropped
        # rather than set to a placeholder the real CLI would never emit.
        del candidate["conclusion"]

    double = GhDouble(
        assignment,
        GhDoubleOptions(
            candidate=candidate,
            watcher_marker=WATCHER_MARKER,
            **capture["options"],
        ),
        bundle_dir=bundle_dir,
    )
    manager = EnvironmentManager()
    with CmdMox(environment=manager) as mox:
        mox.stub("gh").runs(double.handler())
        mox.replay()
        # Built after replay so cmd-mox's PATH and IPC socket are inherited.
        environment = child_environment(bundle_dir)
        shim_dir = manager.shim_dir
        assert shim_dir is not None, "cmd-mox must expose its shim directory"
        assert_gh_is_doubled(environment, shim_dir)
        bindings = ""
        allowance = capture.get("execution_allowance_seconds")
        if allowance is not None:
            bindings += f"execution_allowance_seconds={allowance}\n"
        checkpoint = capture.get("status_checkpoint_seconds")
        if checkpoint is not None:
            bindings += f"status_checkpoint_seconds={checkpoint}\n"
        reconcile = capture.get("reconcile_timeout_seconds")
        if reconcile is not None:
            bindings += f"reconcile_timeout_seconds={reconcile}\n"
        started = time.monotonic()
        completed = run_script(
            bindings
            + preamble(assignment, deadline_offset=budget)
            + _capture_procedure()
            + _report(),
            bundle_dir=bundle_dir,
            environment=environment,
        )
        capture["elapsed"] = time.monotonic() - started
        capture["journal"] = list(mox.journal)
    capture.setdefault("elapsed_runs", []).append(capture["elapsed"])
    capture["statuses"] = _statuses(completed.stdout)
    capture["stderr"] = completed.stderr
    capture["double"] = double

    assert double.violations == [], double.violations


@when(
    parsers.parse(
        "the capture procedures run twice with {budget:d} seconds of budget "
        "remaining"
    )
)
def _run_procedures_twice(capture: dict[str, typ.Any], budget: int) -> None:
    """Run two bounded fallback calls so the status refresh can differ."""
    _run_procedures(capture, budget)
    reads = {
        "pr_checks_sequence": len(capture["double"].calls("pr", "checks")),
        "status_check_rollup_sequence": len(
            capture["double"].calls("pr", "view")
        ),
        "pr_view_head_sequence": len(capture["double"].calls("pr", "view")),
        "pr_view_exit_sequence": len(capture["double"].calls("pr", "view")),
    }
    for key, count in reads.items():
        sequence = capture["options"].get(key)
        if sequence:
            capture["options"][key] = sequence[count:] or sequence[-1:]
    _run_procedures(capture, budget)


@when(
    parsers.parse(
        "the stream wait procedure runs with {budget:d} seconds of budget remaining"
    )
)
def _run_stream_procedure(capture: dict[str, typ.Any], budget: int) -> None:
    """Execute the published stream wait against the `gh` double."""
    assignment = typ.cast("Assignment", capture["assignment"])
    bundle_dir = typ.cast("Path", capture["bundle_dir"])
    double = GhDouble(
        assignment,
        GhDoubleOptions(event_marker=EVENT_MARKER, **capture["options"]),
        bundle_dir=bundle_dir,
    )
    manager = EnvironmentManager()
    with CmdMox(environment=manager) as mox:
        mox.stub("gh").runs(double.handler())
        mox.replay()
        environment = child_environment(bundle_dir)
        shim_dir = manager.shim_dir
        assert shim_dir is not None, "cmd-mox must expose its shim directory"
        assert_gh_is_doubled(environment, shim_dir)
        allowance = capture.get("execution_allowance_seconds")
        bindings = (
            ""
            if allowance is None
            else f"execution_allowance_seconds={allowance}\n"
        )
        checkpoint = capture.get("status_checkpoint_seconds")
        if checkpoint is not None:
            bindings += f"status_checkpoint_seconds={checkpoint}\n"
        reconcile = capture.get("reconcile_timeout_seconds")
        if reconcile is not None:
            bindings += f"reconcile_timeout_seconds={reconcile}\n"
        completed = run_script(
            bindings
            + preamble(assignment, deadline_offset=budget)
            + _stream_procedure(),
            bundle_dir=bundle_dir,
            environment=environment,
        )
        capture["journal"] = list(mox.journal)
    assert completed.returncode == 0, completed.stderr
    call_dir = Path(
        (bundle_dir / "stream-latest").read_text(encoding="utf-8").strip()
    )
    capture["call_dir"] = call_dir
    fields = (call_dir / "event-stream.exit").read_text().split()
    assert len(fields) == 3, f"expected stop reason, status, timestamp: {fields}"
    capture["stop_reason"] = fields[0]
    capture["stream_status"] = int(fields[1])
    capture["stream_timestamp"] = int(fields[2])
    capture["double"] = double

    assert double.violations == [], double.violations


@then(parsers.parse("the watcher status is recorded as {status:d}"))
def _assert_watch_status(capture: dict[str, typ.Any], status: int) -> None:
    """The watcher's own outcome must survive verbatim."""
    assert capture["statuses"]["watch_status"] == status, (
        f"expected watch_status {status}, got {capture['statuses']}; "
        f"stderr: {capture['stderr']}"
    )


@then(parsers.parse("the watcher bound is at most {seconds:d} seconds"))
def _assert_watch_bound(capture: dict[str, typ.Any], seconds: int) -> None:
    """The watcher bound stays within the allowance and the budget."""
    bundle_dir = typ.cast("Path", capture["bundle_dir"])
    watch_dir = Path(
        (bundle_dir / "watch-latest").read_text(encoding="utf-8").strip()
    )
    fields = (watch_dir / "watch.bound").read_text().split()

    assert len(fields) == 2, f"expected watch status and bound, got {fields}"
    assert 0 < int(fields[1]) <= seconds, (
        f"expected watcher bound at most {seconds}, got {fields[1]}"
    )


@then("the commit-status checkpoint is refreshed")
def _assert_status_checkpoint(capture: dict[str, typ.Any]) -> None:
    """The fallback reads `gh pr checks` around each bounded watcher call."""
    bundle_dir = typ.cast("Path", capture["bundle_dir"])
    files = list(bundle_dir.glob("status-check-*.tsv"))

    assert files, "the fallback must refresh commit statuses around the watch"


@then("the commit-status checkpoint precedes the watcher")
def _assert_status_precedes_watch(capture: dict[str, typ.Any]) -> None:
    """A due status refresh must run before the watcher, not after it."""
    double = typ.cast(GhDouble, capture["double"])
    invocations = double.invocations
    checks_index = next(
        (
            index
            for index, args in enumerate(invocations)
            if tuple(args[:2]) == ("pr", "checks")
        ),
        None,
    )
    watch_index = next(
        (
            index
            for index, args in enumerate(invocations)
            if tuple(args[:2]) == ("run", "watch")
        ),
        None,
    )

    assert checks_index is not None, invocations
    assert watch_index is not None, invocations
    assert checks_index < watch_index, (
        "the due status checkpoint must be read before the watcher, got "
        f"{invocations}"
    )


@then("the fallback calls stayed within the execution allowance")
def _assert_calls_bounded(capture: dict[str, typ.Any]) -> None:
    """Each bounded fallback call completes inside the foreground allowance."""
    allowance = typ.cast("int", capture["execution_allowance_seconds"])
    runs = typ.cast("list[float]", capture.get("elapsed_runs", []))

    assert runs, "the fallback calls must have run"
    assert all(elapsed < allowance + 5 for elapsed in runs), (runs, allowance)


@then("both watcher records are preserved")
def _assert_watch_records(capture: dict[str, typ.Any]) -> None:
    """Two bounded calls keep separate watcher logs and bounds."""
    bundle_dir = typ.cast("Path", capture["bundle_dir"])
    calls = sorted(bundle_dir.glob("watch-call-*"))

    assert len(calls) == 2, calls
    for call in calls:
        assert (call / "watch.log").is_file(), call
        assert len((call / "watch.bound").read_text().split()) == 2, call


@then("no commit-status checkpoint was refreshed")
def _assert_no_status_checkpoint(capture: dict[str, typ.Any]) -> None:
    """The fallback skips the status refresh once the deadline has expired."""
    bundle_dir = typ.cast("Path", capture["bundle_dir"])
    double = typ.cast(GhDouble, capture["double"])

    assert not list(bundle_dir.glob("status-check-*.tsv"))
    assert double.calls("pr", "checks") == [], (
        "an expired fallback must not call gh pr checks"
    )


@then("the second status checkpoint is pass")
def _assert_status_transition(capture: dict[str, typ.Any]) -> None:
    """Two bounded calls observe a pending status changing to pass."""
    bundle_dir = typ.cast("Path", capture["bundle_dir"])
    files = sorted(
        bundle_dir.glob("status-check-*.tsv"),
        key=lambda path: path.stat().st_mtime_ns,
    )
    calls = sorted(
        bundle_dir.glob("watch-call-*"),
        key=lambda path: path.stat().st_mtime_ns,
    )

    assert len(files) >= 2, files
    assert len(calls) >= 2, calls
    assert calls[0].name in files[0].name, (files, calls)
    assert calls[-1].name in files[-1].name, (files, calls)
    assert "pending" in files[0].read_text(encoding="utf-8")
    assert "pass" in files[-1].read_text(encoding="utf-8")


@then(parsers.parse("the log retrieval status is recorded as {status:d}"))
def _assert_logs_status(capture: dict[str, typ.Any], status: int) -> None:
    """Retrieval failure is recorded on its own, not folded into the verdict."""
    assert capture["statuses"]["logs_status"] == status, (
        f"expected logs_status {status}, got {capture['statuses']}"
    )


@then("the attempt snapshot is captured")
def _assert_snapshot(capture: dict[str, typ.Any]) -> None:
    """`run.json` is unconditional evidence, whatever the watcher did."""
    assignment = typ.cast("Assignment", capture["assignment"])
    snapshot = json.loads((capture["bundle_dir"] / "run.json").read_text())

    assert capture["statuses"]["view_status"] == 0, (
        "the snapshot call must succeed regardless of the watcher's outcome"
    )
    assert snapshot["status"] == capture["status"], (
        "the snapshot must report the run's observed status, including a "
        "non-terminal one"
    )
    assert snapshot["attempt"] == int(assignment.attempt), (
        "the snapshot must be pinned to the observed attempt"
    )
    assert assignment.run_id in snapshot["url"]


@then(parsers.parse('the recorded conclusion is "{conclusion}"'))
def _assert_conclusion(capture: dict[str, typ.Any], conclusion: str) -> None:
    """The observed conclusion must not be rewritten by any later step."""
    snapshot = json.loads((capture["bundle_dir"] / "run.json").read_text())

    assert snapshot["conclusion"] == conclusion


@then("the failed-step log is captured")
def _assert_failed_log(capture: dict[str, typ.Any]) -> None:
    """Failure-log collection is never gated on the watcher succeeding."""
    failed_log = (capture["bundle_dir"] / "failed.log").read_text()

    assert capture["statuses"]["logs_status"] == 0
    assert "E   assert 1 == 2" in failed_log, (
        "the decisive failure line must reach the bundle"
    )
    assert "UNKNOWN STEP" in failed_log, (
        "real --log-failed output carries UNKNOWN STEP lines; the bundle must "
        "preserve them rather than discard the surrounding context"
    )


@then("the retrieval error is preserved in the bundle")
def _assert_retrieval_error(capture: dict[str, typ.Any]) -> None:
    """A missing log is evidence in itself and must not be silently dropped."""
    stderr_path = capture["bundle_dir"] / "failed-log.stderr"

    assert stderr_path.read_text().strip(), (
        "the retrieval error must be preserved in the bundle"
    )


@then("no failure-log artefact is written")
def _assert_no_failure_artefacts(capture: dict[str, typ.Any]) -> None:
    """Failure logs belong only to a run that completed unsuccessfully."""
    bundle = typ.cast("Path", capture["bundle_dir"])

    for name in ("failed.log", "failed-log.stderr"):
        assert not (bundle / name).exists(), (
            f"{name} must not exist for a run that did not complete "
            "unsuccessfully; an empty artefact is indistinguishable from a "
            "retrieval that returned nothing"
        )


@then(
    parsers.parse(
        'the omission records status "{status}" and conclusion "{conclusion}"'
    )
)
def _assert_omission_recorded(
    capture: dict[str, typ.Any],
    status: str,
    conclusion: str,
) -> None:
    """An absent artefact must say why, not merely be missing."""
    note = (capture["bundle_dir"] / "failed-log.omitted").read_text()

    assert f"status={status}" in note, note
    assert f"conclusion={conclusion}" in note, note


@then("no watcher was started")
def _assert_no_watcher(capture: dict[str, typ.Any]) -> None:
    """An already-spent budget must not start a watcher it cannot bound."""
    assert capture["double"].calls("run", "watch") == [], (
        "no watcher may start once the observation deadline has passed"
    )
    assert not (capture["bundle_dir"] / WATCHER_MARKER).exists(), (
        "the watcher double must never have been entered"
    )


@then("the watcher was started")
def _assert_watcher_started(capture: dict[str, typ.Any]) -> None:
    """Separate a bounded watcher from one that never ran.

    Both report `watch_status=124`, so without this the scenario could pass on
    the exhausted-budget path it is meant to be distinct from.
    """
    assert (capture["bundle_dir"] / WATCHER_MARKER).exists(), (
        "the watcher must have started before the deadline stopped it"
    )


@then("the procedures finish before the watcher would have")
def _assert_bounded(capture: dict[str, typ.Any]) -> None:
    """`gh run watch` has no timeout flag, so `timeout` must supply the bound.

    Only the upper bound is asserted. A lower bound on elapsed time would be a
    wall-clock race, and it is not what distinguishes this scenario anyway: the
    watcher-started marker already separates "started, then stopped" from "never
    started because the budget was spent".
    """
    elapsed = typ.cast("float", capture["elapsed"])
    delay = typ.cast("float", capture["options"]["watch_delay"])

    assert elapsed < delay, (
        "the deadline must stop the watcher, but the procedures took "
        f"{elapsed:.1f}s against a {delay:.0f}s watcher"
    )


@then("the fallback call finishes before the status read would have")
def _assert_status_read_bounded(capture: dict[str, typ.Any]) -> None:
    """A stalled status read is stopped by the configured reconciliation cap."""
    elapsed = typ.cast("float", capture["elapsed"])
    delay = typ.cast("float", capture["options"]["pr_checks_delay"])
    reconcile = typ.cast("int", capture["reconcile_timeout_seconds"])
    checkpoint = typ.cast("int", capture.get("status_checkpoint_seconds", 0))
    bound = reconcile + checkpoint + 5
    bundle_dir = typ.cast("Path", capture["bundle_dir"])
    recorded = int(
        (bundle_dir / "status.refresh-seconds").read_text(encoding="utf-8")
    )

    assert recorded <= reconcile, (
        "the status read must be bounded by the reconciliation timeout, "
        f"but it was given {recorded}s against a {reconcile}s cap"
    )
    assert elapsed < bound, (
        "the status refresh must be bounded by the configured reconciliation "
        f"timeout, but the procedures took {elapsed:.1f}s against a "
        f"{bound}s bound (the read would have stalled {delay:.0f}s)"
    )


@then("every recorded status is zero")
def _assert_clean(capture: dict[str, typ.Any]) -> None:
    """A green run must not manufacture failure evidence."""
    assert capture["statuses"] == {
        "watch_status": 0,
        "view_status": 0,
        "logs_status": 0,
    }


@then(parsers.parse("the stream listener status is recorded as {status:d}"))
def _assert_stream_status(capture: dict[str, typ.Any], status: int) -> None:
    """The listener's own exit status must survive verbatim."""
    assert capture["stream_status"] == status, (
        f"expected stream status {status}, got {capture['stream_status']}"
    )


@then("the stream stop reason is terminal")
def _assert_stream_terminal(capture: dict[str, typ.Any]) -> None:
    """A terminal live observation stops the listener deliberately."""
    assert capture["stop_reason"] == "terminal", capture["stop_reason"]


@then("the stream stop reason is none")
def _assert_stop_reason_none(capture: dict[str, typ.Any]) -> None:
    """A timeout or an observed listener exit leaves no terminal stop reason."""
    assert capture["stop_reason"] == "none", capture["stop_reason"]


@then("the stream stop reason is deadline")
def _assert_stop_reason_deadline(capture: dict[str, typ.Any]) -> None:
    """An exhausted observation budget is recorded as the deadline."""
    assert capture["stop_reason"] == "deadline", capture["stop_reason"]


@then("a post-exit reconciliation is recorded")
def _assert_post_exit_reconcile(capture: dict[str, typ.Any]) -> None:
    """The listener exit is followed by a live terminal reconciliation."""
    call_dir = typ.cast("Path", capture["call_dir"])
    reconciles = sorted(call_dir.glob("reconcile-*.json"))

    assert len(reconciles) >= 2, (
        f"expected an attach read and a post-exit read, found {len(reconciles)}"
    )
    assert "COMPLETED" in reconciles[-1].read_text(), reconciles[-1].read_text()
    assert "SUCCESS" in reconciles[-1].read_text(), reconciles[-1].read_text()
    listener_exit = int((call_dir / "listener-exit.time").read_text())
    terminal_start = int(
        reconciles[-1].with_suffix(".start").read_text(encoding="utf-8")
    )
    assert terminal_start >= listener_exit, (
        "the terminal read must start after the listener process exit"
    )
    double = typ.cast("GhDouble", capture["double"])
    assert double.pending_served.is_set(), (
        "the listener must wait for the pending read before it exits"
    )


@then(parsers.parse("the listener timeout is bounded by {seconds:d} seconds"))
def _assert_listener_timeout(capture: dict[str, typ.Any], seconds: int) -> None:
    """The execution allowance must bound the listener's own timeout."""
    calls = capture["double"].calls("event", "listen")

    assert calls, "the stream listener must have been invoked"
    args = calls[0]
    assert "--timeout" in args, args
    observed = args[args.index("--timeout") + 1]
    observed_seconds = int(observed.removesuffix("s"))
    assert 0 < observed_seconds <= seconds, (
        f"expected listener --timeout at most {seconds}s, got {observed!r}"
    )


@then("the stream listener attach notice is preserved")
def _assert_stream_notice(capture: dict[str, typ.Any]) -> None:
    """The attach/reconnect notice is transport evidence, not an event."""
    call_dir = typ.cast("Path", capture["call_dir"])
    notices = (call_dir / "event-stream.stderr").read_text()

    assert "Listening for events." in notices, (
        "the attach notice must be preserved in event-stream.stderr"
    )


@then("the stream listener attach notice is preserved twice")
def _assert_stream_notice_twice(capture: dict[str, typ.Any]) -> None:
    """A reconnect preserves both attachment notices in the bundle."""
    call_dir = typ.cast("Path", capture["call_dir"])
    notices = (call_dir / "event-stream.stderr").read_text()

    assert notices.count("Listening for events.") == 2, notices


@then("the suite event is preserved")
def _assert_stream_event(capture: dict[str, typ.Any]) -> None:
    """The event line is preserved as one CloudEvent JSON object per line."""
    call_dir = typ.cast("Path", capture["call_dir"])
    lines = [
        line
        for line in (call_dir / "event-stream.jsonl").read_text().splitlines()
        if line.strip()
    ]

    assert lines, "the listener event must be preserved in event-stream.jsonl"
    event = json.loads(lines[0])
    assert event["type"] == CHECK_SUITE_EVENT
    assert event["data"]["conclusion"] == "success"


@then("no stream listener was started")
def _assert_no_stream_listener(capture: dict[str, typ.Any]) -> None:
    """An already-spent budget must not start a listener it cannot bound."""
    bundle_dir = typ.cast("Path", capture["bundle_dir"])

    assert capture["double"].calls("event", "listen") == [], (
        "no stream listener may start once the observation deadline has passed"
    )
    assert not (bundle_dir / EVENT_MARKER).exists(), (
        "the listener double must never have been entered"
    )
