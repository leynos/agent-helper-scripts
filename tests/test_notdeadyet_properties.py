"""Check embedded observer invariants without compiler children.

The tests load the Python source embedded in ``notdeadyet`` as a module and use
Hypothesis for interval, label, launch-sample and reporter properties. Output
variants are covered in the wrapper snapshot test.
"""

import errno
import math
import os

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from notdeadyet_support import OBSERVER


def test_named_protocol_preserves_the_compiler_tail() -> None:
    """The wrapper protocol keeps compiler options intact after its separator."""
    options = OBSERVER.parse_options(
        [
            "--interval=.1",
            "--crate=example",
            "--verbose=0",
            "--message=chain",
            "--parent=123",
            "--statistics-command=sccache",
            "--",
            "sccache",
            "rustc",
            "--crate-name",
            "example",
        ]
    )
    assert options.command == ("sccache", "rustc", "--crate-name", "example"), (
        "the compiler tail must remain unchanged after the wrapper separator"
    )
    assert options.statistics_command == "sccache", (
        "the statistics command must survive option parsing"
    )


@given(st.floats())
def test_interval_is_finite_and_bounded(value: float) -> None:
    """Invalid values fall back and finite positive values saturate."""
    result, reason = OBSERVER.interval_seconds(str(value))
    assert bool(reason) == (not 0.1 <= value <= 86400), (
        "only non-finite or out-of-range intervals must produce a diagnostic reason"
    )
    if not math.isfinite(value) or value <= 0:
        assert result == 45, "invalid intervals must fall back to the default cadence"
    else:
        assert result == max(0.1, min(value, 86400)), (
            "finite intervals must be clamped to supported bounds"
        )


@given(st.text(max_size=300))
def test_label_is_one_printable_line(value: str) -> None:
    """Labels preserve printable characters within the 128-character limit."""
    result = OBSERVER.crate_label(value)
    assert len(result) == min(128, len(value)), (
        "crate labels must be capped at 128 characters"
    )
    assert result.isprintable(), (
        "crate labels must not contain non-printable characters"
    )
    assert OBSERVER.crate_label(result) == result, (
        "sanitizing a label twice must be idempotent"
    )


def test_interval_policy_returns_diagnostics_without_emitting() -> None:
    """Interval validation returns a reason for the reporter to emit."""
    for value, expected in (("bad", 45), ("0.01", 0.1), ("999999", 86400)):
        interval, reason = OBSERVER.interval_seconds(value)
        assert interval == expected, (
            "invalid and out-of-range settings must return their effective interval"
        )
        assert reason, "fallback and clamp settings must carry a diagnostic reason"


def test_report_uses_injected_utc() -> None:
    """The reporter combines the supplied UTC instant and monotonic elapsed time."""
    from unittest.mock import Mock

    stopping = Mock()
    stopping.wait.side_effect = [False, True]
    messages = []
    options = OBSERVER.Pulse(1, 21, "example")
    OBSERVER.report(
        stopping,
        options,
        lambda: "2001-02-03T04:05:06Z",
        lambda: 25.9,
        messages.append,
    )
    assert messages == [
        "[rustc-heartbeat] crate=example still compiling at 2001-02-03T04:05:06Z elapsed=4s"
    ], "the report must combine the injected UTC and monotonic readings"


def test_clock_uses_injected_boottime_readings() -> None:
    """A wall-clock substitute cannot reproduce the supplied boot readings."""
    samples = iter((12.25, 13.75))

    def read(clock_id: int) -> float:
        """Serve samples only for the boot clock, including suspended time."""
        assert clock_id == OBSERVER.time.CLOCK_BOOTTIME, (
            "elapsed-time sampling must include suspended time"
        )
        return next(samples)

    from types import SimpleNamespace

    wakeups = iter((False, True))
    lines = []
    OBSERVER.report(
        SimpleNamespace(wait=lambda _: next(wakeups)),
        OBSERVER.Pulse(1, OBSERVER.clock(read), "demo"),
        lambda: "utc",
        lambda: OBSERVER.clock(read),
        lines.append,
    )
    assert lines == [
        "[rustc-heartbeat] crate=demo still compiling at utc elapsed=1s"
    ], "reporting must use the injected boot-clock readings"


def test_observer_resumes_after_image_sample() -> None:
    """Clock readings follow image reads and cannot precede a late launch."""
    from unittest.mock import Mock

    completion = Mock()
    completion.poll.return_value = []
    now = 11.0

    def sample(_parent: int) -> str:
        """The compiler replaces the sampled shell while the observer sleeps."""
        nonlocal now
        sampled = "wrapper" if now == 11.0 else "compiler"
        now = 15.0
        return sampled

    assert (
        OBSERVER.await_launch(
            123,
            "wrapper",
            completion,
            monotonic_clock=lambda: now,
            sample_identity=sample,
            read_timestamp=lambda: 10.0,
        ).started
        == 15.0
    ), "a compiler image observed after exec must start from its post-sample clock"


def test_first_compiler_sample_uses_a_post_sample_clock() -> None:
    """A late first image sample cannot reuse an earlier clock reading."""
    from unittest.mock import Mock

    completion = Mock()
    completion.poll.return_value = []
    now = 10.0

    def sample_identity(_parent: int) -> str:
        """Model exec after the timestamp handoff and before image sampling."""
        nonlocal now
        now = 20.0
        return "compiler"

    assert (
        OBSERVER.await_launch(
            123,
            "wrapper",
            completion,
            monotonic_clock=lambda: now,
            sample_identity=sample_identity,
            read_timestamp=lambda: 9.0,
        ).started
        == 20.0
    ), "the first compiler image sample must use its post-sample clock"


def test_confirmed_wrapper_sample_survives_a_later_clock_gap() -> None:
    """The last wrapper sample remains the launch origin after a retry gap."""
    now = 11.0
    timeouts = []

    class Completion:
        """Keep the simulated compiler alive across image samples."""

        def poll(self, timeout: int = 0) -> bool:
            """Advance the fake clock across the launch retry interval."""
            nonlocal now
            timeouts.append(timeout)
            if timeout == 5:
                now = 15.0
            return False

    images = iter(("wrapper", "compiler"))
    started = OBSERVER.await_launch(
        123,
        "wrapper",
        Completion(),
        monotonic_clock=lambda: now,
        sample_identity=lambda _parent: next(images),
        read_timestamp=lambda: 10.0,
    )

    assert started.started == 11.0, (
        "a later clock gap must not replace the last confirmed wrapper sample"
    )
    assert timeouts == [0, 5, 0], (
        "launch polling must keep the zero and retry-delay boundaries"
    )


def test_late_compiler_sample_elapsed_accumulates_from_its_origin() -> None:
    """Elapsed pulses accumulate from the first observed compiler image."""
    from unittest.mock import Mock

    completion = Mock()
    completion.poll.return_value = []
    started = OBSERVER.await_launch(
        123,
        "wrapper",
        completion,
        monotonic_clock=lambda: 30.0,
        sample_identity=lambda _parent: "compiler",
        read_timestamp=lambda: 10.0,
    )
    assert started.started == 30.0, (
        "a first compiler sample must establish its own active-time origin"
    )

    stopping = Mock()
    stopping.wait.side_effect = [False, False, True]
    clock_values = iter((30.9, 31.9))
    messages = []
    OBSERVER.report(
        stopping,
        OBSERVER.Pulse(1, started.started, "example"),
        lambda: "2001-02-03T04:05:06Z",
        lambda: next(clock_values),
        messages.append,
    )
    assert [message.rsplit("elapsed=", 1)[1] for message in messages] == ["0s", "1s"], (
        "elapsed pulses must accumulate from the observed compiler image"
    )


@given(
    st.lists(st.sampled_from(("match", "mismatch", "error", "complete")), max_size=24)
)
@example(["error", "error", "error"])
@example(["error", "error", "match", "error", "error", "mismatch"])
def test_launch_sampling_state_machine(outcomes: list[str]) -> None:
    """Generated process samples preserve failure, reset, and launch rules."""
    events = list(outcomes)
    if not events or events[-1] != "complete":
        events.append("complete")

    class Completion:
        """Model pidfd completion between image samples."""

        def poll(self, timeout: int = 0) -> bool:
            """Consume a completion event only when it is next in the trace."""
            assert timeout in (0, 5), (
                "poll takes milliseconds, including the retry delay"
            )
            if events and events[0] == "complete":
                events.pop(0)
                return True
            return False

    expected = _expected_launch_start(outcomes)
    clock_values = iter(range(11, 50))

    def sample_identity(_parent: int) -> str:
        """Return or fail with the next generated process image outcome."""
        event = events.pop(0)
        if event == "error":
            raise OSError("temporary process sample failure")
        return "wrapper" if event == "match" else "compiler"

    result = OBSERVER.await_launch(
        123,
        "wrapper",
        Completion(),
        monotonic_clock=lambda: next(clock_values),
        sample_identity=sample_identity,
        read_timestamp=lambda: 10.0,
    )
    assert result.started == expected, (
        "generated samples must preserve launch and sampling-failure rules"
    )


def _expected_launch_start(outcomes: list[str]) -> float | None:
    """Model the last confirmed wrapper sample across generated events."""
    sample_times = iter(range(11, 50))
    last_confirmed = None
    consecutive_errors = 0
    for event in outcomes:
        if event == "complete":
            return None
        if event == "error" and consecutive_errors >= 2:
            return None
        if event == "error":
            consecutive_errors += 1
            continue

        sampled_at = next(sample_times)
        if event == "match":
            last_confirmed = sampled_at
            consecutive_errors = 0
            continue
        return last_confirmed if last_confirmed is not None else sampled_at
    return None


@given(
    st.lists(
        st.floats(
            min_value=1, max_value=100_000, allow_nan=False, allow_infinity=False
        ),
        min_size=1,
        max_size=12,
    ).map(sorted)
)
def test_report_elapsed_is_monotonic(clock_values: list[float]) -> None:
    """Generated non-decreasing clock readings produce non-decreasing pulses."""
    from unittest.mock import Mock

    stopping = Mock()
    stopping.wait.side_effect = [False] * len(clock_values) + [True]
    values = iter(clock_values)
    messages = []
    OBSERVER.report(
        stopping,
        OBSERVER.Pulse(1, 0, "example"),
        lambda: "2001-02-03T04:05:06Z",
        lambda: next(values),
        messages.append,
    )
    elapsed = [int(message.rsplit("elapsed=", 1)[1][:-1]) for message in messages]
    assert elapsed == sorted(elapsed), (
        "non-decreasing clock inputs must not produce decreasing pulse values"
    )


def test_detach_failure_closes_handle_without_exiting() -> None:
    """A failed fork returns control to the caller that owns startup policy."""

    def fail() -> int:
        """Simulate fork exhaustion after the process handle is acquired."""
        raise OSError("fork failed")

    reader, writer = os.pipe()
    with os.fdopen(reader, "rb"):
        with pytest.raises(OSError, match="fork failed"):
            OBSERVER.detach_observer(7, lambda _: writer, fail)
        with pytest.raises(OSError) as closed:
            os.fstat(writer)
        assert closed.value.errno == errno.EBADF, (
            "failed fork must close the acquired pidfd"
        )


def test_closed_diagnostic_pipe_drops_text_and_statistics() -> None:
    """Losing one diagnostic cannot prevent delivery to a recovered sink."""
    reader, writer = os.pipe()
    os.close(reader)
    with os.fdopen(writer, "wb"):
        OBSERVER.write("pulse", lambda data: os.write(writer, data))
        OBSERVER.write_bytes(b"stats", lambda data: os.write(writer, data))
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as source:
        with os.fdopen(writer, "wb"):
            OBSERVER.write("next", lambda data: os.write(writer, data))
            OBSERVER.write_bytes(b"stats", lambda data: os.write(writer, data))
        assert source.read() == b"next\nstats", (
            "the recovered diagnostic sink must receive both writes"
        )


def test_interval_status_is_independent_of_rendering() -> None:
    """Only presentation turns a fallback or clamp into a verbose message."""
    assert OBSERVER.interval_seconds("-1") == (45, "invalid"), (
        "negative intervals must use the fallback"
    )
    assert OBSERVER.interval_seconds("0.001") == (0.1, "clamped"), (
        "small intervals must clamp to the minimum"
    )
    assert OBSERVER.interval_seconds("9") == (9, None), (
        "in-range intervals must have no diagnostic"
    )


def test_detach_transfers_the_handle_only_to_the_child() -> None:
    """The launching parent relinquishes its copy of the compiler pidfd."""
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as source:
        role, handle = OBSERVER.detach_observer(12, lambda _: writer, lambda: 0)
        assert role is OBSERVER.ObserverRole.CHILD, (
            "the forked child must retain the compiler handle"
        )
        os.write(handle, b"active")
        role, handle = OBSERVER.detach_observer(12, lambda _: writer, lambda: 17)
        assert (role, handle) == (OBSERVER.ObserverRole.PARENT, None), (
            "the original parent must close its copy of the compiler handle"
        )
        os.set_blocking(reader, False)
        assert source.read(6) == b"active", "the child-owned handle must remain usable"
        assert source.read(1) == b"", "the parent must not retain an extra handle"


def test_verbose_clamp_reports_the_effective_interval_before_the_chain() -> None:
    """Announce the effective limit even when no heartbeat is due."""
    lines = []
    OBSERVER.announce(
        OBSERVER.Pulse(0.1, None, "demo", True, "clamped"), lines.append, "chain"
    )
    assert lines == ["[rustc-heartbeat] interval clamped to 0.1 seconds", "chain"], (
        "verbose startup must announce the effective interval before the compiler chain"
    )
